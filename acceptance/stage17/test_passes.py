"""Stage 17: ratings are compared within one drive, and each drive keeps its own value.

Two drives in opposite directions look at opposite lanes. They can differ and both be right, so a
difference between them is recorded, never a reason to ask a person. No test calls the API.
"""

from __future__ import annotations

import csv
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

from condition import cli, consensus, review
from condition.manifest import load_manifest

from acceptance.stage09 import helpers as h

METHOD = h.METHOD
WHEN = datetime(2026, 12, 26, 9, 30, tzinfo=timezone.utc)
POT3 = {"potholes": h.present(3, 2, count=2)}
POT5 = {"potholes": h.present(5, 3, count=4)}
EDGE = {"edge_break": h.present(3, 6)}


def make(root: Path, name: str = "c1") -> int:
    return cli.main(["consensus", str(root / "survey.yaml"), "--runs", "a,b", "--name", name])


def both_runs(root: Path, answers: dict, **more) -> None:
    for run in ("a", "b"):
        h.rate(root, run, answers, **more)


def summary(root: Path) -> dict:
    return json.loads((root / "out" / "consensus" / "c1" / "summary.json").read_text())


def rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def decide(root: Path, pass_id: str | None = None, distress: str = "potholes", section: str = "0+100", **decision) -> dict:
    out = load_manifest(root / "survey.yaml").out_dir
    return consensus.record_decision(out, METHOD, "c1", section, distress, decision, by="A. Engineer", now=WHEN, pass_id=pass_id)


# --- each drive keeps its own value ------------------------------------------------------------

def test_an_edge_break_on_one_side_is_settled_and_both_sides_are_kept(tmp_path):
    h.survey(tmp_path)
    both_runs(tmp_path, {("out", 1): EDGE})
    assert make(tmp_path) == 0
    rec = h.records(tmp_path)["0+100"]
    assert rec["confidence"] == "high" and rec["queued"] == []
    d = rec["distresses"]["edge_break"]
    assert set(d["passes"]) == {"out", "back"}
    out, back = d["passes"]["out"], d["passes"]["back"]
    assert (out["status"], out["degree"], out["affected_length_m"], out["confidence"]) == ("present", 3, 60.0, "high")
    assert (back["status"], back["degree"], back["confidence"]) == ("absent", 0, "high")
    # The section takes its worse drive, whole, and says which it was and that the other differs.
    assert (d["status"], d["degree"], d["affected_length_m"], d["taken_from"]["pass_id"]) == ("present", 3, 60.0, "out")
    assert d["passes_differ"] is True and rec["distresses"]["potholes"]["passes_differ"] is False
    assert len(d["ratings"]) == 4 and [r["pass_id"] for r in out["ratings"]] == ["out", "out"]


def test_the_section_takes_the_worse_drive_and_the_lower_confidence(tmp_path):
    h.survey(tmp_path)
    h.rate(tmp_path, "a", {("out", 1): POT5, ("back", 1): {"potholes": h.present(2, 2, count=1)}})
    h.rate(tmp_path, "b", {("out", 1): POT5, ("back", 1): POT3})
    make(tmp_path)
    d = h.records(tmp_path)["0+100"]["distresses"]["potholes"]
    assert (d["degree"], d["count"], d["taken_from"]["pass_id"]) == (5, 4, "out")     # not added up: both cameras can see one pothole
    assert (d["passes"]["out"]["confidence"], d["passes"]["back"]["confidence"], d["confidence"]) == ("high", "medium", "medium")
    assert d["passes"]["back"]["degree"] == 3


def test_runs_that_differ_within_one_drive_still_wait_and_the_other_drive_keeps_its_value(tmp_path):
    h.survey(tmp_path)
    h.rate(tmp_path, "a", {("out", 1): POT5, ("back", 1): POT3})
    h.rate(tmp_path, "b", {("back", 1): POT3})
    make(tmp_path)
    rec = h.records(tmp_path)["0+100"]
    d = rec["distresses"]["potholes"]
    assert rec["queued"] == ["potholes"] and d["status"] == "queued" and d["degree"] is None
    assert d["passes"]["out"]["status"] == "queued" and d["passes"]["out"]["reasons"] == ["disagreement"]
    assert (d["passes"]["back"]["status"], d["passes"]["back"]["degree"], d["passes"]["back"]["confidence"]) == ("present", 3, "high")
    waiting = rows(tmp_path / "out" / "consensus" / "c1" / "queue.csv")
    assert [(r["section_id"], r["distress"], r["passes"]) for r in waiting] == [("0+100", "potholes", "out")]


def test_one_rating_in_each_drive_is_not_two_ratings_of_the_same_thing(tmp_path):
    """Two runs that each could judge one drive only do not confirm one another."""
    h.survey(tmp_path)
    h.rate(tmp_path, "a", {("back", 1): {"potholes": h.cannot_tell()}})
    h.rate(tmp_path, "b", {("out", 1): {"potholes": h.cannot_tell()}})
    make(tmp_path)
    d = h.records(tmp_path)["0+100"]["distresses"]["potholes"]
    assert all("not_assessable" in p["reasons"] and p["confidence"] is None and p["degree"] is None for p in d["passes"].values())


@pytest.mark.parametrize("case", ["failed_rating", "missing_rating", "thin_section", "off_line"])
def test_what_is_wrong_with_one_drive_does_not_empty_the_other(case, tmp_path):
    h.survey(tmp_path, usable={("back", 1): 4} if case == "thin_section" else None,
             off_line={("back", 1)} if case == "off_line" else set())
    h.rate(tmp_path, "a", {("out", 1): EDGE})
    h.rate(tmp_path, "b", {("out", 1): EDGE}, failed={("back", 1): "max_tokens"} if case == "failed_rating" else None,
           skip={("back", 1)} if case == "missing_rating" else set())
    make(tmp_path)
    rec = h.records(tmp_path)["0+100"]
    assert rec["confidence"] == "queued" and rec["queued"] == h.ASKED
    for d in rec["distresses"].values():
        assert d["passes"]["back"]["status"] == "queued" and d["passes"]["back"]["degree"] is None
    assert rec["distresses"]["edge_break"]["passes"]["out"]["degree"] == 3
    assert {r["passes"] for r in rows(tmp_path / "out" / "consensus" / "c1" / "queue.csv")} == {"back"}


def test_a_drive_that_never_reached_the_section_has_no_value_there(tmp_path):
    h.survey(tmp_path, usable={("back", 1): 0})
    both_runs(tmp_path, {("out", 1): EDGE})
    make(tmp_path)
    d = h.records(tmp_path)["0+100"]["distresses"]["edge_break"]
    assert list(d["passes"]) == ["out"] and d["passes_differ"] is False and d["degree"] == 3


def test_the_files_and_the_summary_carry_both_drives(tmp_path, capsys):
    h.survey(tmp_path)
    both_runs(tmp_path, {("out", 1): EDGE, ("back", 1): POT3})
    make(tmp_path)
    table = rows(tmp_path / "out" / "consensus" / "c1" / "passes.csv")
    assert len(table) == 4 * 2 * len(h.ASKED)
    got = {r["pass_id"]: (r["status"], r["degree"], r["confidence"]) for r in table
           if r["section_id"] == "0+100" and r["distress"] == "edge_break"}
    assert got == {"out": ("present", "3", "high"), "back": ("absent", "0", "high")}
    assert summary(tmp_path)["passes_differ"] == 2
    text = capsys.readouterr().out
    assert "2 judgements" in text and "opposite" in text


# --- a person decides for a drive --------------------------------------------------------------

@pytest.fixture
def doubtful(tmp_path) -> Path:
    """Potholes at 0+100: the runs differ in both drives. Edge break: they differ in the outward drive only."""
    h.survey(tmp_path)
    h.rate(tmp_path, "a", {("out", 1): {**POT5, **EDGE}, ("back", 1): POT5})
    h.rate(tmp_path, "b")
    assert make(tmp_path) == 0
    return tmp_path


def test_a_decision_for_one_drive_leaves_the_other_waiting(doubtful):
    decide(doubtful, "out", status="present", degree=4, affected_length_m=30.0, count=3)
    d = h.records(doubtful)["0+100"]["distresses"]["potholes"]
    assert (d["passes"]["out"]["degree"], d["passes"]["out"]["confidence"]) == (4, "person")
    assert d["passes"]["back"]["status"] == "queued" and d["status"] == "queued"
    decide(doubtful, "back", status="absent")
    d = h.records(doubtful)["0+100"]["distresses"]["potholes"]
    assert (d["status"], d["degree"], d["confidence"], d["decision"]["by"]) == ("present", 4, "person", "A. Engineer")
    assert d["passes"]["back"]["status"] == "absent" and d["passes_differ"] is True
    saved = [json.loads(line) for line in (doubtful / "out" / "consensus" / "c1" / "decisions.jsonl").read_text().splitlines()]
    assert [r["pass_id"] for r in saved] == ["out", "back"]


def test_a_decision_without_a_drive_is_for_those_that_wait_and_never_for_an_agreed_value(doubtful):
    decide(doubtful, status="absent")
    d = h.records(doubtful)["0+100"]["distresses"]["potholes"]
    assert {p: v["confidence"] for p, v in d["passes"].items()} == {"out": "person", "back": "person"}
    decide(doubtful, distress="edge_break", status="present", degree=2, affected_length_m=10.0)
    d = h.records(doubtful)["0+100"]["distresses"]["edge_break"]
    assert (d["passes"]["out"]["degree"], d["passes"]["out"]["confidence"]) == (2, "person")
    assert (d["passes"]["back"]["status"], d["passes"]["back"]["confidence"]) == ("absent", "high")


def test_a_later_decision_counts_whether_or_not_it_names_the_drive(doubtful):
    decide(doubtful, "out", status="absent")
    decide(doubtful, status="not_assessable", reason="shadow")
    d = h.records(doubtful)["0+100"]["distresses"]["potholes"]
    assert d["passes"]["out"]["status"] == "not_assessable" and d["status"] == "not_assessable"
    decide(doubtful, "back", status="present", degree=2, affected_length_m=10.0, count=1)
    d = h.records(doubtful)["0+100"]["distresses"]["potholes"]
    assert (d["status"], d["degree"]) == ("present", 2)              # one drive could be judged; the other says why not
    assert d["passes"]["out"]["reason"] == "shadow"


def test_a_decision_for_no_such_drive_or_for_nothing_that_waits_is_refused(doubtful):
    with pytest.raises(consensus.ConsensusError, match="sideways"):
        decide(doubtful, "sideways", status="absent")
    with pytest.raises(consensus.ConsensusError, match="waits"):
        decide(doubtful, distress="bleeding", status="absent")
    assert not (doubtful / "out" / "consensus" / "c1" / "decisions.jsonl").exists()


def test_the_review_page_asks_for_each_drive_that_waits(doubtful):
    server = review.make_server(load_manifest(doubtful / "survey.yaml"), METHOD, "c1", by="A. Engineer", port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/section/0%2B100"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        text = opener.open(base, timeout=10).read().decode()
        names = set(re.findall(r"""name=['"]([^'"]+)['"]""", text))
        assert {"potholes.status.out", "potholes.status.back", "edge_break.status.out"} <= names
        assert "edge_break.status.back" not in names                 # that drive is settled
        form = {"token": text.split('name="token" value="')[1].split('"')[0], "potholes.status.out": "present",
                "potholes.degree.out": "4", "potholes.affected_length_m.out": "30", "potholes.count.out": "3",
                "potholes.status.back": "absent"}
        assert opener.open(base, urllib.parse.urlencode(form).encode(), timeout=10).status == 200
        d = h.records(doubtful)["0+100"]["distresses"]
        assert (d["potholes"]["passes"]["out"]["degree"], d["potholes"]["passes"]["back"]["status"]) == (4, "absent")
        assert d["edge_break"]["status"] == "queued"
        bad = {**form, "edge_break.degree.out": "2"}                 # a number but no status
        with pytest.raises(urllib.error.HTTPError) as e:
            opener.open(base, urllib.parse.urlencode(bad).encode(), timeout=10)
        assert e.value.code == 400
    finally:
        server.shutdown()
        server.server_close()


# --- the exports -------------------------------------------------------------------------------

def test_the_exports_keep_both_drives(tmp_path):
    h.survey(tmp_path)
    h.rate(tmp_path, "a", {("out", 1): EDGE, ("out", 2): POT5, ("back", 2): POT3})
    h.rate(tmp_path, "b", {("out", 1): EDGE, ("back", 2): POT3})
    make(tmp_path)
    assert cli.main(["export", str(tmp_path / "survey.yaml"), "--name", "c1"]) == 0
    out = tmp_path / "out" / "export" / "c1"
    table = rows(out / "passes.csv")
    assert len(table) == 4 * 2 * len(h.ASKED)
    by = {(r["section_id"], r["pass_id"], r["distress"]): r for r in table}
    edge = by[("0+100", "out", "edge_break")]
    assert (edge["status"], edge["degree"], edge["affected_length_m"], edge["direction"]) == ("present", "3", "60.0", "increasing")
    assert by[("0+100", "back", "edge_break")]["status"] == "absent"
    # The section waits because of one drive; what the other drive settled is still in this file.
    assert (by[("0+200", "out", "potholes")]["status"], by[("0+200", "out", "potholes")]["degree"]) == ("queued", "")
    assert by[("0+200", "back", "potholes")]["degree"] == "3"
    assert edge["models"] and edge["prompt_versions"] and edge["method_version"] and len(edge["image_list_sha256"]) == 64
    assert "passes.csv" in json.loads((out / "export.json").read_text())["files"]
    sections = {r["section_id"]: r for r in rows(out / "sections.csv")}
    assert sections["0+100"]["edge_break_from_pass"] == "out" and sections["0+200"]["potholes_from_pass"] == ""
    text = (out / "report.html").read_text(encoding="utf-8")
    assert "back: not found" in text and "worse of the drives" in text
