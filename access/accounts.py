"""Accounts, sessions and wrong-password waits, in one SQLite file kept outside the repository.

Passwords are kept as scrypt hashes and session tokens as SHA-256 hashes, so reading the file gives neither.
Sessions live on the server, so signing out, a new password or a removed account ends them at once.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from werkzeug.security import check_password_hash, generate_password_hash

REPOSITORY = Path(__file__).resolve().parents[1]

HASH_METHOD = "scrypt:32768:8:3"  # 32 MiB a try; one of the settings in the OWASP Password Storage Cheat Sheet
PASSWORD_MIN, PASSWORD_MAX = 15, 256  # 15 is the NIST SP 800-63B-4 minimum for a password used on its own
NAME = re.compile(r"[a-z0-9][a-z0-9._@-]{0,63}")

IDLE_S = 3600  # a session unused for an hour ends
SESSION_S = 12 * 3600  # any session ends after a working day
TOUCH_S = 60  # how often a session's last use is written down

TRIES_BEFORE_WAIT = 5
FIRST_WAIT_S, LONGEST_WAIT_S = 60, 900  # doubles with each further wrong password
TRIES_KEPT_S = 24 * 3600

_hashing = threading.Semaphore(2)  # many tries at once must not use up the server's memory

_TABLES = """
CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, name TEXT NOT NULL, began REAL NOT NULL, used REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tries (name TEXT PRIMARY KEY, wrong INTEGER NOT NULL, last REAL NOT NULL);
"""


class AccountError(Exception):
    """An account, password or accounts file that cannot be used. The message says why."""


class SignIn(NamedTuple):
    """What came of a try: a session token, or how long to wait, or neither for a wrong name or password."""
    token: str | None = None
    wait_s: int = 0


def _tidy(name: str) -> str:
    return name.strip().lower()[:64]


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _wait_s(wrong: int) -> int:
    """Seconds to wait after this many wrong passwords in a row."""
    extra = wrong - TRIES_BEFORE_WAIT
    return 0 if extra < 0 else min(FIRST_WAIT_S * 2 ** min(extra, 10), LONGEST_WAIT_S)


def _check(name: str, password: str) -> None:
    if not NAME.fullmatch(name):
        raise AccountError("A name is 1 to 64 letters, numbers, dots, dashes, underscores or @, with no spaces.")
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AccountError(f"A password needs {PASSWORD_MIN} to {PASSWORD_MAX} characters.")
    if name in password.lower():
        raise AccountError("The password may not hold the account's name.")
    if len(set(password)) < 6:
        raise AccountError("The password may not repeat a few characters.")


class Accounts:
    """The accounts file. Safe to use from several threads and processes."""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time, create: bool = True) -> None:
        place = Path(path).expanduser().resolve()
        if place.is_relative_to(REPOSITORY):
            raise AccountError(f"Keep the accounts file outside the repository, not at {place}.")
        if not place.is_file():
            if not create:
                raise AccountError(f"The accounts file {place} does not exist. Make it with: python -m access add NAME")
            place.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(place, os.O_CREAT | os.O_WRONLY, 0o600))
        self.path, self._clock = str(place), clock
        self._nobody = generate_password_hash(secrets.token_hex(), HASH_METHOD)
        with self._open() as db:
            db.executescript(_TABLES)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        """One transaction that no other writer can interleave with."""
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        finally:
            db.close()

    def names(self) -> list[str]:
        """The accounts, in order."""
        with self._open() as db:
            return [name for name, in db.execute("SELECT name FROM accounts ORDER BY name")]

    def add(self, name: str, password: str) -> None:
        """Make an account."""
        name = _tidy(name)
        _check(name, password)
        hashed = generate_password_hash(password, HASH_METHOD)
        with self._open() as db:
            if not db.execute("INSERT OR IGNORE INTO accounts VALUES (?, ?)", (name, hashed)).rowcount:
                raise AccountError(f"There is already an account {name}.")

    def set_password(self, name: str, password: str) -> None:
        """Change a password, and end the account's sessions."""
        name = _tidy(name)
        _check(name, password)
        hashed = generate_password_hash(password, HASH_METHOD)
        with self._open() as db:
            if not db.execute("UPDATE accounts SET password = ? WHERE name = ?", (hashed, name)).rowcount:
                raise AccountError(f"There is no account {name}.")
            self._forget(db, name)

    def remove(self, name: str) -> None:
        """Delete an account, and end its sessions."""
        name = _tidy(name)
        with self._open() as db:
            if not db.execute("DELETE FROM accounts WHERE name = ?", (name,)).rowcount:
                raise AccountError(f"There is no account {name}.")
            self._forget(db, name)

    @staticmethod
    def _forget(db: sqlite3.Connection, name: str) -> None:
        db.execute("DELETE FROM sessions WHERE name = ?", (name,))
        db.execute("DELETE FROM tries WHERE name = ?", (name,))

    def sign_in(self, name: str, password: str) -> SignIn:
        """Open a session if the name and password are right. An unknown name takes as long and waits the same."""
        name, now = _tidy(name), self._clock()
        with self._open() as db:
            db.execute("DELETE FROM tries WHERE last < ?", (now - TRIES_KEPT_S,))
            wrong, last = db.execute("SELECT wrong, last FROM tries WHERE name = ?", (name,)).fetchone() or (0, now)
            left = last + _wait_s(wrong) - now
            if left > 0:
                return SignIn(wait_s=int(-(-left // 1)))
            # Counted before the password is checked, so that many tries at once cannot pass the limit
            db.execute("INSERT OR REPLACE INTO tries VALUES (?, ?, ?)", (name, wrong + 1, now))
            held = db.execute("SELECT password FROM accounts WHERE name = ?", (name,)).fetchone()
        with _hashing:
            right = check_password_hash(held[0] if held else self._nobody, password)
        if not (held and right):
            return SignIn()
        token = secrets.token_urlsafe(32)
        with self._open() as db:
            db.execute("DELETE FROM tries WHERE name = ?", (name,))
            db.execute("DELETE FROM sessions WHERE began < ? OR used < ?", (now - SESSION_S, now - IDLE_S))
            # Only if the password is still the one that was checked
            made = db.execute("INSERT INTO sessions SELECT ?, name, ?, ? FROM accounts WHERE name = ? AND password = ?",
                              (_digest(token), now, now, name, held[0])).rowcount
        return SignIn(token=token) if made else SignIn()

    def who(self, token: str | None) -> str | None:
        """The name signed in with this token, or None when there is no such session or it has ended."""
        if not token:
            return None
        now, key = self._clock(), _digest(token)
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            row = db.execute("SELECT name, began, used FROM sessions WHERE token = ?", (key,)).fetchone()
            if row is None or now - row[1] > SESSION_S or now - row[2] > IDLE_S:
                return None
            if now - row[2] > TOUCH_S:
                db.execute("UPDATE sessions SET used = ? WHERE token = ?", (now, key))
            return row[0]
        finally:
            db.close()

    def sign_out(self, token: str | None) -> None:
        """End one session."""
        with self._open() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (_digest(token or ""),))
