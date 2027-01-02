"""Accounts, sign-in waits and sessions, with a made-up clock."""

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from access.accounts import AccountError, Accounts, HASH_METHOD, IDLE_S, LONGEST_WAIT_S, SESSION_S, TRIES_BEFORE_WAIT

REAL_METHOD = HASH_METHOD
GOOD = "a long made-up password"


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def accounts(tmp_path, clock):
    store = Accounts(tmp_path / "accounts.db", clock=clock)
    store.add("engineer", GOOD)
    return store


def test_the_right_password_opens_a_session(accounts):
    token = accounts.sign_in("engineer", GOOD).token
    assert accounts.who(token) == "engineer"


def test_a_name_is_the_same_in_capitals_or_with_spaces(accounts):
    assert accounts.sign_in(" Engineer ", GOOD).token


@pytest.mark.parametrize("name, password", [("engineer", "wrong"), ("nobody", GOOD), ("", ""), ("engineer", "")])
def test_anything_else_does_not(accounts, name, password):
    outcome = accounts.sign_in(name, password)
    assert outcome.token is None and outcome.wait_s == 0


@pytest.mark.parametrize("token", [None, "", "made-up"])
def test_a_made_up_session_is_nobody(accounts, token):
    assert accounts.who(token) is None


def test_neither_the_password_nor_the_session_can_be_read_from_the_file(accounts):
    token = accounts.sign_in("engineer", GOOD).token
    held = Path(accounts.path).read_bytes()
    assert GOOD.encode() not in held and token.encode() not in held


def test_only_the_owner_can_read_the_file(accounts):
    assert stat.S_IMODE(os.stat(accounts.path).st_mode) == 0o600


@pytest.mark.parametrize("name, password, said", [
    ("new", "fourteen chars", "15"),
    ("new", "x" * 257, "256"),
    ("new", "this has the new name in", "name"),
    ("new", "aaaaaaaaaaaaaaaaaaaa", "repeat"),
    ("two words", GOOD, "letters"),
    ("", GOOD, "letters"),
    ("engineer", GOOD, "already"),
])
def test_a_weak_password_or_bad_name_is_refused(accounts, name, password, said):
    with pytest.raises(AccountError, match=said):
        accounts.add(name, password)


def test_repeated_wrong_passwords_make_even_the_right_one_wait(accounts, clock):
    for _ in range(TRIES_BEFORE_WAIT):
        assert accounts.sign_in("engineer", "wrong").wait_s == 0
    outcome = accounts.sign_in("engineer", GOOD)
    assert outcome.token is None and outcome.wait_s > 0
    clock.now += outcome.wait_s
    assert accounts.sign_in("engineer", GOOD).token


def test_each_further_wrong_password_doubles_the_wait_up_to_a_limit(accounts, clock):
    waits = []
    for _ in range(TRIES_BEFORE_WAIT - 1):
        accounts.sign_in("engineer", "wrong")
    for _ in range(8):
        accounts.sign_in("engineer", "wrong")
        waits.append(accounts.sign_in("engineer", "wrong").wait_s)
        clock.now += waits[-1]
    assert waits[1] == 2 * waits[0] and waits[-1] == LONGEST_WAIT_S


def test_a_name_with_no_account_waits_the_same(accounts):
    """Otherwise the wait would tell a stranger which names exist."""
    for name in ("engineer", "nobody"):
        for _ in range(TRIES_BEFORE_WAIT):
            accounts.sign_in(name, "wrong")
    assert accounts.sign_in("nobody", "wrong").wait_s == accounts.sign_in("engineer", "wrong").wait_s > 0


def test_signing_in_clears_earlier_wrong_passwords(accounts):
    for _ in range(3):
        for _ in range(TRIES_BEFORE_WAIT - 1):
            accounts.sign_in("engineer", "wrong")
        assert accounts.sign_in("engineer", GOOD).token


def test_old_wrong_tries_are_forgotten(accounts, clock):
    for i in range(20):
        accounts.sign_in(f"stranger{i}", "wrong")
    clock.now += 2 * 24 * 3600
    accounts.sign_in("engineer", "wrong")
    with sqlite3.connect(accounts.path) as db:
        assert db.execute("SELECT count(*) FROM tries").fetchone() == (1,)


def test_a_session_ends_after_an_hour_unused(accounts, clock):
    token = accounts.sign_in("engineer", GOOD).token
    clock.now += IDLE_S - 1
    assert accounts.who(token)
    clock.now += IDLE_S - 1
    assert accounts.who(token)
    clock.now += IDLE_S + 1
    assert accounts.who(token) is None


def test_a_session_in_use_still_ends_after_its_longest_time(accounts, clock):
    token = accounts.sign_in("engineer", GOOD).token
    end = clock.now + SESSION_S
    while clock.now + IDLE_S / 2 < end:
        clock.now += IDLE_S / 2
        assert accounts.who(token)
    clock.now = end + 1
    assert accounts.who(token) is None


def test_signing_out_ends_only_that_session(accounts):
    one, other = (accounts.sign_in("engineer", GOOD).token for _ in range(2))
    accounts.sign_out(one)
    assert accounts.who(one) is None and accounts.who(other) == "engineer"


def test_removing_an_account_ends_its_sessions(accounts):
    token = accounts.sign_in("engineer", GOOD).token
    accounts.remove("engineer")
    assert accounts.who(token) is None and accounts.sign_in("engineer", GOOD).token is None
    with pytest.raises(AccountError, match="no account"):
        accounts.remove("engineer")


def test_a_new_password_ends_old_sessions_and_the_old_password(accounts):
    token = accounts.sign_in("engineer", GOOD).token
    accounts.set_password("engineer", "another made-up password")
    assert accounts.who(token) is None
    assert accounts.sign_in("engineer", GOOD).token is None
    assert accounts.sign_in("engineer", "another made-up password").token


def test_a_second_process_sees_the_same_accounts_and_sessions(accounts, clock):
    token = accounts.sign_in("engineer", GOOD).token
    assert Accounts(accounts.path, clock=clock, create=False).who(token) == "engineer"


def test_a_missing_file_is_an_error_and_is_not_made(tmp_path):
    with pytest.raises(AccountError, match="does not exist"):
        Accounts(tmp_path / "none.db", create=False)
    assert not (tmp_path / "none.db").exists()


def test_the_file_may_not_be_in_the_repository():
    place = Path(__file__).resolve().parents[2] / "accounts.db"
    with pytest.raises(AccountError, match="outside"):
        Accounts(place)
    assert not place.exists()


def test_passwords_are_hashed_as_owasp_advises():
    """The other tests use a quick method; this is the real one."""
    _, n, r, p = REAL_METHOD.split(":")
    assert (int(n), int(r), int(p)) == (2 ** 15, 8, 3)
