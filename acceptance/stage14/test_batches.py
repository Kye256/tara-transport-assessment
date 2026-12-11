"""Stage 14: a rating run too large for one batch is sent as several, under one reservation.

No test here calls the API or spends money. The model is stood in for by a fake client. Frame files
here are random bytes with an image suffix: the rater sends a file's bytes as they are and never
opens the image, so a test can make a "frame" of any size cheaply.
"""

from __future__ import annotations

import hashlib
import json
import os
import tracemalloc
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from condition import method as M
from condition import cli, rater
from condition.ledger import Ledger
from config import parameters as P

from acceptance.stage03 import helpers as h

METHOD = M.load_method()
PROMPT = M.render_prompt(METHOD)
ASKED = [d["id"] for d in METHOD.asked]
MODEL = "claude-opus-5-5"
FRAME_BYTES = 30_000


def sid(index: int) -> str:
    return f"{index * 100 // 1000}+{index * 100 % 1000:03d}"


def survey(root: Path, sections: int, frame_bytes: int = FRAME_BYTES, per_section: int = 2) -> list[dict]:
    """frames.csv rows as stage 4 leaves them, over files of random bytes."""
    rows = []
    for s in range(sections):
        for i in range(per_section):
            rel = f"views/outbound/{s:04d}/{i:02d}.jpg"
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(os.urandom(frame_bytes))
            rows.append({"pass_id": "outbound", "section_index": str(s), "section_id": sid(s),
                         "target_chainage_m": str(s * 100 + 5 + 10 * i), "status": "ok", "flags": "",
                         "view_width": "320", "view_height": "180", "view_path": rel,
                         "view_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return rows


def job_list(root: Path, sections: int, **kw) -> list[dict]:
    return rater.jobs(survey(root, sections, **kw), 100.0, 10.0)[0]


def answer(n: int = 2) -> dict:
    return {"frames": [{"frame": i, "road_visible": "clear", "hidden_by": ""} for i in range(1, n + 1)],
            "distresses": {x: {"status": "absent"} for x in ASKED}, "comment": ""}


def ok(custom_id: str, out_tokens: int = 1500, stop: str = "end_turn"):
    return NS(custom_id=custom_id, result=NS(type="succeeded", message=NS(
        content=[NS(type="text", text=json.dumps(answer()))], stop_reason=stop,
        usage=NS(input_tokens=3000, output_tokens=out_tokens))))


class FakeClient:
    """Remembers each batch by id, can fail on the nth create, and plays results back per batch."""

    def __init__(self, fail_on: int | None = None, running: set[str] | None = None, result=ok):
        self.ids: dict[str, list[str]] = {}
        self.fail_on, self.running, self.result, self.calls = fail_on, running or set(), result, 0
        self.messages = NS(batches=NS(create=self._create, retrieve=self._retrieve, results=self._results))

    def _create(self, requests):
        self.calls += 1
        if self.calls == self.fail_on:
            raise RuntimeError("503 from the batches endpoint")
        batch_id = f"msgbatch_{self.calls}"
        self.ids[batch_id] = [r["custom_id"] for r in requests]   # ids only: the test keeps no request alive
        return NS(id=batch_id, processing_status="in_progress")

    def _retrieve(self, batch_id):
        return NS(id=batch_id, processing_status="in_progress" if batch_id in self.running else "ended")

    def _results(self, batch_id):
        return iter([self.result(cid) for cid in self.ids[batch_id]])


def read_run(root: Path, run_id: str) -> dict:
    return json.loads((root / "ratings" / run_id / "run.json").read_text())


def read_rows(root: Path, run_id: str) -> list[dict]:
    return [json.loads(line) for line in (root / "ratings" / run_id / "ratings.jsonl").read_text().splitlines()]


def two_per_batch(monkeypatch, jobs: list[dict], root: Path) -> None:
    """Set the budget so that two of these requests fit in a batch and three do not."""
    one = rater.request_bytes(rater.build_request(METHOD, PROMPT, jobs[0], MODEL, root))
    monkeypatch.setattr(P, "RATING_BATCH_BUDGET_BYTES", int(one * 2.5))


# --- splitting --------------------------------------------------------------------------------

def test_requests_are_split_in_order_under_the_budget():
    assert rater.split_batches([40, 40, 40, 40, 40], budget_bytes=100) == [[0, 1], [2, 3], [4]]
    assert rater.split_batches([10, 80, 10, 90, 100], budget_bytes=100) == [[0, 1, 2], [3], [4]]
    assert rater.split_batches([1, 1, 1, 1, 1], budget_bytes=100, max_requests=2) == [[0, 1], [2, 3], [4]]
    assert rater.split_batches([5], budget_bytes=100) == [[0]]


def test_a_request_larger_than_the_budget_is_refused():
    with pytest.raises(rater.RaterError, match="one batch"):
        rater.split_batches([10, 101], budget_bytes=100)


def test_the_budget_sits_below_the_api_limit():
    assert 0 < P.RATING_BATCH_BUDGET_BYTES <= 0.8 * P.RATING_MAX_BATCH_BYTES


def test_request_bytes_is_the_size_of_the_request_as_json(tmp_path):
    jobs = job_list(tmp_path, 1)
    request = rater.build_request(METHOD, PROMPT, jobs[0], MODEL, tmp_path)
    size = rater.request_bytes(request)
    assert size == len(json.dumps(request, separators=(",", ":")).encode("utf-8"))
    assert size > 2 * FRAME_BYTES * 4 / 3          # base64 makes the frames a third larger


# --- a run ------------------------------------------------------------------------------------

def test_a_dry_run_plans_the_batches_and_sends_nothing(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient()
    record = rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "dry", client=client)
    assert client.calls == 0 and not (tmp_path / "ratings" / "ledger.jsonl").exists()
    assert record["executed"] is False and record["batch_id"] is None
    assert [b["custom_ids"] for b in record["batches"]] == [
        ["outbound-0", "outbound-1"], ["outbound-2", "outbound-3"], ["outbound-4"]]
    assert all(b["batch_id"] is None and 0 < b["bytes"] <= P.RATING_BATCH_BUDGET_BYTES for b in record["batches"])
    assert record["batch_bytes"] == sum(b["bytes"] for b in record["batches"])
    assert read_run(tmp_path, "dry") == record


def test_a_paid_run_sends_every_batch_under_one_reservation(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient()
    record = rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    assert list(client.ids.values()) == [["outbound-0", "outbound-1"], ["outbound-2", "outbound-3"], ["outbound-4"]]
    assert [b["batch_id"] for b in record["batches"]] == ["msgbatch_1", "msgbatch_2", "msgbatch_3"]
    assert record["executed"] is True and record["incomplete"] is False and record["batch_id"] == "msgbatch_1"
    entries = Ledger(tmp_path / "ratings" / "ledger.jsonl").entries()
    assert [e["kind"] for e in entries] == ["reserved"]                         # once, for the whole run
    assert entries[0]["usd"] == pytest.approx(rater.cost_ceiling_usd(PROMPT, jobs, MODEL), abs=1e-4)
    with pytest.raises(rater.RaterError, match="already"):
        rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    assert client.calls == 3


def test_a_run_over_the_cap_sends_no_batch_at_all(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient()
    with pytest.raises(Exception, match="cap"):
        rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=0.01, execute=True, client=client)
    assert client.calls == 0


def test_a_bad_frame_anywhere_stops_the_run_before_anything_is_reserved(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    (tmp_path / jobs[4]["frames"][0]["view_path"]).write_bytes(b"changed after stage 4")   # the last batch
    client = FakeClient()
    with pytest.raises(rater.RaterError, match="hash"):
        rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    assert client.calls == 0 and not (tmp_path / "ratings" / "ledger.jsonl").exists()


def test_a_failed_create_keeps_what_was_sent_and_is_never_sent_again(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient(fail_on=2)
    with pytest.raises(rater.RaterError, match="1 of 3"):
        rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    record = read_run(tmp_path, "r1")
    assert record["executed"] is True and record["incomplete"] is True
    assert [b["batch_id"] for b in record["batches"]] == ["msgbatch_1", None, None]
    assert client.calls == 2                                                    # it did not go on to the third
    ledger = Ledger(tmp_path / "ratings" / "ledger.jsonl")
    assert [e["kind"] for e in ledger.entries()] == ["reserved"]                # the reservation stays
    with pytest.raises(rater.RaterError, match="already"):
        rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=FakeClient())

    done = rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    rows = read_rows(tmp_path, "r1")
    assert [r["custom_id"] for r in rows] == [j["custom_id"] for j in jobs]
    assert [r["status"] for r in rows] == ["rated", "rated", "failed", "failed", "failed"]
    assert {r["failure"] for r in rows[2:]} == {"not_sent"}
    assert all("distresses" not in r and "cost_usd" not in r and r["model"] == MODEL for r in rows[2:])
    assert done["rated"] == 2 and done["failed"] == 3 and done["failures"] == {"not_sent": 3}


def test_the_record_is_on_disk_before_each_later_batch_is_sent(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient()
    seen: list[list] = []
    create = client.messages.batches.create

    def watching(requests):
        path = tmp_path / "ratings" / "r1" / "run.json"
        seen.append([b["batch_id"] for b in json.loads(path.read_text())["batches"]] if path.exists() else None)
        return create(requests=requests)

    client.messages.batches.create = watching
    rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    assert seen[1] == ["msgbatch_1", None, None] and seen[2] == ["msgbatch_1", "msgbatch_2", None]


# --- collecting -------------------------------------------------------------------------------

def test_collecting_waits_for_every_batch(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 5)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient(running={"msgbatch_3"})
    rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    assert rater.collect(tmp_path, METHOD, PROMPT, "r1", client) is None
    assert not (tmp_path / "ratings" / "r1" / "ratings.jsonl").exists()
    assert [e["kind"] for e in Ledger(tmp_path / "ratings" / "ledger.jsonl").entries()] == ["reserved"]
    client.running.clear()
    done = rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert done["rated"] == 5 and done["failed"] == 0 and done["failures"] == {}
    assert [r["custom_id"] for r in read_rows(tmp_path, "r1")] == [j["custom_id"] for j in jobs]
    entries = Ledger(tmp_path / "ratings" / "ledger.jsonl").entries()
    assert [e["kind"] for e in entries] == ["reserved", "actual"]               # settled once, for the whole run
    assert entries[1]["usd"] == pytest.approx(5 * rater.actual_cost_usd(MODEL, 3000, 1500), abs=1e-5)


def test_a_result_from_the_wrong_batch_is_refused(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 4)
    two_per_batch(monkeypatch, jobs, tmp_path)
    client = FakeClient()
    rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    client.ids["msgbatch_2"] = ["outbound-0", "outbound-3"]                     # outbound-0 went in batch 1
    with pytest.raises(rater.RaterError, match="outbound-0"):
        rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert not (tmp_path / "ratings" / "r1" / "ratings.jsonl").exists()


def test_the_summary_counts_failures_by_kind_and_gives_the_largest_answer(tmp_path, monkeypatch):
    jobs = job_list(tmp_path, 4)
    two_per_batch(monkeypatch, jobs, tmp_path)

    def result(cid):
        if cid == "outbound-1":
            return ok(cid, out_tokens=P.RATING_MAX_TOKENS, stop="max_tokens")
        if cid == "outbound-3":
            return NS(custom_id=cid, result=NS(type="expired"))
        return ok(cid, out_tokens=2100 if cid == "outbound-2" else 1500)

    client = FakeClient(result=result)
    rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    done = rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert done["rated"] == 2 and done["failures"] == {"max_tokens": 1, "expired": 1}
    assert done["max_output_tokens"] == P.RATING_MAX_TOKENS and done["max_output_tokens_rated"] == 2100


# --- size -------------------------------------------------------------------------------------

def test_a_long_run_holds_one_batch_in_memory_not_the_whole_road(tmp_path, monkeypatch):
    frame = 1_000_000
    jobs = job_list(tmp_path, 16, frame_bytes=frame)             # 32 MB of frames, about 43 MB as base64
    two_per_batch(monkeypatch, jobs, tmp_path)                   # about 5.4 MB a batch
    client = FakeClient()
    tracemalloc.start()
    try:
        record = rater.run(tmp_path, METHOD, PROMPT, jobs, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(record["batches"]) == 8 and client.calls == 8
    assert peak < 24_000_000, f"the run held {peak / 1e6:.0f} MB; all its requests together are about 43 MB"


# --- the command ------------------------------------------------------------------------------

def test_the_command_says_how_many_batches(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    v, psi = h.road(100)
    manifest = h.write_survey(tmp_path, v, psi, 50, 600)
    assert cli.main(["all", str(manifest)]) == 0
    capsys.readouterr()
    assert cli.main(["rate", str(manifest), "--model", MODEL, "--run-id", "p1", "--pilot", "3"]) == 0
    out = capsys.readouterr().out
    assert "1 batch" in out and "batches" not in out
    record = read_run(tmp_path / "out", "p1")
    assert len(record["batches"]) == 1
    largest = max(rater.request_bytes(rater.build_request(METHOD, PROMPT, job, MODEL, tmp_path / "out"))
                  for job in record["jobs"])
    monkeypatch.setattr(P, "RATING_BATCH_BUDGET_BYTES", largest)            # now no two requests fit together
    assert cli.main(["rate", str(manifest), "--model", MODEL, "--run-id", "p2", "--pilot", "3"]) == 0
    out = capsys.readouterr().out
    assert "3 batches" in out and "DRY RUN" in out
    assert len(read_run(tmp_path / "out", "p2")["batches"]) == 3
