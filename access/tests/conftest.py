"""A quick password hash, so that the tests spend their time on the rules and not on hashing."""

import pytest


@pytest.fixture(autouse=True)
def quick_hash(monkeypatch):
    monkeypatch.setattr("access.accounts.HASH_METHOD", "scrypt:1024:8:1")
