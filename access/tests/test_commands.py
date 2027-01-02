"""Accounts are made on the server by command; there is no public sign-up."""

import re

import pytest

from access.__main__ import main
from access.accounts import Accounts


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TARA_ACCOUNTS_DB", str(tmp_path / "accounts.db"))

    def command(*words, typed=()):
        answers = iter(typed)
        monkeypatch.setattr("getpass.getpass", lambda *_: next(answers))
        code = main(list(words))
        shown = capsys.readouterr()
        return code, shown.out + shown.err
    command.path = tmp_path / "accounts.db"
    return command


def test_an_empty_password_makes_a_strong_one_and_shows_it_once(run):
    code, shown = run("add", "engineer", typed=[""])
    made = re.search(r"Password: (\S+)", shown).group(1)
    assert code == 0 and len(made) >= 20
    assert Accounts(run.path, create=False).sign_in("engineer", made).token


def test_a_typed_password_is_asked_for_twice_and_not_shown(run):
    assert run("add", "engineer", typed=["a long made-up password", "a different long one"])[0] == 1
    code, shown = run("add", "engineer", typed=["a long made-up password"] * 2)
    assert code == 0 and "made-up" not in shown


def test_list_password_and_remove(run):
    run("add", "engineer", typed=[""])
    assert "engineer" in run("list")[1]
    assert run("password", "engineer", typed=["a long made-up password"] * 2)[0] == 0
    assert run("remove", "engineer")[0] == 0
    assert "engineer" not in run("list")[1]
    assert run("remove", "engineer")[0] == 1


def test_without_the_setting_it_says_what_to_set(run, monkeypatch):
    monkeypatch.delenv("TARA_ACCOUNTS_DB")
    code, shown = run("list")
    assert code == 1 and "TARA_ACCOUNTS_DB" in shown
