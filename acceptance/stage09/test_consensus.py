"""Stage 9: several ratings of a section become one record, and the doubtful ones go to a person.

Agreement is not accuracy. These tests fix how ratings are combined, what is withheld, and that a
person's decision is kept apart from what the models said. No test calls the API.
"""

from __future__ import annotations

import csv
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from condition import cli, consensus, rating, review
from condition.manifest import load_manifest

from acceptance.stage09 import helpers as h

METHOD = h.METHOD
RULES = consensus.load_rules()
WHEN = datetime(2026, 12, 20, 9, 30, tzinfo=timezone.utc)


def vote(status: str = "absent", degree: int = 0, extent: int | None = None, run: str = "a", pass_id: str = "out",
         model: str = "m1", affected: float = 0.0, assessed: float = 100.0, count: int | None = None) -> dict:
    """One rating of one distress, as ``combine`` takes it."""
    if status == "not_assessable":
        return {"run_id": run, "pass_id": pass_id, "model": model, "status": status, "degree": None, "extent": None,
                "affected_length_m": None, "assessed_length_m": assessed, "count": None, "at_m": [], "reason": "wet road"}
    return {"run_id": run, "pass_id": pass_id, "model": model, "status": status, "degree": degree, "extent": extent,
            "affected_length_m": affected, "assessed_length_m": assessed, "count": count,
            "at_m": [5.0] if status == "present" else [], "reason": None}


def seen(degree: int, extent: int, **more) -> dict:
    """A rating that found the distress, with a length in the middle of its extent band."""
    return vote("present", degree, extent, affected={1: 2.0, 2: 8.0, 3: 20.0, 4: 40.0, 5: 80.0}[extent], **more)


def make(root: Path, runs: str = "a,b", name: str = "c1") -> int:
    return cli.main(["consensus", str(root / "survey.yaml"), "--runs", runs, "--name", name])


def summary(root: Path, name: str = "c1") -> dict:
    return json.loads((root / "out" / "consensus" / name / "summary.json").read_text())


# --- the rules ---------------------------------------------------------------------------------

CASES = [
    # name, ratings, status, degree, extent, confidence, reasons
    ("all absent", [vote(), vote(run="b")], "absent", 0, None, "high", []),
    ("same degree and extent", [seen(3, 2), seen(3, 2, run="b")], "present", 3, 2, "high", []),
    ("one degree apart takes the worse", [seen(2, 3), seen(3, 3, run="b")], "present", 3, 3, "medium", []),
    ("one extent apart takes the wider", [seen(3, 3), seen(3, 4, run="b")], "present", 3, 4, "medium", []),
    ("absent against slight is one step", [vote(), seen(1, 4, run="b")], "present", 1, 4, "medium", []),
    ("absent against degree 2 is two steps", [vote(), seen(2, 1, run="b")], "queued", None, None, None, ["disagreement"]),
    ("two degrees apart", [seen(2, 2), seen(4, 2, run="b")], "queued", None, None, None, ["disagreement"]),
    ("two extents apart", [seen(3, 1), seen(3, 3, run="b")], "queued", None, None, None, ["disagreement"]),
    ("spread is over all ratings, not neighbours", [seen(2, 2), seen(3, 2, run="b"), seen(4, 2, run="c")],
     "queued", None, None, None, ["disagreement"]),
    ("one could not tell", [vote(), vote(), vote("not_assessable", run="b")], "queued", None, None, None, ["not_assessable"]),
    ("none could tell", [vote("not_assessable"), vote("not_assessable", run="b")], "queued", None, None, None,
     ["not_assessable", "too_few_ratings"]),
    ("one rating alone", [seen(3, 2)], "queued", None, None, None, ["too_few_ratings"]),
    ("no rating", [], "queued", None, None, None, ["too_few_ratings"]),
]


@pytest.mark.parametrize("ratings,status,degree,extent,confidence,reasons", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_each_rule_gives_its_value_confidence_and_queue_status(ratings, status, degree, extent, confidence, reasons):
    got = consensus.combine(RULES, ratings)
    assert (got["status"], got["degree"], got["extent"], got["confidence"]) == (status, degree, extent, confidence)
    assert sorted(got["reasons"]) == sorted(reasons)
    assert got["ratings"] == ratings                       # what each rater said stays in the record
    if status == "queued":
        assert got["affected_length_m"] is None and got["count"] is None and got["assessed_length_m"] is None
        assert got["taken_from"] is None


def test_the_value_is_one_whole_rating_and_says_which():
    """Degree, length and count come from the same rating. A mixture would be a rating nobody gave."""
    mild = seen(2, 4, run="a", count=9)
    worse = seen(3, 3, run="b", pass_id="back", count=2)
    got = consensus.combine(RULES, [mild, worse])
    assert got["taken_from"] == {"run_id": "b", "pass_id": "back"}
    assert (got["degree"], got["extent"], got["affected_length_m"], got["count"]) == (3, 3, 20.0, 2)
    assert consensus.combine(RULES, [worse, mild])["taken_from"] == got["taken_from"]     # order does not matter


def test_the_record_says_what_the_ratings_differ_by():
    """Two passes see opposite lanes, so a difference between passes is not the same as a rater not repeating."""
    def differs(*ratings):
        return sorted(consensus.combine(RULES, list(ratings))["differs_by"])
    assert differs(vote(), vote(run="b")) == []
    assert differs(vote(), seen(3, 2, run="b")) == ["run"]
    assert differs(vote(), seen(3, 2, run="b", model="m2")) == ["model"]
    assert differs(vote(), seen(3, 2, pass_id="back")) == ["pass"]
    assert differs(vote(), seen(3, 2, pass_id="back"), vote(run="b"), vote(run="b", pass_id="back")) == ["pass", "run"]


def test_a_rules_file_that_forgets_or_repeats_a_reason_is_refused(tmp_path):
    data = yaml.safe_load(consensus.DEFAULT_RULES.read_text())
    for change, word in (
            (lambda d: d["reasons"]["withhold_section"].remove("thin_section"), "thin_section"),
            (lambda d: d["reasons"]["note"].append("disagreement"), "disagreement"),
            (lambda d: d["reasons"]["note"].append("full_moon"), "full_moon"),
            (lambda d: d.pop("min_ratings"), "min_ratings")):
        broken = json.loads(json.dumps(data))
        change(broken)
        path = tmp_path / "rules.yaml"
        path.write_text(yaml.safe_dump(broken))
        with pytest.raises(consensus.ConsensusError, match=word):
            consensus.load_rules(path)


@pytest.mark.parametrize("reason", ["disagreement", "too_few_ratings"])
def test_a_disagreement_or_a_single_rating_cannot_be_waved_through(reason, tmp_path):
    data = yaml.safe_load(consensus.DEFAULT_RULES.read_text())
    data["reasons"]["withhold_distress"].remove(reason)
    data["reasons"]["note"].append(reason)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(consensus.ConsensusError, match=reason):
        consensus.load_rules(path)


def test_the_rules_file_decides_what_not_assessable_does(tmp_path):
    data = yaml.safe_load(consensus.DEFAULT_RULES.read_text())
    data["reasons"]["withhold_distress"].remove("not_assessable")
    data["reasons"]["note"].append("not_assessable")
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data))
    rules = consensus.load_rules(path)
    noted = consensus.combine(rules, [vote(), vote(run="b"), vote("not_assessable", run="c")])
    assert (noted["status"], noted["confidence"], noted["reasons"]) == ("absent", "high", ["not_assessable"])
    assert consensus.combine(rules, [vote(), vote("not_assessable", run="b")])["status"] == "queued"   # one is left


# --- from rating files to a consensus ----------------------------------------------------------

def test_the_command_writes_records_queue_and_summary(tmp_path, capsys):
    h.survey(tmp_path)
    pot = {"potholes": h.present(3, 2, count=2)}
    h.rate(tmp_path, "a", {("out", 1): pot, ("back", 1): pot, ("out", 2): pot, ("back", 2): pot})
    h.rate(tmp_path, "b", {("out", 1): pot, ("back", 1): pot})
    assert make(tmp_path) == 0
    recs = h.records(tmp_path)
    assert list(recs) == ["0+000", "0+100", "0+200", "0+300"]
    good = recs["0+100"]
    assert good["confidence"] == "high" and good["queued"] == [] and list(good["distresses"]) == h.ASKED
    assert (good["distresses"]["potholes"]["degree"], good["distresses"]["potholes"]["count"]) == (3, 2)
    assert (good["start_m"], good["end_m"], good["length_m"]) == (100.0, 200.0, 100.0)
    bad = recs["0+200"]
    assert bad["confidence"] == "queued" and bad["queued"] == ["potholes"]
    assert bad["distresses"]["edge_break"]["status"] == "absent"            # one doubt does not withhold the rest
    out = tmp_path / "out" / "consensus" / "c1"
    with open(out / "consensus.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4 * len(h.ASKED)
    row = next(r for r in rows if r["section_id"] == "0+200" and r["distress"] == "potholes")
    assert (row["status"], row["degree"], row["confidence"], row["reasons"]) == ("queued", "", "", "disagreement")
    with open(out / "queue.csv", newline="") as f:
        assert [(r["section_id"], r["distress"], r["reasons"]) for r in csv.DictReader(f)] == [("0+200", "potholes", "disagreement")]
    s = summary(tmp_path)
    assert s["sections"] == {"on_road": 4, "rated": 4, "not_rated": 0, "high": 3, "medium": 0, "person": 0, "queued": 1}
    assert s["queue_length"] == 1
    # Nearly every judgement is "absent", so agreement on what was found is counted apart.
    assert s["found"] == {"judgements": 2, "high": 1, "medium": 0, "person": 0, "queued": 1}
    text = capsys.readouterr().out
    assert "75%" in text and "queue" in text.lower() and "not show that any rating is right" in text


def test_every_record_carries_where_it_came_from(tmp_path):
    h.survey(tmp_path)
    h.rate(tmp_path, "a")
    h.rate(tmp_path, "b", model="claude-fable-5-2")
    make(tmp_path)
    rec = h.records(tmp_path)["0+000"]
    assert [(r["run_id"], r["model"], r["prompt_version"]) for r in rec["runs"]] == [
        ("a", "claude-opus-5-5", "section_v2"), ("b", "claude-fable-5-2", "section_v2")]
    assert (rec["method_version"], rec["method_sha256"]) == (METHOD.version, METHOD.sha256)
    assert (rec["rules_version"], rec["rules_sha256"]) == (RULES.version, RULES.sha256)
    assert len(rec["image_sha256"]) == 20 and all(len(x) == 64 for x in rec["image_sha256"])


def test_a_failed_rating_withholds_the_section_and_the_other_rating_does_not_stand_in(tmp_path):
    h.survey(tmp_path)
    pot = {"potholes": h.present(4, 3, count=3)}
    h.rate(tmp_path, "a", {("out", 1): pot, ("back", 1): pot})
    h.rate(tmp_path, "b", {("out", 1): pot}, failed={("back", 1): "max_tokens"})
    make(tmp_path)
    rec = h.records(tmp_path)["0+100"]
    assert rec["confidence"] == "queued" and rec["queued"] == h.ASKED
    assert rec["section_reasons"] == [{"reason": "failed_rating", "run_id": "b", "pass_id": "back", "detail": "max_tokens"}]
    assert all(d["status"] == "queued" and d["degree"] is None for d in rec["distresses"].values())
    assert h.records(tmp_path)["0+000"]["confidence"] == "high"


@pytest.mark.parametrize("case", ["missing_rating", "thin_section", "off_line"])
def test_what_makes_a_whole_section_wait(case, tmp_path):
    h.survey(tmp_path, usable={("back", 2): 4} if case == "thin_section" else None,
             off_line={("back", 2)} if case == "off_line" else set())
    h.rate(tmp_path, "a")
    h.rate(tmp_path, "b", skip={("back", 2)} if case == "missing_rating" else set())
    make(tmp_path)
    recs = h.records(tmp_path)
    assert {r["reason"] for r in recs["0+200"]["section_reasons"]} == {case}
    assert recs["0+200"]["confidence"] == "queued" and recs["0+200"]["queued"] == h.ASKED
    assert recs["0+100"]["confidence"] == "high"


def test_a_pass_that_never_reached_a_section_is_noted_and_does_not_hold_it_up(tmp_path):
    """The real outbound track starts 6 km along the road. Two runs of the other pass still count."""
    h.survey(tmp_path, usable={("back", 0): 0})
    h.rate(tmp_path, "a")
    h.rate(tmp_path, "b")
    make(tmp_path)
    rec = h.records(tmp_path)["0+000"]
    assert rec["section_reasons"] == [{"reason": "pass_not_covered", "run_id": None, "pass_id": "back", "detail": "no_gps:10"}]
    assert rec["confidence"] == "high" and rec["queued"] == []


def test_sections_nobody_rated_are_counted_not_dropped(tmp_path):
    h.survey(tmp_path, sections=5)
    h.rate(tmp_path, "a", sections=[0, 1])
    h.rate(tmp_path, "b", sections=[1, 2])
    make(tmp_path)
    s = summary(tmp_path)
    assert (s["sections"]["on_road"], s["sections"]["rated"], s["sections"]["not_rated"]) == (5, 3, 2)
    assert s["not_rated"] == ["0+300", "0+400"]
    recs = h.records(tmp_path)
    assert recs["0+100"]["confidence"] == "high" and recs["0+000"]["confidence"] == "queued"      # b never rated it


def test_a_short_last_section_does_not_speak_for_road_that_is_not_there(tmp_path):
    h.survey(tmp_path, sections=2, last_length_m=38.0)
    crack = {"crocodile_cracks": h.present(3, 10)}
    for run in ("a", "b"):
        h.rate(tmp_path, run, {("out", 1): crack, ("back", 1): crack})
    make(tmp_path)
    rec = h.records(tmp_path)["0+100"]
    assert rec["length_m"] == 38.0
    got = rec["distresses"]["crocodile_cracks"]
    assert got["assessed_length_m"] == 38.0 and got["affected_length_m"] == 38.0 and got["extent"] == 5


# --- refusals ----------------------------------------------------------------------------------

def test_what_cannot_be_combined_is_refused(tmp_path, capsys):
    h.survey(tmp_path)
    h.rate(tmp_path, "a")
    ratings_b = h.rate(tmp_path, "b")
    good = ratings_b.read_text()

    assert make(tmp_path, runs="a") == 1 and "two" in capsys.readouterr().err         # nothing to compare
    assert make(tmp_path, runs="a,a") == 1 and "twice" in capsys.readouterr().err
    assert make(tmp_path, runs="a,nope") == 1 and "nope" in capsys.readouterr().err
    assert make(tmp_path, name="../x") == 1 and "name" in capsys.readouterr().err

    ratings_b.unlink()
    assert make(tmp_path) == 1 and "not been collected" in capsys.readouterr().err

    other_method = [json.loads(line) for line in good.splitlines()]
    for r in other_method:
        r["method_sha256"] = "0" * 64
    ratings_b.write_text("".join(json.dumps(r) + "\n" for r in other_method))
    assert make(tmp_path) == 1 and "method" in capsys.readouterr().err

    other_pictures = [json.loads(line) for line in good.splitlines()]
    other_pictures[0]["image_sha256"][0] = "0" * 64
    ratings_b.write_text("".join(json.dumps(r) + "\n" for r in other_pictures))
    assert make(tmp_path) == 1 and "frames" in capsys.readouterr().err                # not ratings of the same road
    assert not (tmp_path / "out" / "consensus").exists()

    ratings_b.write_text(good)
    for name in ("section_frames.csv", "pass_agreement.csv", "sections.geojson", "frames.csv"):
        path = tmp_path / "out" / name
        kept = path.read_bytes()
        path.unlink()
        assert make(tmp_path) == 1 and name in capsys.readouterr().err
        path.write_bytes(kept)
    assert make(tmp_path) == 0


def test_a_name_belongs_to_its_runs(tmp_path, capsys):
    h.survey(tmp_path)
    for run in ("a", "b", "c"):
        h.rate(tmp_path, run)
    assert make(tmp_path) == 0
    before = h.tree_hash(tmp_path / "out" / "consensus")
    assert make(tmp_path) == 0 and h.tree_hash(tmp_path / "out" / "consensus") == before        # same in, same out
    assert make(tmp_path, runs="a,c") == 1 and "another name" in capsys.readouterr().err
    assert h.tree_hash(tmp_path / "out" / "consensus") == before


# --- a person decides --------------------------------------------------------------------------

@pytest.fixture
def doubtful(tmp_path) -> Path:
    """Section 0+200 has potholes in run a only, and run b could not judge bleeding there."""
    h.survey(tmp_path)
    pot = {"potholes": h.present(3, 2, count=2)}
    h.rate(tmp_path, "a", {("out", 2): pot, ("back", 2): pot}, comment="<b>two</b> potholes")
    h.rate(tmp_path, "b", {("out", 2): {"bleeding": h.cannot_tell("sun <glare>")}})
    assert make(tmp_path) == 0
    return tmp_path


def decide(root: Path, distress: str = "potholes", section: str = "0+200", by: str = "A. Engineer", **decision):
    m = load_manifest(root / "survey.yaml")
    return consensus.record_decision(m.out_dir, METHOD, "c1", section, distress, decision, by=by, now=WHEN)


def test_a_decision_changes_the_record_and_leaves_the_ratings_alone(doubtful):
    ratings_before = h.tree_hash(doubtful / "out" / "ratings")
    decide(doubtful, status="present", degree=4, affected_length_m=30.0, count=3, note="deep one near the culvert")
    rec = h.records(doubtful)["0+200"]
    got = rec["distresses"]["potholes"]
    assert (got["status"], got["degree"], got["extent"], got["affected_length_m"], got["count"]) == ("present", 4, 4, 30.0, 3)
    assert got["confidence"] == "person" and got["taken_from"] is None
    assert got["decision"] == {"by": "A. Engineer", "time_utc": "2026-12-20T09:30:00+00:00", "note": "deep one near the culvert"}
    assert got["reasons"] == ["disagreement"] and len(got["ratings"]) == 4         # why it was asked, and what was said
    assert rec["queued"] == ["bleeding"] and rec["confidence"] == "queued"
    decide(doubtful, "bleeding", status="absent")
    assert h.records(doubtful)["0+200"]["confidence"] == "person"
    s = summary(doubtful)
    assert s["queue_length"] == 0 and s["sections"]["person"] == 1 and s["sections"]["queued"] == 0
    assert h.tree_hash(doubtful / "out" / "ratings") == ratings_before


def test_decisions_are_an_attributed_file_that_only_grows(doubtful):
    decide(doubtful, status="absent")
    path = doubtful / "out" / "consensus" / "c1" / "decisions.jsonl"
    first = path.read_text()
    decide(doubtful, by="B. Checker", status="not_assessable", reason="shadow")
    assert path.read_text().startswith(first)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(r["by"], r["section_id"], r["distress"], r["status"]) for r in rows] == [
        ("A. Engineer", "0+200", "potholes", "absent"), ("B. Checker", "0+200", "potholes", "not_assessable")]
    # Seen beside the model's answers, so never usable as an independent check of the model.
    assert all(r["saw_model_output"] is True and r["time_utc"] for r in rows)
    got = h.records(doubtful)["0+200"]["distresses"]["potholes"]
    assert (got["status"], got["reason"], got["confidence"]) == ("not_assessable", "shadow", "person")   # the latest counts
    before = h.tree_hash(doubtful / "out" / "consensus")
    assert make(doubtful) == 0 and h.tree_hash(doubtful / "out" / "consensus") == before    # a rebuild keeps them


def test_a_decision_that_does_not_hold_together_is_refused(doubtful):
    path = doubtful / "out" / "consensus" / "c1" / "decisions.jsonl"
    good = {"status": "present", "degree": 3, "affected_length_m": 20.0, "count": 1}
    for change, word in (({"degree": 6}, "degree"), ({"degree": None}, "degree"), ({"affected_length_m": None}, "length"),
                         ({"affected_length_m": 0}, "length"), ({"affected_length_m": 101.0}, "length"),
                         ({"affected_length_m": float("nan")}, "length"), ({"count": None}, "count"), ({"count": 0}, "count"),
                         ({"status": "maybe"}, "status"), ({"status": "absent"}, "absent"), ({"by": "  "}, "name"),
                         ({"section": "9+900"}, "9\\+900"), ({"distress": "rutting"}, "rutting")):
        with pytest.raises(consensus.ConsensusError, match=word):
            decide(doubtful, **{**good, **change})
    with pytest.raises(consensus.ConsensusError, match="reason"):
        decide(doubtful, status="not_assessable")
    with pytest.raises(consensus.ConsensusError, match="count"):
        decide(doubtful, "edge_break", **good)                     # no count is asked for edge break
    assert not path.exists()


def test_when_every_rating_failed_a_person_must_say_how_much_road_they_judged(tmp_path):
    h.survey(tmp_path, sections=2)
    both = {("out", 1): "refusal", ("back", 1): "refusal"}
    for run in ("a", "b"):
        h.rate(tmp_path, run, failed=both)
    make(tmp_path)
    with pytest.raises(consensus.ConsensusError, match="assessed_length_m"):
        decide(tmp_path, section="0+100", status="absent")
    decide(tmp_path, section="0+100", status="absent", assessed_length_m=80.0)
    assert h.records(tmp_path)["0+100"]["distresses"]["potholes"]["assessed_length_m"] == 80.0


# --- the review page ---------------------------------------------------------------------------

@pytest.fixture
def page(doubtful):
    """The review server on a free port, and a function to ask it for a page."""
    m = load_manifest(doubtful / "survey.yaml")
    server = review.make_server(m, METHOD, "c1", by="A. Engineer", port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def ask(path: str, data: dict | None = None, headers: dict | None = None) -> tuple[int, bytes]:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        request = urllib.request.Request(base + path, data=body, headers=headers or {})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
    ask.root, ask.server = doubtful, server
    yield ask
    server.shutdown()
    server.server_close()


def token(html: str) -> str:
    return html.split('name="token" value="')[1].split('"')[0]


def test_the_page_shows_the_queue_the_frames_and_what_each_rating_said(page):
    status, body = page("/")
    index = body.decode()
    assert status == 200 and "0+200" in index and "/section/0%2B200" in index and "/section/0%2B100" not in index
    assert "Test &lt;road&gt;" in index
    status, body = page("/section/0%2B200")
    text = body.decode()
    assert status == 200
    for expected in ("Potholes", "disagreement", "claude-opus-5-5", "&lt;b&gt;two&lt;/b&gt; potholes", "sun &lt;glare&gt;",
                     "215", "A. Engineer"):
        assert expected in text, expected
    assert "<b>two</b>" not in text and "<glare>" not in text
    assert "checked" not in text and "selected" not in text       # nothing is filled in for the person
    assert text.count("<img") == 20
    src = text.split('<img', 1)[1].split('src="')[1].split('"')[0]
    status, picture = page(src)
    native = {p.read_bytes() for p in (page.root / "out" / "frames").rglob("*.jpg")}
    assert status == 200 and picture in native                    # the file itself, not a reduced copy


def test_a_decision_made_on_the_page_reaches_the_record(page):
    before = h.tree_hash(page.root / "out" / "ratings")
    text = page("/section/0%2B200")[1].decode()
    form = {"token": token(text), "potholes.status": "present", "potholes.degree": "3", "potholes.affected_length_m": "20",
            "potholes.count": "2", "potholes.note": "seen on both passes"}
    status, body = page("/section/0%2B200", form)
    assert status == 200
    rec = h.records(page.root)["0+200"]
    assert rec["distresses"]["potholes"]["confidence"] == "person" and rec["distresses"]["potholes"]["decision"]["by"] == "A. Engineer"
    assert rec["queued"] == ["bleeding"]                          # what was left blank still waits
    assert h.tree_hash(page.root / "out" / "ratings") == before


def test_a_form_with_one_bad_entry_saves_nothing_and_says_why(page):
    text = page("/section/0%2B200")[1].decode()
    form = {"token": token(text), "bleeding.status": "absent", "potholes.status": "present", "potholes.degree": "3",
            "potholes.affected_length_m": "lots", "potholes.count": "2"}
    status, body = page("/section/0%2B200", form)
    assert status == 400 and b"length" in body
    assert not (page.root / "out" / "consensus" / "c1" / "decisions.jsonl").exists()


def test_the_page_answers_only_its_own_forms_and_only_its_own_files(page):
    form = {"potholes.status": "absent"}
    assert page.server.server_address[0] == "127.0.0.1"
    assert page("/section/0%2B200", form)[0] == 403
    assert page("/section/0%2B200", {**form, "token": "guess"})[0] == 403
    good = {**form, "token": token(page("/section/0%2B200")[1].decode())}
    assert page("/section/0%2B200", good, {"Host": "evil.example"})[0] == 403       # a site that resolves to this machine
    assert page("/", headers={"Host": "evil.example"})[0] == 403
    for path in ("/section/9%2B900", "/file/survey.yaml", "/file/..%2Fsurvey.yaml", "/file/ratings/a/run.json", "/nothing"):
        assert page(path)[0] == 404, path
    assert not (page.root / "out" / "consensus" / "c1" / "decisions.jsonl").exists()


def test_the_review_command_needs_a_name_for_the_person(doubtful, capsys):
    with pytest.raises(SystemExit):
        cli.main(["review", str(doubtful / "survey.yaml"), "--name", "c1"])
    assert "--by" in capsys.readouterr().err
    assert cli.main(["review", str(doubtful / "survey.yaml"), "--name", "nope", "--by", "A. Engineer"]) == 1
    assert "nope" in capsys.readouterr().err


# --- the recorded pilot ------------------------------------------------------------------------

@pytest.mark.skipif(not os.environ.get("TARA_RATED_SURVEY"),
                    reason="TARA_RATED_SURVEY (a survey.yaml with collected rating runs) is not set")
def test_real_ratings_print_their_confidence_and_queue(tmp_path, capsys):
    """On the recorded pilot answers: the shares at each confidence level and the queue length."""
    manifest = Path(os.environ["TARA_RATED_SURVEY"])
    m = load_manifest(manifest)
    runs = sorted(p.parent.name for p in (m.out_dir / "ratings").glob("*/ratings.jsonl")
                  if any(json.loads(line)["status"] == "rated" for line in p.read_text().splitlines()))
    before = h.tree_hash(m.out_dir / "ratings")
    done = consensus.build(m, METHOD, RULES, runs, "acceptance-check", out_dir=tmp_path)
    with capsys.disabled():
        print("\n" + consensus.describe(done))
    s = done["sections"]
    assert s["rated"] > 0 and s["high"] + s["medium"] + s["queued"] + s["person"] == s["rated"]
    assert s["rated"] + s["not_rated"] == s["on_road"]
    assert h.tree_hash(m.out_dir / "ratings") == before
    recs = [json.loads(line) for line in (tmp_path / "consensus.jsonl").read_text().splitlines()]
    for rec in recs:
        for did, d in rec["distresses"].items():
            assert (d["status"] == "queued") == (did in rec["queued"])
            if d["status"] == "present":
                assert d["extent"] == rating.extent_code(METHOD, 100 * d["affected_length_m"] / d["assessed_length_m"])
