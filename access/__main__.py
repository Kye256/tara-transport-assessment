"""Make and manage accounts: ``python -m access add|password|remove NAME`` and ``python -m access list``."""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys

from access.accounts import AccountError, Accounts
from access.login import SETTING


def _ask() -> tuple[str, bool]:
    """A password typed twice, or a made one when nothing is typed. The second value says it was made."""
    typed = getpass.getpass("Password, or press Enter to have one made: ")
    if not typed:
        return secrets.token_urlsafe(18), True
    if getpass.getpass("The same password again: ") != typed:
        raise AccountError("The two passwords differ. Nothing was changed.")
    return typed, False


def main(words: list[str] | None = None) -> int:
    """Run one command. Returns 0 when it was done."""
    parser = argparse.ArgumentParser(prog="python -m access", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command, does in (("add", "make an account"), ("password", "change a password and end its sessions"),
                          ("remove", "delete an account and end its sessions")):
        commands.add_parser(command, help=does).add_argument("name")
    commands.add_parser("list", help="name the accounts")
    asked = parser.parse_args(words)
    try:
        path = os.environ.get(SETTING, "").strip()
        if not path:
            raise AccountError(f"Set {SETTING} to the path of the accounts file, outside this repository.")
        accounts = Accounts(path, create=asked.command == "add")
        if asked.command == "list":
            print("\n".join(accounts.names()) or "No accounts yet.")
        elif asked.command == "remove":
            accounts.remove(asked.name)
            print("Removed, and signed out everywhere.")
        else:
            password, made = _ask()
            (accounts.add if asked.command == "add" else accounts.set_password)(asked.name, password)
            print("Done.")
            if made:
                print(f"Password: {password}\nIt is shown only now. Pass it on privately.")
    except AccountError as fault:
        print(fault, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
