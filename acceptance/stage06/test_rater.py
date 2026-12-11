"""Stage 6: asking a model to rate sections. Requests, the cost cap, the batch, and rows from results.

No test here calls the API or spends money. The model is stood in for by a fake client, and one test
sends a request through the real SDK to a transport that answers locally, to see what goes on the wire.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from condition import cli, frames, pilot, rater
from condition import method as M
from condition.ledger import CapExceeded, Ledger
from config import parameters as P

from acceptance.stage03 import helpers as h

METHOD = M.load_method()
PROMPT = M.render_prompt(METHOD)
ASKED = [d["id"] for d in METHOD.asked]
MODEL = "claude-opus-5-5"


def sid(index: int) -> str:
    """A section id as stage 4 writes it: the chainage of the section start, such as 1+200."""
    return f"{index * 100 // 1000}+{index * 100 % 1000:03d}"


def survey(root: Path, sections: int = 3, per_section: int = 10, size: tuple[int, int] = (1920, 1080),
           passes: tuple[str, ...] = ("outbound",)) -> list[dict]:
    """Frame files and frames.csv rows as stage 4 leaves them."""
    rows = []
    rng = np.random.default_rng(1)
    for pass_id in passes:
        for s in range(sections):
            for i in range(per_section):
                rel = f"views/{pass_id}/{s:04d}/{i:02d}.jpg"
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(path), rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 30])
                rows.append({"pass_id": pass_id, "section_index": str(s), "section_id": sid(s),
                             "target_chainage_m": str(s * 100 + 5 + 10 * i), "status": "ok", "flags": "",
                             "view_width": str(size[0]), "view_height": str(size[1]), "view_path": rel,
                             "view_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return rows


def answer(n: int, present: dict | None = None) -> dict:
    d = {x: {"status": "absent"} for x in ASKED}
    d.update(present or {})
    return {"frames": [{"frame": i, "road_visible": "clear", "hidden_by": ""} for i in range(1, n + 1)],
            "distresses": d, "comment": ""}


def ok(custom_id: str, text: str, stop: str = "end_turn", tokens: tuple[int, int] = (30000, 1500)):
    return NS(custom_id=custom_id, result=NS(type="succeeded", message=NS(
        content=[NS(type="thinking", thinking=""), NS(type="text", text=text)], stop_reason=stop,
        usage=NS(input_tokens=tokens[0], output_tokens=tokens[1]))))


class FakeClient:
    """Stands in for anthropic.Anthropic: remembers what was submitted and plays back given results."""

    def __init__(self, results=None, status: str = "ended"):
        self.created, self._results, self._status = [], results, status
        self.messages = NS(batches=NS(create=self._create, retrieve=self._retrieve, results=self._get))

    def _create(self, requests):
        self.created.append(requests)
        return NS(id=f"msgbatch_{len(self.created)}", processing_status="in_progress")

    def _retrieve(self, batch_id):
        return NS(id=batch_id, processing_status=self._status)

    def _get(self, batch_id):
        return iter(self._results(self.created[-1]) if callable(self._results) else self._results)


# --- jobs and requests ------------------------------------------------------------------------

def test_one_job_per_section_and_pass_from_usable_frames(tmp_path):
    rows = survey(tmp_path, sections=3, passes=("outbound", "return"))
    rows[3]["flags"] = "dark"                    # a flagged frame is not sent
    rows[4]["status"] = "no_video"
    for r in rows[10:20]:
        r["status"] = "no_gps"                   # outbound section 1 has nothing to show
    job_list, empty = rater.jobs(rows, 100.0, 10.0)
    assert [j["custom_id"] for j in job_list] == ["outbound-0", "outbound-2", "return-0", "return-1", "return-2"]
    assert [e["custom_id"] for e in empty] == ["outbound-1"] and empty[0]["section_id"] == "0+100"
    first = job_list[0]
    assert len(first["frames"]) == 8 and first["targets"] == 10 and first["section_id"] == "0+000"
    assert (first["chainage_start_m"], first["chainage_end_m"], first["spacing_m"]) == (0.0, 100.0, 10.0)
    assert [f["target_chainage_m"] for f in first["frames"]] == sorted(f["target_chainage_m"] for f in first["frames"])
    only, _ = rater.jobs(rows, 100.0, 10.0, sections=["0+200"])
    assert [j["custom_id"] for j in only] == ["outbound-2", "return-2"]
    for j in job_list:                           # what the Batches API accepts as a custom_id: no "+"
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", j["custom_id"])


def test_a_pass_id_the_batch_api_would_refuse_is_refused_here(tmp_path):
    rows = survey(tmp_path, sections=1, per_section=2, size=(64, 64), passes=("out bound",))
    with pytest.raises(rater.RaterError, match="pass id"):
        rater.jobs(rows, 100.0, 10.0)


def test_a_request_sends_each_frame_byte_for_byte(tmp_path):
    rows = survey(tmp_path, sections=1)
    job = rater.jobs(rows, 100.0, 10.0)[0][0]
    req = rater.build_request(METHOD, PROMPT, job, MODEL, tmp_path)
    assert req["model"] == MODEL and req["system"] == PROMPT.text and req["max_tokens"] == P.RATING_MAX_TOKENS
    assert req["output_config"]["format"] == {"type": "json_schema", "schema": M.answer_schema(METHOD)}
    assert "thinking" not in req and "temperature" not in req          # refused by current models
    images = [b for b in req["messages"][0]["content"] if b["type"] == "image"]
    assert len(images) == 10
    for block, row in zip(images, rows):
        sent = base64.standard_b64decode(block["source"]["data"])
        assert hashlib.sha256(sent).hexdigest() == row["view_sha256"]              # the file itself, not a copy
        assert block["source"]["media_type"] == "image/jpeg"
        assert block["transformations"] == {"oversized_image": "error"}            # the API refuses rather than resizes
    labels = [b["text"] for b in req["messages"][0]["content"] if b["type"] == "text"]
    assert labels[:2] == ["Frame 1", "Frame 2"] and len(labels) == 11


def test_a_frame_the_model_would_resize_is_refused(tmp_path):
    job = rater.jobs(survey(tmp_path, sections=1, per_section=2, size=(3840, 2160)), 100.0, 10.0)[0][0]
    with pytest.raises(rater.RaterError, match="resize"):
        rater.build_request(METHOD, PROMPT, job, MODEL, tmp_path)


def test_a_model_that_resizes_frames_is_refused(tmp_path):
    job = rater.jobs(survey(tmp_path, sections=1, per_section=2), 100.0, 10.0)[0][0]
    assert set(P.RATING_MODELS) >= {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"}
    for model in ("claude-haiku-4-5", "claude-sonnet-4-6", "claude-opus-4-6"):      # 1,568 px long edge
        with pytest.raises(rater.RaterError, match="rating model"):
            rater.build_request(METHOD, PROMPT, job, model, tmp_path)


def test_a_changed_frame_file_is_refused(tmp_path):
    rows = survey(tmp_path, sections=1, per_section=2)
    (tmp_path / rows[0]["view_path"]).write_bytes(b"not the frame that was hashed")
    with pytest.raises(rater.RaterError, match="hash"):
        rater.build_request(METHOD, PROMPT, rater.jobs(rows, 100.0, 10.0)[0][0], MODEL, tmp_path)


def test_more_than_twenty_frames_do_not_go_in_one_request(tmp_path):
    with pytest.raises(rater.RaterError, match="20"):
        rater.jobs(survey(tmp_path, sections=1, per_section=21, size=(64, 64)), 100.0, 10.0)


def test_the_request_reaches_the_wire_whole(tmp_path):
    """Through the installed SDK: the schema and the no-resize mark must not be dropped on the way."""
    anthropic = pytest.importorskip("anthropic")
    import httpx
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"], seen["body"] = request.url.path, json.loads(request.content)
        return httpx.Response(200, json={"id": "msgbatch_x", "type": "message_batch", "processing_status": "in_progress",
                                         "request_counts": {"processing": 1, "succeeded": 0, "errored": 0, "canceled": 0, "expired": 0},
                                         "created_at": "2026-12-11T00:00:00Z", "expires_at": "2026-12-12T00:00:00Z",
                                         "ended_at": None, "archived_at": None, "cancel_initiated_at": None, "results_url": None})

    client = anthropic.Anthropic(api_key="test-not-a-key", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    job = rater.jobs(survey(tmp_path, sections=1, per_section=2), 100.0, 10.0)[0][0]
    rater.run(tmp_path, METHOD, PROMPT, [job], MODEL, "wire", cap_usd=5.0, execute=True, client=client)
    assert seen["path"].endswith("/v1/messages/batches")
    params = seen["body"]["requests"][0]["params"]
    assert seen["body"]["requests"][0]["custom_id"] == "outbound-0"
    assert params["output_config"]["format"]["type"] == "json_schema"
    image = next(b for b in params["messages"][0]["content"] if b["type"] == "image")
    assert image["transformations"] == {"oversized_image": "error"}


# --- money ------------------------------------------------------------------------------------

def test_image_tokens_follow_the_published_rule():
    # https://platform.claude.com/docs/en/build-with-claude/vision : one token per 28 x 28 px patch.
    assert rater.image_tokens(1920, 1080) == 2691
    assert rater.image_tokens(1000, 1000) == 1296
    assert rater.image_tokens(200, 200) == 64


def test_the_cost_ceiling_is_a_ceiling(tmp_path):
    job_list, _ = rater.jobs(survey(tmp_path, sections=2), 100.0, 10.0)
    ceiling = rater.cost_ceiling_usd(PROMPT, job_list, MODEL)
    least_in = 2 * 10 * 2691
    price = P.RATING_MODELS[MODEL]
    assert ceiling >= (least_in * price["input"] + 2 * P.RATING_MAX_TOKENS * price["output"]) / 1e6 * 0.5
    assert ceiling < 1.0
    assert rater.cost_ceiling_usd(PROMPT, job_list, "claude-fable-5-2") > ceiling > rater.cost_ceiling_usd(PROMPT, job_list, "claude-sonnet-5-5")
    assert rater.actual_cost_usd(MODEL, 30000, 1500) == pytest.approx((30000 * price["input"] + 1500 * price["output"]) / 1e6 * 0.5)
    assert rater.actual_cost_usd(MODEL, 30000, 6000) <= rater.cost_ceiling_usd(PROMPT, job_list[:1], MODEL)


def test_a_dry_run_sends_nothing_and_spends_nothing(tmp_path):
    job_list, _ = rater.jobs(survey(tmp_path, sections=2), 100.0, 10.0)
    client = FakeClient()
    record = rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "dry", client=client)
    assert record["executed"] is False and record["batch_id"] is None and client.created == []
    assert record["requests"] == 2 and record["cost_ceiling_usd"] > 0
    assert json.loads((tmp_path / "ratings" / "dry" / "run.json").read_text())["model"] == MODEL
    assert not (tmp_path / "ratings" / "ledger.jsonl").exists()


def test_a_paid_run_needs_a_cap_and_stays_under_it(tmp_path):
    job_list, _ = rater.jobs(survey(tmp_path, sections=2), 100.0, 10.0)
    client = FakeClient()
    with pytest.raises(rater.RaterError, match="cap"):
        rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "a", execute=True, client=client)
    with pytest.raises(CapExceeded):
        rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "a", cap_usd=0.01, execute=True, client=client)
    assert client.created == [] and Ledger(tmp_path / "ratings" / "ledger.jsonl").entries() == []
    ceiling = rater.cost_ceiling_usd(PROMPT, job_list, MODEL)
    record = rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "a", cap_usd=1.5 * ceiling, execute=True, client=client)
    assert record["executed"] and record["batch_id"] == "msgbatch_1" and len(client.created) == 1
    with pytest.raises(CapExceeded):             # a second run does not fit under the same cap
        rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "b", cap_usd=1.5 * ceiling, execute=True, client=client)
    with pytest.raises(rater.RaterError, match="already"):        # and a run is never sent twice
        rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "a", cap_usd=100.0, execute=True, client=client)
    assert len(client.created) == 1


def test_the_ledger_counts_actual_cost_once_it_is_known(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.reserve("a", 10.0, cap_usd=12.0)
    assert ledger.committed_usd() == 10.0
    with pytest.raises(CapExceeded):
        ledger.reserve("b", 5.0, cap_usd=12.0)
    ledger.settle("a", 4.0)
    assert ledger.committed_usd() == 4.0
    ledger.reserve("b", 5.0, cap_usd=12.0)
    assert ledger.committed_usd() == 9.0
    assert [e["kind"] for e in ledger.entries()] == ["reserved", "actual", "reserved"]
    with pytest.raises(ValueError):
        ledger.reserve("a", 1.0, cap_usd=100.0)


# --- results ----------------------------------------------------------------------------------

def _submitted(tmp_path, results, sections: int = 4):
    job_list, _ = rater.jobs(survey(tmp_path, sections=sections, per_section=4, size=(320, 180)), 100.0, 10.0)
    client = FakeClient(results)
    rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    return client


def test_results_become_rating_rows_and_failures_stay_failures(tmp_path):
    good = answer(4, {"potholes": {"status": "present", "degree": 4, "frames": [2], "count": 2}})
    bad = answer(4, {"potholes": {"status": "present", "degree": 4, "count": 2}})          # a degree and no frames
    client = _submitted(tmp_path, [
        ok("outbound-0", json.dumps(good)),
        ok("outbound-1", json.dumps(bad)),
        ok("outbound-2", '{"frames": [', stop="max_tokens"),
        NS(custom_id="outbound-3", result=NS(type="errored", error=NS(error=NS(type="invalid_request_error", message="image too large")))),
    ])
    done = rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert done["rated"] == 1 and done["failed"] == 3
    rows = [json.loads(line) for line in (tmp_path / "ratings" / "r1" / "ratings.jsonl").read_text().splitlines()]
    assert [r["custom_id"] for r in rows] == ["outbound-0", "outbound-1", "outbound-2", "outbound-3"]
    assert [r["section_id"] for r in rows] == ["0+000", "0+100", "0+200", "0+300"]       # a result finds its section again
    first = rows[0]
    assert first["status"] == "rated" and first["distresses"]["potholes"]["degree"] == 4 and first["answer"] == good
    assert first["model"] == MODEL and first["prompt_version"] == PROMPT.version and first["prompt_sha256"] == PROMPT.sha256
    assert first["method_sha256"] == METHOD.sha256 and len(first["image_sha256"]) == 4 and first["run_id"] == "r1"
    assert first["usage"] == {"input_tokens": 30000, "output_tokens": 1500} and first["cost_usd"] > 0
    assert [r["failure"] for r in rows[1:]] == ["invalid_answer", "max_tokens", "errored"]
    for r in rows[1:]:
        assert r["status"] == "failed" and "distresses" not in r and r["model"] == MODEL and r["method_sha256"] == METHOD.sha256
    assert "extent" in rows[1]["detail"] and rows[1]["raw"] and "image too large" in rows[3]["detail"]
    assert rows[2]["cost_usd"] > 0 and "cost_usd" not in rows[3]          # a cut-off answer is billed, an error is not
    ledger = Ledger(tmp_path / "ratings" / "ledger.jsonl")
    assert ledger.committed_usd() == pytest.approx(sum(r.get("cost_usd", 0) for r in rows), abs=1e-5)


@pytest.mark.parametrize("kind", ["expired", "canceled"])
def test_requests_that_never_ran_are_failures(tmp_path, kind):
    client = _submitted(tmp_path, lambda reqs: [NS(custom_id=r["custom_id"], result=NS(type=kind)) for r in reqs[:-1]], sections=3)
    rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    rows = [json.loads(line) for line in (tmp_path / "ratings" / "r1" / "ratings.jsonl").read_text().splitlines()]
    assert [r["failure"] for r in rows] == [kind, kind, "no_result"]      # a request the batch says nothing about is reported too


def test_a_refusal_or_plain_prose_is_a_failure(tmp_path):
    client = _submitted(tmp_path, [ok("outbound-0", "", stop="refusal"), ok("outbound-1", "The road looks fine.")], sections=2)
    rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    rows = [json.loads(line) for line in (tmp_path / "ratings" / "r1" / "ratings.jsonl").read_text().splitlines()]
    assert [r["failure"] for r in rows] == ["refusal", "invalid_json"]


def test_collecting_waits_for_the_batch_and_happens_once(tmp_path):
    client = _submitted(tmp_path, lambda reqs: [ok(r["custom_id"], json.dumps(answer(4))) for r in reqs], sections=2)
    client._status = "in_progress"
    assert rater.collect(tmp_path, METHOD, PROMPT, "r1", client) is None
    assert not (tmp_path / "ratings" / "r1" / "ratings.jsonl").exists()
    client._status = "ended"
    assert rater.collect(tmp_path, METHOD, PROMPT, "r1", client)["rated"] == 2
    with pytest.raises(rater.RaterError, match="already"):
        rater.collect(tmp_path, METHOD, PROMPT, "r1", client)


def test_a_dry_run_cannot_be_collected(tmp_path):
    job_list, _ = rater.jobs(survey(tmp_path, sections=1, per_section=2, size=(320, 180)), 100.0, 10.0)
    rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "dry")
    with pytest.raises(rater.RaterError, match="dry run"):
        rater.collect(tmp_path, METHOD, PROMPT, "dry", FakeClient([]))


# --- the pilot --------------------------------------------------------------------------------

def test_pilot_sections_are_spread_along_the_road_and_skip_thin_ones():
    rows = [{"pass_id": p, "section_index": str(i), "section_id": sid(i), "thin": str(p == "outbound" and i < 60)}
            for p in ("outbound", "return") for i in range(300)]
    rows = [r for r in rows if not (r["pass_id"] == "outbound" and r["section_index"] == "150")]   # one pass missing there
    picked = pilot.pick_sections(rows, 20)
    assert len(picked) == len(set(picked)) == 20 and picked == pilot.pick_sections(rows, 20)
    index = [int(s.replace("+", "")) // 100 for s in picked]
    assert index == sorted(index) and index[0] == 60 and index[-1] == 299 and 150 not in index
    gaps = [b - a for a, b in zip(index, index[1:])]
    assert max(gaps) - min(gaps) <= 2
    assert len(pilot.pick_sections(rows[:10], 20)) <= 10


def _rated(section: int, **present) -> dict:
    d = {x: {"status": "absent", "degree": 0} for x in ASKED}
    for k, v in present.items():
        d[k] = {"status": "present", "degree": v} if v else {"status": "not_assessable", "degree": None}
    return {"status": "rated", "pass_id": "outbound", "section_id": sid(section), "distresses": d}


def test_two_runs_are_compared_distress_by_distress():
    a = [_rated(0, potholes=4, patching=2), _rated(1, potholes=3), _rated(2), {"status": "failed", "pass_id": "outbound", "section_id": "0+300"}]
    b = [_rated(0, potholes=5, patching=4), _rated(1), _rated(2, bleeding=None), _rated(3)]
    c = pilot.compare(a, b)
    n = len(ASKED)
    assert (c["sections_compared"], c["only_in_b"], c["judgements"]) == (3, 1, 3 * n)
    assert c["status_agreement"] == pytest.approx((3 * n - 2) / (3 * n))
    assert (c["both_present"], c["degree_exact"], c["degree_within_one"]) == (2, 0.0, 0.5)
    same = pilot.compare(a, a)
    assert same["status_agreement"] == 1.0 and same["degree_exact"] == 1.0
    assert pilot.compare([], b)["status_agreement"] is None


# --- the command ------------------------------------------------------------------------------

def test_the_command_is_a_dry_run_unless_told_otherwise(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    v, psi = h.road(100)
    manifest = h.write_survey(tmp_path, v, psi, 50, 600)
    assert cli.main(["all", str(manifest)]) == 0
    capsys.readouterr()
    assert cli.main(["rate", str(manifest), "--model", MODEL, "--run-id", "p1", "--pilot", "3"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "3 requests" in out and "$" in out
    record = json.loads((tmp_path / "out" / "ratings" / "p1" / "run.json").read_text())
    assert record["executed"] is False and record["requests"] == 3 and record["model"] == MODEL
    assert not (tmp_path / "out" / "ratings" / "ledger.jsonl").exists()
    assert cli.main(["rate", str(manifest), "--model", MODEL, "--run-id", "p2", "--execute"]) == 1      # no cap, no run
    assert "cap" in capsys.readouterr().err
    assert not (tmp_path / "out" / "ratings" / "p2").exists()


def test_the_pilot_report_gives_cost_and_agreement_and_claims_no_accuracy(tmp_path):
    job_list, _ = rater.jobs(survey(tmp_path, sections=3, per_section=4, size=(320, 180)), 100.0, 10.0)
    answers = {"r1": {"potholes": {"status": "present", "degree": 4, "frames": [2], "count": 1}},
               "r2": {"potholes": {"status": "present", "degree": 3, "frames": [2, 3], "count": 2}}}
    for run_id, present in answers.items():
        client = FakeClient(lambda reqs, present=present: [ok(r["custom_id"], json.dumps(answer(4, present))) for r in reqs[:2]]
                            + [ok(reqs[2]["custom_id"], "", stop="refusal")])
        rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, run_id, cap_usd=50.0, execute=True, client=client)
        rater.collect(tmp_path, METHOD, PROMPT, run_id, client)
    rater.run(tmp_path, METHOD, PROMPT, job_list, MODEL, "never-collected", cap_usd=50.0, execute=True, client=FakeClient([]))
    with pytest.raises(FileNotFoundError, match="collected"):
        pilot.report(tmp_path, ["r1", "never-collected"])
    rep = pilot.report(tmp_path, ["r1", "r2"])
    assert json.loads((tmp_path / "ratings" / "pilot_report.json").read_text()) == rep
    one = rep["runs"][0]
    assert (one["run_id"], one["model"], one["requests"], one["rated"], one["failures"]) == ("r1", MODEL, 3, 2, {"refusal": 1})
    assert one["cost_usd"] > 0 and one["cost_per_request_usd"] == pytest.approx(one["cost_usd"] / 3, abs=1e-4)
    assert one["frames_not_visible_share"] == 0.0
    pair = rep["pairs"][0]
    assert (pair["a"], pair["b"], pair["sections_compared"], pair["both_present"]) == ("r1", "r2", 2, 2)
    assert pair["status_agreement"] == 1.0 and pair["degree_exact"] == 0.0 and pair["degree_within_one"] == 1.0
    assert "right" in rep["note"]
    text = json.dumps(rep).lower()
    assert "accuracy" not in text and "engineer" not in text
