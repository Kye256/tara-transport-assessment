"""The last section's real length, a collect that is stopped part way, and what counts as a refused schema."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from condition import method as M
from condition import rater, rating
from condition.ledger import Ledger
from condition.tests.test_rater_limits import _jobs

METHOD = M.load_method()
PROMPT = M.render_prompt(METHOD)
MODEL = "claude-opus-5-5"


# --- the last section ------------------------------------------------------------------------

def _rows(count: int) -> list[dict]:
    return [{"pass_id": "out", "section_index": str(i // 10), "section_id": f"0+{i // 10 * 100:03d}",
             "target_chainage_m": str(i * 10 + 5), "status": "ok", "flags": "", "view_width": "64", "view_height": "36",
             "view_path": "x.jpg", "view_sha256": "0"} for i in range(count)]


def test_the_last_section_ends_where_the_road_ends() -> None:
    job_list, _ = rater.jobs(_rows(14), 100.0, 10.0, road_length_m=138.0)
    assert [(j["chainage_start_m"], j["chainage_end_m"]) for j in job_list] == [(0.0, 100.0), (100.0, 138.0)]


def test_a_short_last_section_seen_whole_is_assessed_whole() -> None:
    job = rater.jobs(_rows(14), 100.0, 10.0, road_length_m=138.0)[0][1]
    answer = {"frames": [{"frame": n, "road_visible": "clear"} for n in range(1, 5)], "comment": "",
              "distresses": {d["id"]: {"status": "absent", "degree": 0} for d in METHOD.asked}}
    meta = {**job, "frame_chainages_m": [f["target_chainage_m"] for f in job["frames"]], "model": MODEL,
            "prompt_version": PROMPT.version, "image_sha256": ["0"] * 4}
    row = rating.section_rating(METHOD, answer, meta)
    assert row["length_m"] == 38.0 and row["assessed_length_m"] == 38.0 and row["assessed_share"] == 1.0


def test_frames_beyond_the_road_are_refused() -> None:
    with pytest.raises(rater.RaterError, match="run frames again"):
        rater.jobs(_rows(14), 100.0, 10.0, road_length_m=90.0)


# --- a collect that is stopped part way --------------------------------------------------------

def _sent(root: Path) -> NS:
    batches = NS(create=lambda requests: NS(id="b1"), retrieve=lambda _id: NS(processing_status="ended"),
                 results=lambda _id: iter([_result("outbound-0"), _result("outbound-1")]))
    client = NS(messages=NS(batches=batches))
    rater.run(root, METHOD, PROMPT, _jobs(root), MODEL, "r1", cap_usd=50.0, execute=True, client=client)
    return client


def _result(custom_id: str) -> NS:
    message = NS(stop_reason="refusal", content=[], usage=NS(input_tokens=1000, output_tokens=100))
    return NS(custom_id=custom_id, result=NS(type="succeeded", message=message))


@pytest.mark.parametrize("owner, name", [(Ledger, "settle"), (Path, "replace")])
def test_a_collect_stopped_part_way_can_be_finished(tmp_path: Path, monkeypatch, owner: type, name: str) -> None:
    client = _sent(tmp_path)
    ledger = Ledger(tmp_path / "ratings" / "ledger.jsonl")
    reserved = ledger.committed_usd()

    def stop(*_a, **_k):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(owner, name, stop)
        with pytest.raises(KeyboardInterrupt):
            rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert not (tmp_path / "ratings" / "r1" / "ratings.jsonl").exists()      # never a file that looks finished
    done = rater.collect(tmp_path, METHOD, PROMPT, "r1", client)
    assert ledger.committed_usd() == pytest.approx(done["cost_usd"], abs=1e-4)                # counted once
    assert 0 < ledger.committed_usd() < reserved
    rows = [json.loads(x) for x in (tmp_path / "ratings" / "r1" / "ratings.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and [p.name for p in (tmp_path / "ratings" / "r1").glob("*.tmp")] == []


# --- what counts as a refused schema -----------------------------------------------------------

class Http400(Exception):
    status_code = 400


def _check(root: Path, message: str) -> dict:
    def create(**_kw):
        raise Http400(message)
    return rater.check_schema(root, METHOD, MODEL, "c1", cap_usd=1.0, execute=True, client=NS(messages=NS(create=create)))


@pytest.mark.parametrize("message", [
    "Your credit balance is too low to access the Anthropic API.",
    "You have reached your specified API usage limits.",
])
def test_a_400_about_money_is_not_a_refused_schema(tmp_path: Path, message: str) -> None:
    with pytest.raises(rater.RaterError, match="could not be made"):
        _check(tmp_path, message)
    assert not (tmp_path / "ratings" / "schema_checks.jsonl").exists()


@pytest.mark.parametrize("message", [
    "The compiled grammar is too large, which would cause performance issues.",
    "Schema is too complex for compilation.",
    "output_config.format.schema: For 'object' type, 'additionalProperties' must be set to false",
])
def test_a_400_about_the_schema_is_a_refusal(tmp_path: Path, message: str) -> None:
    done = _check(tmp_path, message)
    assert done["ok"] is False and done["error"] == message
