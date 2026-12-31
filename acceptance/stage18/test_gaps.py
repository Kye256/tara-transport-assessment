"""Stage 18: what the pictures do not show is a gap in the survey, not a question for a person.

A distress that raters could not judge is recorded as not assessable, never as absent. Only a finding
that nothing confirms still waits. No test calls the API.
"""

from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path

import pytest
import yaml

from condition import cli, consensus
from condition.manifest import load_manifest

from acceptance.stage09 import helpers as h

RULES = consensus.load_rules()
WET = {"surfacing_cracks": h.cannot_tell("wet road")}
CRACKS = {"surfacing_cracks": h.present(3, 4)}


def vote(status: str = "absent", run: str = "a", degree: int | None = None) -> dict:
    """One rating of one distress as ``combine`` takes it."""
    found, judged = status == "present", status != "not_assessable"
    return {"run_id": run, "pass_id": "out", "model": "m", "status": status, "degree": degree if found else 0 if judged else None,
            "extent": 3 if found else None, "affected_length_m": 20.0 if found else 0.0 if judged else None,
            "assessed_length_m": 100.0, "count": None, "at_m": [], "reason": None if judged else f"wet, says {run}"}


def votes(absent: int = 0, unable: int = 0, present: int = 0) -> list[dict]:
    kinds = ["absent"] * absent + ["not_assessable"] * unable + ["present"] * present
    return [vote(kind, run=f"r{n}", degree=3) for n, kind in enumerate(kinds)]


def make(root: Path, name: str = "c1", runs: str = "a,b") -> int:
    return cli.main(["consensus", str(root / "survey.yaml"), "--runs", runs, "--name", name])


def rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def base(root: Path, kind: str = "consensus") -> Path:
    return root / "out" / kind / "c1"


# --- the rule ----------------------------------------------------------------------------------

@pytest.mark.parametrize("ratings,status,confidence", [
    (votes(unable=2), "not_assessable", None),
    (votes(absent=1, unable=1), "not_assessable", None),           # one "not found" is not confirmed by "cannot tell"
    (votes(absent=2, unable=4), "not_assessable", None),           # two do not speak for four that could not tell
    (votes(absent=3, unable=3), "not_assessable", None),           # half is not more than half
    (votes(absent=4, unable=2), "absent", "high"),
    (votes(present=4, unable=2), "present", "high"),
    (votes(present=1, unable=1), "queued", None),                  # a finding is never turned into a gap
    (votes(present=3, unable=3), "queued", None),
    (votes(present=1, absent=1, unable=4), "queued", None),
])
def test_only_a_finding_that_nothing_confirms_waits(ratings, status, confidence):
    got = consensus.combine(RULES, ratings)
    assert (got["status"], got["confidence"]) == (status, confidence)
    assert "not_assessable" in got["reasons"] and got["ratings"] == ratings
    if status == "not_assessable":
        assert got["reasons"] == ["not_assessable"] and got["taken_from"] is None
        assert all(got[key] is None for key in consensus.VALUE_KEYS)          # no zero that could be read as sound
    if status == "queued":
        assert "too_few_ratings" in got["reasons"] or "disagreement" in got["reasons"]


def test_a_gap_says_why_in_the_words_of_the_raters():
    got = consensus.combine(RULES, [vote("not_assessable", "a"), vote("not_assessable", "b"), vote(run="c")])
    assert got["reason"] == "wet, says a; wet, says b"
    same = [{**vote("not_assessable", run), "reason": "wet"} for run in ("a", "b")]
    assert consensus.combine(RULES, same)["reason"] == "wet"


@pytest.mark.parametrize("change,word", [
    (lambda d: d.pop("min_judged_share"), "min_judged_share"),
    (lambda d: d.update(min_judged_share=1.0), "min_judged_share"),
    (lambda d: d.update(min_judged_share=-0.1), "min_judged_share"),
    (lambda d: d.update(min_judged_share="half"), "min_judged_share"),
])
def test_a_rules_file_that_cannot_hold_is_refused(change, word, tmp_path):
    data = yaml.safe_load(consensus.DEFAULT_RULES.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(consensus.ConsensusError, match=word):
        consensus.load_rules(path)


def test_a_rules_file_can_still_send_them_to_a_person(tmp_path):
    data = yaml.safe_load(consensus.DEFAULT_RULES.read_text())
    data["reasons"]["note"].remove("not_assessable")
    data["reasons"]["withhold_distress"].append("not_assessable")
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data))
    got = consensus.combine(consensus.load_rules(path), votes(unable=2))
    assert (got["status"], got["reason"], got["reasons"]) == ("queued", None, ["not_assessable", "too_few_ratings"])


# --- the consensus -----------------------------------------------------------------------------

@pytest.fixture
def wet(tmp_path) -> Path:
    """0+000 cracks: neither drive can tell. 0+100: the way back cannot. 0+200: one run alone found them. 0+300: nothing at all can be judged."""
    h.survey(tmp_path)
    blind = {did: h.cannot_tell("spray") for did in h.ASKED}
    common = {("out", 0): WET, ("back", 0): WET, ("back", 1): WET, ("out", 3): blind, ("back", 3): blind}
    h.rate(tmp_path, "a", {**common, ("out", 1): CRACKS, ("out", 2): CRACKS})
    h.rate(tmp_path, "b", {**common, ("out", 1): CRACKS, ("out", 2): WET})
    assert make(tmp_path) == 0
    return tmp_path


def test_gaps_do_not_wait_and_unconfirmed_findings_do(wet):
    recs = h.records(wet)
    d = recs["0+000"]["distresses"]["surfacing_cracks"]
    assert (d["status"], d["confidence"], d["gap_passes"], d["reason"]) == ("not_assessable", None, ["out", "back"], "wet road")
    assert recs["0+000"]["queued"] == [] and recs["0+000"]["confidence"] == "high"       # of what could be judged
    assert recs["0+200"]["queued"] == ["surfacing_cracks"]
    assert [(r["section_id"], r["passes"], r["reasons"]) for r in rows(base(wet) / "queue.csv")] == [
        ("0+200", "out", "too_few_ratings;not_assessable")]
    nothing = recs["0+300"]
    assert nothing["queued"] == [] and nothing["confidence"] is None


def test_a_section_seen_from_one_drive_says_that_the_other_could_not_tell(wet):
    d = h.records(wet)["0+100"]["distresses"]["surfacing_cracks"]
    assert (d["status"], d["degree"], d["taken_from"]["pass_id"], d["gap_passes"]) == ("present", 3, "out", ["back"])
    row = next(r for r in rows(base(wet) / "consensus.csv") if (r["section_id"], r["distress"]) == ("0+100", "surfacing_cracks"))
    assert row["gap_passes"] == "back"


def test_gaps_are_listed_and_counted(wet, capsys):
    listed = rows(base(wet) / "gaps.csv")
    assert len(listed) == 3 + 2 * len(h.ASKED)
    assert [(r["section_id"], r["pass_id"], r["distress"], r["reason"]) for r in listed[:3]] == [
        ("0+000", "out", "surfacing_cracks", "wet road"), ("0+000", "back", "surfacing_cracks", "wet road"),
        ("0+100", "back", "surfacing_cracks", "wet road")]
    gaps = json.loads((base(wet) / "summary.json").read_text())["gaps"]
    assert gaps["judgements"] == len(listed) and gaps["sections"] == 3 and gaps["sections_all"] == 1
    assert gaps["by_distress"]["surfacing_cracks"] == 5 and sum(gaps["by_distress"].values()) == len(listed)
    capsys.readouterr()
    make(wet)
    assert re.search(rf"\b{len(listed)}\b.*could not be judged", capsys.readouterr().out)


@pytest.mark.parametrize("case", ["failed_rating", "missing_rating", "thin_section", "off_line"])
def test_a_drive_with_something_wrong_waits_even_where_nothing_could_be_judged(case, tmp_path):
    h.survey(tmp_path, usable={("back", 1): 4} if case == "thin_section" else None,
             off_line={("back", 1)} if case == "off_line" else set())
    h.rate(tmp_path, "a", {("back", 1): WET})
    h.rate(tmp_path, "b", {("back", 1): WET}, failed={("back", 1): "max_tokens"} if case == "failed_rating" else None,
           skip={("back", 1)} if case == "missing_rating" else set())
    make(tmp_path)
    d = h.records(tmp_path)["0+100"]["distresses"]["surfacing_cracks"]
    assert d["passes"]["back"]["status"] == "queued" and d["passes"]["back"]["reason"] is None and d["gap_passes"] == []


def test_a_person_can_still_fill_a_gap(wet):
    out = load_manifest(wet / "survey.yaml").out_dir
    with pytest.raises(consensus.ConsensusError, match="waits"):
        consensus.record_decision(out, h.METHOD, "c1", "0+000", "surfacing_cracks", {"status": "absent"}, by="A. Engineer")
    consensus.record_decision(out, h.METHOD, "c1", "0+000", "surfacing_cracks", {"status": "absent"}, by="A. Engineer", pass_id="out")
    d = h.records(wet)["0+000"]["distresses"]["surfacing_cracks"]
    assert (d["status"], d["confidence"], d["gap_passes"]) == ("absent", "person", ["back"])
    assert [r["pass_id"] for r in rows(base(wet) / "gaps.csv") if r["section_id"] == "0+000"] == ["back"]


def test_a_consensus_made_before_gaps_were_recorded_is_refused(wet):
    path = base(wet) / "consensus.jsonl"
    old = [json.loads(line) for line in path.read_text().splitlines()]
    for r in old:
        for d in r["distresses"].values():
            del d["gap_passes"]
    path.write_text("".join(json.dumps(r) + "\n" for r in old))
    with pytest.raises(consensus.ConsensusError, match="another name"):
        consensus.load(wet / "out", "c1")


# --- the exports -------------------------------------------------------------------------------

def test_the_exports_never_show_a_gap_as_sound_road(wet):
    assert cli.main(["export", str(wet / "survey.yaml"), "--name", "c1", "--segments", "400"]) == 0
    folder = base(wet, "export")
    table = {r["section_id"]: r for r in rows(folder / "sections.csv")}
    first, second = table["0+000"], table["0+100"]
    assert (first["surfacing_cracks_status"], first["surfacing_cracks_degree"], first["surfacing_cracks_gap_passes"]) == (
        "not_assessable", "", "out;back")
    assert (second["surfacing_cracks_status"], second["surfacing_cracks_gap_passes"]) == ("present", "back")
    assert first["gaps"] == "surfacing_cracks" and second["gaps"] == "surfacing_cracks" and table["0+200"]["gaps"] == ""
    segment = next(r for r in rows(folder / "segments_400m.csv") if r["distress"] == "surfacing_cracks")
    assert (segment["not_assessable_m"], segment["judged_m"], segment["queued_m"]) == ("200.0", "100.0", "100.0")
    gaps = rows(folder / "gaps.csv")
    assert len(gaps) == 3 + 2 * len(h.ASKED)
    assert {"direction", "distress", "reason", "models", "rules_version", "image_list_sha256"} <= set(gaps[0])


def test_the_report_says_how_much_could_not_be_judged(wet):
    cli.main(["export", str(wet / "survey.yaml"), "--name", "c1", "--segments", "400"])
    text = (base(wet, "export") / "report.html").read_text(encoding="utf-8")
    opening = text[text.index('id="coverage"'):text.index("</section>")]
    assert "could not be judged" in opening and "3 of 4" in opening
    assert "back: could not be assessed" in text                    # 0+100, pointed at


@pytest.mark.skipif(not os.environ.get("TARA_RATED_SURVEY"), reason="TARA_RATED_SURVEY not set")
def test_on_real_ratings_only_findings_wait(tmp_path):
    """On the recorded pilot answers: everything still waiting for its own sake was found by some rating."""
    m = load_manifest(os.environ["TARA_RATED_SURVEY"])
    runs = sorted(p.parent.name for p in (m.out_dir / "ratings").glob("*/ratings.jsonl"))
    summary = consensus.build(m, h.METHOD, RULES, runs, "stage18", out_dir=tmp_path)
    print("\n" + consensus.describe(summary))
    for line in (tmp_path / "consensus.jsonl").read_text().splitlines():
        r = json.loads(line)
        held = {s["pass_id"] for s in r["section_reasons"] if s["reason"] in RULES.withhold_section}
        for d in r["distresses"].values():
            for pass_id, p in d["passes"].items():
                if p["status"] == "queued" and pass_id not in held:
                    assert any(v["status"] == "present" for v in p["ratings"])
