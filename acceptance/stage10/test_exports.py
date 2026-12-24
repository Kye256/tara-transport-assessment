"""Stage 10: the condition dataset in the forms its users need.

Quantities are carried, never codes averaged; what is not known is said, in every file; and nothing a
dashcam cannot measure is written as if it had been. No test uses the network or calls the API.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import socket
from pathlib import Path

import pytest

from condition import appraisal, cli, consensus, export, hdm4, rating, segments
from condition.manifest import load_manifest
from config import parameters as P
from engine.cba import run_cba

from acceptance.stage09 import helpers as h

METHOD = h.METHOD
SECTIONS = 13          # the last is 40 m long
ROAD_M = 1240.0


def both(index: int, answers: dict) -> dict:
    """The same answers from both passes of a section."""
    return {("out", index): answers, ("back", index): answers}


@pytest.fixture(scope="module")
def road(tmp_path_factory) -> Path:
    """A 1,240 m road: 11 sections agreed, one waiting (0+700), one nobody rated (0+900)."""
    root = tmp_path_factory.mktemp("road")
    manifest = h.survey(root, sections=SECTIONS, last_length_m=40.0)
    answers = {**both(1, {"potholes": h.present(5, 1, count=1)}),
               **both(2, {"potholes": h.present(2, 6, count=8), "crocodile_cracks": h.present(3, 4)}),
               **both(3, {"potholes": h.present(2, 4, count=3)}),
               **both(6, {"edge_break": h.present(1, 2)}),
               **both(12, {"crocodile_cracks": h.present(4, 10)})}
    rated = [s for s in range(SECTIONS) if s != 9]
    h.rate(root, "a", {**answers, **both(7, {"patching": h.present(4, 5, count=2), "bleeding": h.present(1, 1)})}, sections=rated)
    h.rate(root, "b", {**answers, **both(7, {"bleeding": h.present(1, 1)})}, model="claude-fable-5-2", sections=rated)
    assert cli.main(["consensus", str(manifest), "--runs", "a,b", "--name", "c1"]) == 0
    assert cli.main(["export", str(manifest), "--name", "c1", "--segments", "200,500,1000"]) == 0
    return root


def folder(root: Path) -> Path:
    return root / "out" / "export" / "c1"


def read(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def table(root: Path) -> list[dict]:
    m = load_manifest(root / "survey.yaml")
    return segments.section_table(m, METHOD, "c1")


def number(text: str) -> float:
    return float(text) if text != "" else 0.0


# --- the 100 m table ---------------------------------------------------------------------------

def test_every_section_of_the_road_is_in_the_table_and_says_what_it_is(road):
    rows = read(folder(road) / "sections.csv")
    assert [r["section_id"] for r in rows] == [h.sid(i) for i in range(SECTIONS)]
    assert {r["section_id"]: r["state"] for r in rows if r["state"] != "rated"} == {"0+700": "queued", "0+900": "not_rated"}
    by = {r["section_id"]: r for r in rows}
    assert (by["0+200"]["potholes_degree"], by["0+200"]["potholes_affected_m"], by["0+200"]["potholes_count"]) == ("2", "60.0", "8")
    assert by["0+200"]["potholes_confidence"] == "high" and by["0+200"]["surface_type"] == "paved_asphalt"
    # A waiting value is empty, not zero; what is agreed in the same section is still there.
    assert (by["0+700"]["patching_status"], by["0+700"]["patching_degree"], by["0+700"]["patching_affected_m"]) == ("queued", "", "")
    assert by["0+700"]["bleeding_status"] == "present" and by["0+700"]["waiting"] == "patching"
    assert by["0+900"]["potholes_status"] == "not_rated" and by["0+900"]["potholes_degree"] == ""
    assert all(r["rutting_status"] == "not_surveyed" for r in rows)
    assert float(by["1+200"]["length_m"]) == 40.0 and float(by["1+200"]["crocodile_cracks_affected_m"]) == 40.0


def test_the_map_file_holds_the_same_rows(road):
    gj = json.loads((folder(road) / "sections.geojson").read_text())
    rows = read(folder(road) / "sections.csv")
    assert len(gj["features"]) == SECTIONS
    for feature, row in zip(gj["features"], rows):
        assert feature["geometry"]["type"] == "LineString"
        props = feature["properties"]
        assert {k: "" if v is None else str(v) for k, v in props.items()} == row
    assert gj["features"][9]["properties"]["potholes_degree"] is None           # unknown is null, not 0


# --- segments ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["200m", "500m", "1000m", "homogeneous"])
def test_quantities_are_conserved(road, name):
    """What the 100 m sections hold is what the segments hold: nothing lost, doubled or averaged."""
    sections, longer = read(folder(road) / "sections.csv"), read(folder(road) / f"segments_{name}.csv")
    for did in h.ASKED:
        mine = [r for r in longer if r["distress"] == did]
        for long_key, short_key in (("affected_length_m", "affected_m"), ("assessed_length_m", "assessed_m"), ("count", "count")):
            assert math.isclose(sum(number(r[long_key]) for r in mine),
                                sum(number(r[f"{did}_{short_key}"]) for r in sections), abs_tol=1e-6), (did, long_key)
        assert math.isclose(sum(float(r["length_m"]) for r in mine), ROAD_M)
        for r in mine:            # every metre is accounted for: judged, waiting, not assessable or not rated
            parts = [r["judged_m"], r["queued_m"], r["not_assessable_m"], r["not_rated_m"]]
            assert math.isclose(sum(map(float, parts)), float(r["length_m"]))
    ids = [s for r in longer if r["distress"] == "potholes" for s in r["section_ids"].split(";")]
    assert ids == [h.sid(i) for i in range(SECTIONS)]


def test_extent_is_worked_out_again_and_the_worst_100_m_is_named(road):
    r = next(r for r in read(folder(road) / "segments_500m.csv") if r["distress"] == "potholes" and r["start_m"] == "0.0")
    # 10 + 60 + 40 m affected in 500 m is 22 %, extent 3; the greatest length is at degree 2; the worst is the lone degree 5.
    assert (r["affected_length_m"], r["extent"], r["degree"], r["max_degree"], r["count"]) == ("110.0", "3", "2", "5", "12")
    assert r["worst_section_id"] == "0+100" and float(r["count_per_km"]) == pytest.approx(24.0)
    assert int(r["extent"]) == rating.extent_code(METHOD, 22.0)


def test_a_segment_says_how_much_of_it_is_not_known(road):
    rows = read(folder(road) / "segments_500m.csv")
    r = next(r for r in rows if r["distress"] == "patching" and r["start_m"] == "500.0")
    assert (r["status"], float(r["judged_m"]), float(r["queued_m"]), float(r["not_rated_m"])) == ("absent", 300.0, 100.0, 100.0)
    short = segments.merge(METHOD, [t for t in table(road) if t["section_id"] in ("0+700", "0+900")])
    assert short["distresses"]["patching"]["status"] == "queued"               # nothing known: never "absent"
    assert short["distresses"]["patching"]["degree"] is None and short["distresses"]["patching"]["extent"] is None
    lone = segments.merge(METHOD, [t for t in table(road) if t["section_id"] == "0+900"])
    assert {d["status"] for d in lone["distresses"].values()} == {"not_rated"}
    assert lone["vci"]["value"] is None


def test_confidence_travels_with_the_length_it_speaks_for(tmp_path):
    manifest = h.survey(tmp_path, sections=3)
    h.rate(tmp_path, "a", both(1, {"potholes": h.present(2, 2, count=1)}))
    h.rate(tmp_path, "b", both(1, {"potholes": h.present(3, 2, count=1)}))
    cli.main(["consensus", str(manifest), "--runs", "a,b", "--name", "c1"])
    d = segments.merge(METHOD, table(tmp_path))["distresses"]["potholes"]
    assert d["confidence_lengths_m"] == {"high": 200.0, "medium": 100.0, "person": 0.0}


def test_the_index_of_a_segment_stays_partial(road):
    for r in read(folder(road) / "segments_1000m.csv"):
        assert r["vci_label"] == rating.PARTIAL_LABEL and "vci_category" not in r


@pytest.mark.parametrize("length", ["150", "50", "0", "-100", "abc"])
def test_a_segment_length_that_would_cut_a_section_is_refused(road, length, capsys):
    assert cli.main(["export", str(road / "survey.yaml"), "--name", "c1", "--segments", length]) == 1
    assert "segment" in capsys.readouterr().err


def row(index: int, degree: int | None = 0, state: str = "rated") -> dict:
    """A section row with one distress, enough to split a road by."""
    status = {"rated": "present" if degree else "absent", "queued": "queued", "not_rated": "not_rated"}[state]
    return {"section_id": h.sid(index), "start_m": index * 100.0, "end_m": index * 100.0 + 100, "length_m": 100.0, "state": state,
            "distresses": {"potholes": {"status": status, "degree": degree if state == "rated" else None}}}


def split(*rows: dict, min_length_m: float = 200.0) -> list[list[str]]:
    return [[r["section_id"] for r in group] for group in segments.homogeneous(list(rows), min_length_m)]


def test_the_rule_that_forms_homogeneous_sections():
    s = [h.sid(i) for i in range(8)]
    # Breaks where the worst degree changes class: none, slight (1, 2), warning (3), severe (4, 5).
    assert split(*(row(i, d) for i, d in enumerate([0, 0, 1, 2, 3, 3, 4, 5]))) == [s[0:2], s[2:4], s[4:6], s[6:8]]
    # A run shorter than the minimum joins the neighbour nearest in class; the worse on a tie.
    assert split(*(row(i, d) for i, d in enumerate([0, 0, 5, 3, 3]))) == [s[0:2], s[2:5]]
    assert split(*(row(i, d) for i, d in enumerate([0, 0, 2, 3, 3]))) == [s[0:2], s[2:5]]
    assert split(*(row(i, d) for i, d in enumerate([0, 0, 5, 0, 0]))) == [s[0:5]]
    # Road that waits or was not rated is never joined to road that was, however short.
    assert split(row(0), row(1), row(2, state="queued"), row(3), row(4, state="not_rated"), row(5), row(6)) == [
        s[0:2], s[2:3], s[3:4], s[4:5], s[5:7]]
    assert split(*(row(i, d) for i, d in enumerate([0, 3, 0])), min_length_m=100.0) == [s[0:1], s[1:2], s[2:3]]


# --- HDM-4 -------------------------------------------------------------------------------------

def test_the_hdm4_file_has_the_agreed_fields_and_says_why_the_rest_are_empty(road):
    rows, fields = read(folder(road) / "hdm4_sections.csv"), read(folder(road) / "hdm4_fields.csv")
    assert list(rows[0]) == [f["field"] for f in fields] == list(hdm4.FIELDS)
    assert len(rows) == len({r["segment_id"] for r in read(folder(road) / "segments_homogeneous.csv")})
    by = {f["field"]: f for f in fields}
    never = ("roughness_iri_m_km", "mean_rut_depth_mm", "texture_depth_mm", "skid_resistance", "structural_number",
             "all_structural_cracking_pct", "wide_structural_cracking_pct", "ravelled_area_pct", "edge_break_m2_per_km",
             "transverse_thermal_cracks_per_km")
    for name in never:
        assert by[name]["filled"] == "no" and len(by[name]["reason"]) > 20, name
        assert all(r[name] == "" for r in rows), name
    assert all(f["unit"] != "" for f in fields)
    assert sum(float(r["length_km"]) for r in rows) == pytest.approx(ROAD_M / 1000)
    assert {r["carriageway_width_m"] for r in rows} == {"7.0"}
    potholes = {r["start_km"]: r for r in rows}
    unknown = potholes["0.9"]
    assert unknown["potholes_per_km"] == "" and float(unknown["potholes_judged_share"]) == 0.0      # empty, not zero


def test_an_iri_band_cannot_leave_without_its_label(road):
    rows = read(folder(road) / "hdm4_sections.csv")
    assert all(r["iri_visual_estimate_low_m_km"] == "" and r["iri_visual_estimate_source"] == "" for r in rows)   # no formula yet
    m = load_manifest(road / "survey.yaml")
    merged = [segments.merge(METHOD, [t for t in table(road) if t["state"] == "rated"][:2])]
    formula = {"id": "made-up", "calibration": "none", "bands": [{"vci_from": 0, "vci_to": 100, "low": 4.0, "high": 8.0}]}
    made = hdm4.rows(m, merged, formula=formula)
    assert (made[0]["iri_visual_estimate_low_m_km"], made[0]["iri_visual_estimate_high_m_km"],
            made[0]["iri_visual_estimate_source"]) == (4.0, 8.0, "visual_estimate")
    assert made[0]["roughness_iri_m_km"] is None                                # never as measured roughness
    hdm4.check(made)
    with pytest.raises(hdm4.Hdm4Error, match="visual_estimate"):
        hdm4.check([{**made[0], "iri_visual_estimate_source": None}])
    with pytest.raises(hdm4.Hdm4Error, match="roughness_iri_m_km"):
        hdm4.check([{**made[0], "roughness_iri_m_km": 6.0}])
    with pytest.raises(hdm4.Hdm4Error, match="fields"):
        hdm4.check([{k: v for k, v in made[0].items() if k != "length_km"}])


def test_a_width_nobody_gave_is_left_empty(tmp_path):
    manifest = h.survey(tmp_path, sections=2, width_m=None)
    for run in ("a", "b"):
        h.rate(tmp_path, run)
    cli.main(["consensus", str(manifest), "--runs", "a,b", "--name", "c1"])
    assert cli.main(["export", str(manifest), "--name", "c1"]) == 0
    assert {r["carriageway_width_m"] for r in read(folder(tmp_path) / "hdm4_sections.csv")} == {""}
    field = next(f for f in read(folder(tmp_path) / "hdm4_fields.csv") if f["field"] == "carriageway_width_m")
    assert field["filled"] == "no" and "manifest" in field["reason"]


# --- the appraisal -----------------------------------------------------------------------------

def test_a_complete_table_runs_through_the_cost_benefit_analysis(road):
    store = appraisal.condition_store(read(folder(road) / "sections.csv"), iri_m_km=9.0, iri_source="RoadLab Pro run, Dec 2026")
    assert (store["surface_type"], store["iri"], store["iri_source"]) == ("paved_asphalt", 9.0, "RoadLab Pro run, Dec 2026")
    assert store["road_length_km"] == pytest.approx(ROAD_M / 1000) and store["source"] == "condition_engine"
    assert store["judged_share"] == pytest.approx(1040 / 1240) and len(store["sections"]) == SECTIONS
    assert set(store["not_given"]) == {"condition_rating", "overall_condition", "drainage_condition"}
    assert not set(store["not_given"]) & set(store)                 # said to be missing, not filled with a guess
    inputs = appraisal.cba_inputs(store, base_adt=3000, growth_rate=0.035, construction_cost_total=1_000_000)
    with_, without = P.VOC_RATES["with_project"], P.VOC_RATES["without_project"]
    assert inputs["voc_without"] == pytest.approx({c: with_[c] + 0.5 * (without[c] - with_[c]) for c in without})  # as app.py: (9 - 4) / 10
    done = run_cba(**inputs)
    assert math.isfinite(done["npv"]) and done["yearly_cashflows"]
    smooth = appraisal.cba_inputs({**store, "iri": 3.0}, base_adt=3000, growth_rate=0.035, construction_cost_total=1_000_000)
    assert run_cba(**smooth)["npv"] < done["npv"]                   # a smoother road has less to gain


def test_a_table_without_what_the_appraisal_needs_is_refused(road):
    rows = read(folder(road) / "sections.csv")
    good = {"iri_m_km": 9.0, "iri_source": "profiler"}
    holed = [dict(r) for r in rows]
    holed[4]["surface_type"] = ""
    mixed = [dict(r) for r in rows]
    mixed[4]["surface_type"] = "gravel"
    strange = [{**r, "surface_type": "cobbles"} for r in rows]
    nothing = [{**r, "state": "not_rated"} for r in rows]
    for bad, args, word in ((holed, good, "surface_type.*0\\+400"), (mixed, good, "gravel"), (strange, good, "cobbles"),
                            ([], good, "no sections"), (nothing, good, "rated"),
                            (rows, {**good, "iri_m_km": None}, "IRI"), (rows, {**good, "iri_m_km": 0}, "IRI"),
                            (rows, {**good, "iri_m_km": float("nan")}, "IRI"), (rows, {**good, "iri_source": " "}, "source")):
        with pytest.raises(appraisal.AppraisalError, match=word):
            appraisal.condition_store(bad, **args)
    store = appraisal.condition_store(rows, **good)
    complete = {"base_adt": 3000, "growth_rate": 0.035, "construction_cost_total": 1_000_000}
    for key in complete:
        with pytest.raises(appraisal.AppraisalError, match=key):
            appraisal.cba_inputs(store, **{**complete, key: None})


# --- the report --------------------------------------------------------------------------------

def test_the_report_opens_with_what_is_known_and_what_is_not(road):
    text = (folder(road) / "report.html").read_text(encoding="utf-8")
    first = text.split('id="coverage"', 1)[1].split("</section>", 1)[0]
    # 11 sections, 1,040 m, are settled; 100 m wait; 100 m nobody rated.
    for label, share in (("Rated", "83.9%"), ("Waiting for a person", "8.1%"), ("Not rated", "8.1%")):
        assert re.search(rf"{label}.*?{re.escape(share)}", first, re.S), label
    assert text.index('id="coverage"') < text.index("<svg")
    assert consensus.NOTE in text and "Test &lt;road&gt;" in text and "Test <road>" not in text
    for said in ("Rutting", "Roughness", "roadside", "claude-opus-5-5", "claude-fable-5-2", METHOD.sha256[:12]):
        assert said in text, said


def test_the_report_needs_no_network(road, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the export opened a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    export.build(load_manifest(road / "survey.yaml"), METHOD, "c1", [200, 500, 1000])
    text = (folder(road) / "report.html").read_text(encoding="utf-8")
    assert not re.search(r"<script|<link|<iframe|@import|url\((?!#)|(?:src|srcset)\s*=", text)
    assert text.count("<svg") >= 2                                  # the map and the strip chart, drawn in the page
    assert text.count("<title>") >= 2 * SECTIONS                    # each section says what it is when pointed at


# --- what is left out, and provenance ----------------------------------------------------------

def test_what_the_dataset_does_not_hold_is_a_file_of_its_own(road):
    rows = {r["item"]: r["reason"] for r in read(folder(road) / "not_surveyed.csv")}
    assert {d["id"] for d in METHOD.distresses if d["dashcam"] == "no"} <= set(rows)
    assert {"iri", "is_index", "vci_category", "roadside_and_equity"} <= set(rows)
    assert all(len(reason) > 20 for reason in rows.values())


def test_every_row_of_condition_says_where_it_comes_from(road):
    for path in [folder(road) / "sections.csv", folder(road) / "hdm4_sections.csv", *folder(road).glob("segments_*.csv")]:
        for r in read(path):
            assert r["models"] == "claude-fable-5-2;claude-opus-5-5" and r["prompt_versions"] == "section_v2", path.name
            assert r["method_version"] == METHOD.version and r["rules_version"], path.name
    pictures = {r["section_id"]: r["image_sha256"].split(";") for r in read(folder(road) / "sections.csv") if r["image_sha256"]}
    first = read(folder(road) / "segments_200m.csv")[0]
    listed = "\n".join(p for s in first["section_ids"].split(";") for p in pictures[s])
    assert first["image_list_sha256"] == hashlib.sha256(listed.encode()).hexdigest()
    assert all(len(r["image_list_sha256"]) == 64 for r in read(folder(road) / "hdm4_sections.csv"))


def test_the_export_names_its_sources_and_is_repeatable(road, capsys):
    done = json.loads((folder(road) / "export.json").read_text())
    for key in ("consensus", "runs", "method_sha256", "rules_sha256", "consensus_sha256", "files"):
        assert done[key], key
    on_disk = {p.name for p in folder(road).iterdir()} - {"export.json"}
    assert set(done["files"]) == on_disk
    before = h.tree_hash(folder(road))
    consensus_before = h.tree_hash(road / "out" / "consensus")
    assert cli.main(["export", str(road / "survey.yaml"), "--name", "c1", "--segments", "200,500,1000"]) == 0
    assert h.tree_hash(folder(road)) == before and h.tree_hash(road / "out" / "consensus") == consensus_before
    assert "83.9%" in capsys.readouterr().out


def test_an_export_leaves_no_file_from_an_earlier_one(tmp_path):
    manifest = h.survey(tmp_path, sections=4)
    for run in ("a", "b"):
        h.rate(tmp_path, run)
    cli.main(["consensus", str(manifest), "--runs", "a,b", "--name", "c1"])
    cli.main(["export", str(manifest), "--name", "c1", "--segments", "200"])
    (folder(tmp_path) / "my-notes.txt").write_text("mine")
    cli.main(["export", str(manifest), "--name", "c1", "--segments", "400"])
    names = {p.name for p in folder(tmp_path).iterdir()}
    assert "segments_400m.csv" in names and "segments_200m.csv" not in names
    assert "my-notes.txt" in names                                  # only its own files


def test_there_is_nothing_to_export_without_a_consensus(road, capsys):
    assert cli.main(["export", str(road / "survey.yaml"), "--name", "nope"]) == 1
    assert "nope" in capsys.readouterr().err


@pytest.mark.skipif(not os.environ.get("TARA_RATED_SURVEY"),
                    reason="TARA_RATED_SURVEY (a survey.yaml with collected rating runs) is not set")
def test_real_ratings_are_conserved_through_every_segment_length(tmp_path):
    m = load_manifest(os.environ["TARA_RATED_SURVEY"])
    names = sorted(p.parent.name for p in (m.out_dir / "consensus").glob("*/summary.json"))
    if not names:
        pytest.skip("no consensus has been built for this survey yet")
    rows = segments.section_table(m, METHOD, names[0])
    for length in (500, 1000, 5000):
        merged = [segments.merge(METHOD, g) for g in segments.fixed(rows, length)]
        for did in h.ASKED:
            for key in ("affected_length_m", "assessed_length_m", "count"):
                assert math.isclose(sum(s["distresses"][did][key] or 0 for s in merged),
                                    sum(r["distresses"][did][key] or 0 for r in rows), abs_tol=1e-6)
