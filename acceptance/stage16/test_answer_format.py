"""Stage 16: an answer format the API accepts, and a check against the real API before any paid batch.

The stage 5 schema (one object per distress, each a choice of three shapes) was refused by the API:
"The compiled grammar is too large". The answer is now a list of one small shape, turned back into
the stage 5 answer before anything else reads it. No test here calls the API.
"""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace as NS

import pytest

from condition import cli, rater
from condition import method as M
from condition.ledger import Ledger
from config import parameters as P

from acceptance.stage03 import helpers as h

METHOD = M.load_method()
ASKED = [d["id"] for d in METHOD.asked]
COUNTED = [d["id"] for d in METHOD.asked if d.get("count")]
MODEL = "claude-opus-5-5"
N = 4


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def wire(present: dict | None = None, n: int = N) -> dict:
    """An answer as the model gives it: every distress once, in a list, every field filled."""
    entries = []
    for did in ASKED:
        e = {"id": did, "status": "absent", "degree": 0, "frames": [], "count": 0, "reason": ""}
        e.update((present or {}).get(did, {}))
        entries.append(e)
    return {"frames": [{"frame": i, "road_visible": "clear", "hidden_by": ""} for i in range(1, n + 1)],
            "distresses": entries, "comment": ""}


# --- the schema -------------------------------------------------------------------------------

def test_the_schema_is_one_small_shape_in_a_list():
    schema = M.answer_schema(METHOD)
    assert sorted(schema["properties"]) == ["comment", "distresses", "frames"]
    d = schema["properties"]["distresses"]
    assert d["type"] == "array"
    item = d["items"]
    assert sorted(item["properties"]) == ["count", "degree", "frames", "id", "reason", "status"]
    assert item["properties"]["id"]["enum"] == ASKED
    assert item["properties"]["status"]["enum"] == ["present", "absent", "not_assessable"]
    assert item["properties"]["degree"]["enum"] == [0, 1, 2, 3, 4, 5]
    assert item["properties"]["frames"] == {"type": "array", "items": {"type": "integer"}}


def test_the_schema_has_nothing_that_makes_a_grammar_large():
    schema = M.answer_schema(METHOD)
    for node in _walk(schema):
        assert not {"anyOf", "oneOf", "allOf", "$ref", "$defs"} & set(node)
        assert not isinstance(node.get("type"), list)                     # a type list is a union too
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert sorted(node["required"]) == sorted(node["properties"])  # nothing optional
    # The form that compiled on the real API on 12 Dec 2026 was 1,191 bytes; the refused ones were 6,442 and 10,500.
    assert len(json.dumps(schema)) < 2000
    assert M.answer_schema(METHOD) == schema


def test_the_schema_has_a_hash_that_follows_its_content():
    a = rater.schema_sha256(METHOD)
    assert len(a) == 64 and a == rater.schema_sha256(METHOD)
    other = dataclasses.replace(METHOD, asked=METHOD.asked[:-1])
    assert rater.schema_sha256(other) != a


# --- from the model's list to the stage 5 answer ----------------------------------------------

def test_a_list_answer_becomes_the_stage_5_answer():
    w = wire({"potholes": {"status": "present", "degree": 4, "frames": [2, 3], "count": 2},
              "crocodile_cracks": {"status": "present", "degree": 3, "frames": [1], "reason": "wheel path"},
              "bleeding": {"status": "not_assessable", "reason": "wet surface"}})
    a = M.answer_from_wire(METHOD, w)
    assert a["frames"] == w["frames"] and a["comment"] == ""
    assert list(a["distresses"]) == ASKED
    assert a["distresses"]["potholes"] == {"status": "present", "degree": 4, "frames": [2, 3], "count": 2}
    assert a["distresses"]["crocodile_cracks"] == {"status": "present", "degree": 3, "frames": [1]}
    assert a["distresses"]["bleeding"] == {"status": "not_assessable", "reason": "wet surface"}
    untouched = [d for d in ASKED if d not in ("potholes", "crocodile_cracks", "bleeding")]
    assert untouched and all(a["distresses"][d] == {"status": "absent"} for d in untouched)
    M.validate_answer(METHOD, a, N)
    assert M.answer_from_wire(METHOD, a) == a                              # an answer already in that form is left alone


@pytest.mark.parametrize("change, message", [
    (lambda w: w["distresses"].pop(), "missing"),
    (lambda w: w["distresses"].append(dict(w["distresses"][0])), "twice"),
    (lambda w: w["distresses"][0].update(id="rutting"), "not asked"),
    (lambda w: w["distresses"][0].update(degree=3), "absent"),                                  # absent, yet a degree
    (lambda w: w["distresses"][0].update(frames=[1]), "absent"),
    (lambda w: w["distresses"][0].update(count=2), "absent"),
    (lambda w: w["distresses"][0].update(status="not_assessable"), "reason"),
    (lambda w: w["distresses"][0].update(status="not_assessable", reason="glare", degree=2), "not_assessable"),
    (lambda w: w["distresses"][0].update(status="present", degree=0, frames=[1]), "degree"),
    (lambda w: w["distresses"][0].pop("degree"), "degree"),
    (lambda w: w.update(distresses="none"), "distresses"),
])
def test_an_answer_that_contradicts_itself_is_refused_not_repaired(change, message):
    w = wire()
    change(w)
    with pytest.raises(M.AnswerError, match=message):
        M.answer_from_wire(METHOD, w)


def test_counts_are_held_to_what_was_asked():
    counted, plain = COUNTED[0], next(d for d in ASKED if d not in COUNTED)
    with pytest.raises(M.AnswerError, match="count"):
        M.answer_from_wire(METHOD, wire({plain: {"status": "present", "degree": 2, "frames": [1], "count": 3}}))
    a = M.answer_from_wire(METHOD, wire({counted: {"status": "present", "degree": 2, "frames": [1], "count": 0}}))
    with pytest.raises(M.AnswerError, match="count"):
        M.validate_answer(METHOD, a, N)                                    # stage 5's own rule still catches it


def test_a_result_in_the_list_form_becomes_a_rating_row(tmp_path):
    job = {"custom_id": "outbound-0", "pass_id": "outbound", "section_index": 0, "section_id": "0+000",
           "chainage_start_m": 0.0, "chainage_end_m": 100.0, "spacing_m": 10.0, "targets": N,
           "frames": [{"view_path": f"f{i}.jpg", "view_sha256": "0" * 64, "width": 320, "height": 180,
                       "target_chainage_m": 5.0 + 10 * i} for i in range(N)]}
    prompt = M.render_prompt(METHOD)
    record = {"model": MODEL, "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
              "method_id": METHOD.id, "method_version": METHOD.version, "method_sha256": METHOD.sha256}

    def result(answer: dict):
        return NS(custom_id="outbound-0", result=NS(type="succeeded", message=NS(
            content=[NS(type="text", text=json.dumps(answer))], stop_reason="end_turn",
            usage=NS(input_tokens=3000, output_tokens=900))))

    good = wire({"potholes": {"status": "present", "degree": 4, "frames": [2], "count": 2}})
    row = rater.row_from_result(METHOD, record, job, "r1", result(good))
    assert row["status"] == "rated" and row["distresses"]["potholes"]["degree"] == 4
    assert row["answer"] == M.answer_from_wire(METHOD, good)
    assert row["usage"] == {"input_tokens": 3000, "output_tokens": 900} and row["prompt_version"] == prompt.version

    bad = wire({"potholes": {"status": "absent", "degree": 4}})
    row = rater.row_from_result(METHOD, record, job, "r1", result(bad))
    assert row["status"] == "failed" and row["failure"] == "invalid_answer" and "potholes" in row["detail"]
    assert "distresses" not in row and json.loads(row["raw"]) == bad and row["cost_usd"] > 0


# --- the prompt -------------------------------------------------------------------------------

def test_the_prompt_tells_the_model_how_to_fill_the_list():
    p = M.render_prompt(METHOD)
    assert p.version == "section_v2" == M.DEFAULT_PROMPT_VERSION
    for did in ASKED:
        assert f"[{did}]" in p.text
    assert "exactly once" in p.text and "`id`" in p.text
    for field in ("`degree`", "`frames`", "`count`", "`reason`"):
        assert field in p.text
    assert "{{" not in p.text
    old = M.render_prompt(METHOD, "section_v1")                            # rows made with it stay traceable
    assert old.version == "section_v1" and old.sha256 != p.sha256


# --- the check against the real API -----------------------------------------------------------

class Refused(Exception):
    status_code = 400


class FakeClient:
    """Stands in for anthropic.Anthropic: a direct request that answers, refuses, or breaks."""

    def __init__(self, fail: Exception | None = None):
        self.sent, self.batches, self.fail = [], [], fail
        self.messages = NS(create=self._create, batches=NS(create=self._batch))

    def _create(self, **kw):
        self.sent.append(kw)
        if self.fail is not None:
            raise self.fail
        return NS(stop_reason="max_tokens", content=[], usage=NS(input_tokens=848, output_tokens=16))

    def _batch(self, requests):
        self.batches.append(requests)
        return NS(id=f"msgbatch_{len(self.batches)}", processing_status="in_progress")


def checks(root) -> list[dict]:
    path = root / "ratings" / "schema_checks.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_schema_check_is_a_dry_run_unless_told_otherwise(tmp_path):
    client = FakeClient()
    done = rater.check_schema(tmp_path, METHOD, MODEL, "check-1", client=client)
    assert done["executed"] is False and done["ok"] is None and client.sent == []
    assert not (tmp_path / "ratings").exists()
    with pytest.raises(rater.RaterError, match="cap"):
        rater.check_schema(tmp_path, METHOD, MODEL, "check-1", execute=True, client=client)
    assert client.sent == [] and not rater.schema_checked(tmp_path, METHOD, MODEL)


def test_a_schema_the_api_accepts_is_recorded(tmp_path):
    client = FakeClient()
    done = rater.check_schema(tmp_path, METHOD, MODEL, "check-1", cap_usd=1.0, execute=True, client=client)
    assert done["executed"] and done["ok"] is True and done["error"] is None
    assert done["model"] == MODEL and done["schema_sha256"] == rater.schema_sha256(METHOD)
    (sent,) = client.sent
    assert sent["model"] == MODEL and sent["max_tokens"] == P.RATING_SCHEMA_CHECK_MAX_TOKENS <= 64
    assert sent["output_config"]["format"] == {"type": "json_schema", "schema": M.answer_schema(METHOD)}
    assert "image" not in json.dumps(sent["messages"])                     # text only: no frame leaves for a check
    assert done["cost_usd"] == pytest.approx((848 * P.RATING_MODELS[MODEL]["input"]
                                              + 16 * P.RATING_MODELS[MODEL]["output"]) / 1e6)   # full price, not batch
    entries = Ledger(tmp_path / "ratings" / "ledger.jsonl").entries()
    assert [e["kind"] for e in entries] == ["reserved", "actual"] and entries[0]["usd"] >= entries[1]["usd"] > 0
    assert entries[0]["usd"] < 0.10
    assert checks(tmp_path) == [done] and rater.schema_checked(tmp_path, METHOD, MODEL)
    assert not rater.schema_checked(tmp_path, METHOD, "claude-fable-5-2")  # each model is checked for itself


def test_a_schema_the_api_refuses_is_recorded_as_refused(tmp_path):
    client = FakeClient(fail=Refused("The compiled grammar is too large, which would cause performance issues."))
    done = rater.check_schema(tmp_path, METHOD, MODEL, "check-1", cap_usd=1.0, execute=True, client=client)
    assert done["ok"] is False and "compiled grammar is too large" in done["error"] and done["cost_usd"] == 0
    assert checks(tmp_path) == [done] and not rater.schema_checked(tmp_path, METHOD, MODEL)
    assert Ledger(tmp_path / "ratings" / "ledger.jsonl").committed_usd() == 0
    ok = rater.check_schema(tmp_path, METHOD, MODEL, "check-2", cap_usd=1.0, execute=True, client=FakeClient())
    assert ok["ok"] and rater.schema_checked(tmp_path, METHOD, MODEL)      # the latest check is the one that counts


def test_a_check_that_could_not_be_made_is_an_error_not_a_refusal(tmp_path):
    client = FakeClient(fail=ConnectionError("no route to host"))
    with pytest.raises(rater.RaterError, match="no route to host"):
        rater.check_schema(tmp_path, METHOD, MODEL, "check-1", cap_usd=1.0, execute=True, client=client)
    assert checks(tmp_path) == [] and not rater.schema_checked(tmp_path, METHOD, MODEL)
    assert [e["kind"] for e in Ledger(tmp_path / "ratings" / "ledger.jsonl").entries()] == ["reserved"]


def test_a_check_of_another_schema_does_not_count(tmp_path):
    rater.check_schema(tmp_path, METHOD, MODEL, "check-1", cap_usd=1.0, execute=True, client=FakeClient())
    path = tmp_path / "ratings" / "schema_checks.jsonl"
    path.write_text(path.read_text().replace(rater.schema_sha256(METHOD), "0" * 64))
    assert not rater.schema_checked(tmp_path, METHOD, MODEL)


# --- the command ------------------------------------------------------------------------------

@pytest.fixture
def survey(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    v, psi = h.road(100)
    manifest = h.write_survey(tmp_path, v, psi, 50, 600)
    assert cli.main(["all", str(manifest)]) == 0
    capsys.readouterr()
    return manifest


def test_the_command_checks_the_schema_as_a_dry_run_first(survey, capsys, monkeypatch):
    monkeypatch.setattr("anthropic.Anthropic", lambda *a, **k: pytest.fail("a dry run creates no client"))
    assert cli.main(["rate", str(survey), "--model", MODEL, "--run-id", "c1", "--check-schema"]) == 0
    assert "DRY RUN" in capsys.readouterr().out
    assert cli.main(["rate", str(survey), "--model", MODEL, "--run-id", "c1", "--check-schema", "--execute"]) == 1
    assert "cap" in capsys.readouterr().err


def test_a_paid_run_from_the_command_needs_a_passed_schema_check(survey, capsys, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("anthropic.Anthropic", lambda *a, **k: client)
    paid = ["rate", str(survey), "--model", MODEL, "--pilot", "2", "--cap-usd", "5", "--execute"]
    assert cli.main([*paid, "--run-id", "p1"]) == 1
    assert "--check-schema" in capsys.readouterr().err
    assert client.batches == [] and not (survey.parent / "out" / "ratings" / "p1").exists()
    assert not (survey.parent / "out" / "ratings" / "ledger.jsonl").exists()

    assert cli.main(["rate", str(survey), "--model", MODEL, "--run-id", "c1", "--check-schema",
                     "--cap-usd", "5", "--execute"]) == 0
    assert "accepted" in capsys.readouterr().out
    assert cli.main([*paid, "--run-id", "p1"]) == 0
    assert len(client.batches) == 1 and len(client.batches[0]) == 2

    client.fail = Refused("The compiled grammar is too large")
    assert cli.main(["rate", str(survey), "--model", MODEL, "--run-id", "c2", "--check-schema",
                     "--cap-usd", "5", "--execute"]) == 1
    assert "compiled grammar is too large" in capsys.readouterr().err
    assert cli.main([*paid, "--run-id", "p2"]) == 1                        # the refusal now stands in the way
    assert len(client.batches) == 1
