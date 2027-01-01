"""Two rating runs started together cannot both spend the last of the money."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from condition.ledger import CapExceeded, Ledger


@pytest.fixture
def slow_count(monkeypatch):
    """Leaves time between adding up what is spent and writing the reservation, as an unlucky start would."""
    count = Ledger.committed_usd

    def slow(self):
        spent = count(self)
        time.sleep(0.2)
        return spent
    monkeypatch.setattr(Ledger, "committed_usd", slow)
    return count


def _try(path, run_id):
    try:
        Ledger(path).reserve(run_id, 6.0, 10.0)
        return "reserved"
    except (CapExceeded, ValueError) as error:
        return type(error).__name__


@pytest.mark.parametrize("runs, refusal", [(("a", "b"), "CapExceeded"), (("a", "a"), "ValueError")])
def test_two_runs_at_once_reserve_only_one(tmp_path, slow_count, runs, refusal):
    path = tmp_path / "ratings" / "ledger.jsonl"
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda run: _try(path, run), runs))
    assert sorted(got) == sorted(["reserved", refusal])
    assert slow_count(Ledger(path)) == 6.0
