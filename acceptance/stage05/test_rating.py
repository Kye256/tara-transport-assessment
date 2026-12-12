"""Stage 5: what a rating is, as data. The method file, the answer schema and the arithmetic.

No model is called and no footage is read. Values marked with a manual page are the manual's own.
"""

from __future__ import annotations

import copy
import json

import pytest

from condition import method as M
from condition import rating as R

METHOD = M.load_method()
ASKED = [d["id"] for d in METHOD.asked]
NOT_ASKED = [d["id"] for d in METHOD.distresses if d["dashcam"] == "no"]
N = 10


def answer(present: dict | None = None, hidden: tuple[int, ...] = ()) -> dict:
    """An answer for N frames in which everything asked is absent unless given in ``present``."""
    frames = [{"frame": i, "road_visible": "not_visible" if i in hidden else "clear",
               "hidden_by": "vehicle ahead" if i in hidden else ""} for i in range(1, N + 1)]
    distresses = {d: {"status": "absent"} for d in ASKED}
    distresses.update(present or {})
    return {"frames": frames, "distresses": distresses, "comment": ""}


def meta(index: int = 0, **over) -> dict:
    start = 100.0 * index
    m = {"section_id": f"{index}_{int(start)}", "pass_id": "outbound", "chainage_start_m": start,
         "chainage_end_m": start + 100.0, "frame_chainages_m": [start + 5 + 10 * i for i in range(N)],
         "spacing_m": 10.0, "model": "test-model", "prompt_version": "section_v1",
         "image_sha256": [f"{index:02d}{i:02d}" + "0" * 60 for i in range(N)]}
    m.update(over)
    return m


def section(index: int = 0, present: dict | None = None, hidden: tuple[int, ...] = ()) -> dict:
    return R.section_rating(METHOD, answer(present, hidden), meta(index))


# --- the method file -------------------------------------------------------------------------

def test_method_file_carries_the_published_scales():
    d = METHOD.data
    assert sorted(d["degree_scale"]["levels"]) == [0, 1, 2, 3, 4, 5]          # TMH9 Part A, Table A.1, p. A-3
    assert [d["extent_scale"]["levels"][k]["up_to_percent"] for k in (1, 2, 3, 4, 5)] == [5, 10, 25, 50, 100]  # Table A.2, p. A-4
    weights = {x["id"]: x["vci_weight"] for x in METHOD.distresses}           # ReCAP Part B, Table B.5-1, p. 49
    assert sum(1 for w in weights.values() if w is not None) == 23
    assert weights["rutting"] == 2.0 and weights["roughness"] == 2.0 and weights["skid_resistance"] == 1.0
    assert weights["potholes"] == 1.2 and weights["crocodile_cracks"] == 1.2 and weights["edge_break"] == 0.7
    assert weights["surfacing_texture"] is None and weights["surfacing_voids"] is None
    assert round(sum(w for w in weights.values() if w is not None), 1) == 24.5


def test_every_distress_states_its_visibility_and_source():
    for x in METHOD.distresses:
        assert x["dashcam"] in ("yes", "partly", "no")
        assert x["dashcam_reason"].strip()
        assert x["source"]["doc"] in METHOD.data["sources"] and x["source"]["page"]
        if x["dashcam"] != "no":
            assert sorted(x["degrees"]) == [1, 3, 5]
    assert {"rutting", "roughness", "skid_resistance"} <= set(NOT_ASKED)
    assert {"potholes", "patching", "crocodile_cracks"} <= set(ASKED)


def test_a_method_file_without_visibility_is_refused(tmp_path):
    text = M.DEFAULT_PATH.read_text(encoding="utf-8").replace('    dashcam: "yes"\n', "", 1)
    bad = tmp_path / "method.yaml"
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(M.MethodError, match="dashcam"):
        M.load_method(bad)


def test_method_hash_is_the_hash_of_the_file():
    import hashlib
    assert METHOD.sha256 == hashlib.sha256(M.DEFAULT_PATH.read_bytes()).hexdigest()
    assert METHOD.id == "recap_flexible" and METHOD.version


# --- the answer schema ------------------------------------------------------------------------

def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_schema_asks_only_for_what_a_dashcam_can_show():
    schema = M.answer_schema(METHOD)
    # Stage 16 makes the distresses a list of one item shape, because the API refused the larger schema.
    # Both forms are read here so this test holds before and after that build.
    d = schema["properties"]["distresses"]
    ids = d["items"]["properties"]["id"]["enum"] if d.get("type") == "array" else list(d["properties"])
    assert sorted(ids) == sorted(ASKED)
    text = json.dumps(schema)
    for hidden in NOT_ASKED:
        assert f'"{hidden}"' not in text


def test_schema_stays_within_what_structured_outputs_accept():
    schema = M.answer_schema(METHOD)
    banned = {"minimum", "maximum", "multipleOf", "minLength", "maxLength", "minItems", "maxItems", "pattern",
              "if", "then", "else", "not", "oneOf"}
    for node in _walk(schema):
        assert not banned & set(node), banned & set(node)
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert sorted(node["required"]) == sorted(node["properties"])
    assert M.answer_schema(METHOD) == schema          # the same every time, so its compiled form is reused


def test_a_hand_written_answer_is_accepted():
    a = answer({"potholes": {"status": "present", "degree": 5, "frames": [4], "count": 3},
                "crocodile_cracks": {"status": "present", "degree": 3, "frames": [4, 5, 6]},
                "bleeding": {"status": "not_assessable", "reason": "wet surface"}}, hidden=(9,))
    M.validate_answer(METHOD, a, N)


@pytest.mark.parametrize("change, message", [
    (lambda a: a["frames"].pop(), "frames"),                                              # a frame with no visibility statement
    (lambda a: a["frames"][0].pop("road_visible"), "road_visible"),
    (lambda a: a["distresses"].pop("potholes"), "missing"),
    (lambda a: a["distresses"].update(rutting={"status": "absent"}), "not asked"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 4, "count": 1}), "extent"),   # degree with no extent
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 4, "frames": [], "count": 1}), "extent"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "frames": [2], "count": 1}), "degree"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 0, "frames": [2], "count": 1}), "degree"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 4, "frames": [2]}), "count"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 4, "frames": [11], "count": 1}), "frames"),
    (lambda a: a["distresses"].update(potholes={"status": "present", "degree": 4, "frames": [9], "count": 1}), "visible"),
    (lambda a: a["distresses"].update(bleeding={"status": "not_assessable"}), "reason"),
    (lambda a: a["distresses"].update(bleeding={"status": "unknown"}), "status"),
])
def test_a_wrong_answer_is_refused(change, message):
    a = answer(hidden=(9,))
    change(a)
    with pytest.raises(M.AnswerError, match=message):
        M.validate_answer(METHOD, a, N)


def test_absent_cannot_be_said_of_road_nobody_saw():
    a = answer(hidden=tuple(range(1, N + 1)))
    with pytest.raises(M.AnswerError, match="not_assessable"):
        M.validate_answer(METHOD, a, N)
    for d in ASKED:
        a["distresses"][d] = {"status": "not_assessable", "reason": "road hidden in every frame"}
    M.validate_answer(METHOD, a, N)


# --- the prompt -------------------------------------------------------------------------------

def test_prompt_is_versioned_and_asks_only_for_visible_distresses():
    p = M.render_prompt(METHOD)
    assert p.version == M.DEFAULT_PROMPT_VERSION and len(p.sha256) == 64          # section_v2 from stage 16 on
    assert M.render_prompt(METHOD).sha256 == p.sha256
    for d in ASKED:
        assert f"[{d}]" in p.text
    for d in NOT_ASKED:
        assert f"[{d}]" not in p.text
    low = p.text.lower()
    for word in ("rutting", "roughness", "skid resistance"):
        assert word not in low
    assert "not_assessable" in p.text and "hidden_by" in p.text and "{{" not in p.text
    assert METHOD.distress("potholes")["degrees"][5] in p.text


# --- one section ------------------------------------------------------------------------------

def test_extent_bands_follow_table_a2():
    # TMH9 Part A, Table A.2, p. A-4: under 5, 5 to 10, 10 to 25, 25 to 50, over 50 percent.
    cases = {0.5: 1, 4.9: 1, 5: 2, 10: 2, 10.1: 3, 25: 3, 25.1: 4, 50: 4, 50.1: 5, 100: 5}
    for percent, code in cases.items():
        assert R.extent_code(METHOD, percent) == code, percent
    with pytest.raises(ValueError):
        R.extent_code(METHOD, 0)


def test_section_rating_gives_quantities_and_keeps_its_provenance():
    s = section(3, {"potholes": {"status": "present", "degree": 5, "frames": [4], "count": 3},
                    "crocodile_cracks": {"status": "present", "degree": 3, "frames": [4, 5, 6]}}, hidden=(9, 10))
    assert s["assessed_length_m"] == 80.0 and s["assessed_share"] == pytest.approx(0.8)
    assert s["frames_by_visibility"] == {"clear": 8, "partly_hidden": 0, "mostly_hidden": 0, "not_visible": 2}
    assert s["visibility_source"] == "rater"
    p, c = s["distresses"]["potholes"], s["distresses"]["crocodile_cracks"]
    assert (p["degree"], p["affected_length_m"], p["count"], p["at_m"]) == (5, 10.0, 3, [335.0])
    assert p["extent"] == 3                      # 10 m of 80 m assessed is 12.5 percent
    assert (c["affected_length_m"], c["extent"]) == (30.0, 4)
    e = s["distresses"]["edge_break"]
    assert (e["status"], e["degree"], e["affected_length_m"], e["extent"]) == ("absent", 0, 0.0, None)
    assert s["method_id"] == "recap_flexible" and s["method_sha256"] == METHOD.sha256 and s["method_version"] == METHOD.version
    assert s["model"] == "test-model" and s["prompt_version"] == "section_v1" and len(s["image_sha256"]) == N
    assert set(s["distresses"]) == set(ASKED)


@pytest.mark.parametrize("key", ["model", "prompt_version", "image_sha256", "spacing_m", "frame_chainages_m"])
def test_section_rating_refuses_missing_provenance(key):
    m = meta()
    m.pop(key)
    with pytest.raises(R.RatingError, match=key):
        R.section_rating(METHOD, answer(), m)


def test_not_assessable_is_kept_apart_from_absent():
    s = section(0, {"bleeding": {"status": "not_assessable", "reason": "wet surface"}})
    b = s["distresses"]["bleeding"]
    assert (b["status"], b["degree"], b["affected_length_m"], b["reason"]) == ("not_assessable", None, None, "wet surface")


# --- a segment from sections ------------------------------------------------------------------

def _twenty():
    """Twenty clean sections, with one cluster of severe potholes in the eighth."""
    return [section(i, {"potholes": {"status": "present", "degree": 5, "frames": [4], "count": 6}} if i == 7 else None)
            for i in range(20)]


def test_one_severe_cluster_survives_merging_into_two_kilometres():
    seg = R.merge_sections(METHOD, _twenty())
    p = seg["distresses"]["potholes"]
    assert seg["length_m"] == 2000.0 and seg["chainage_start_m"] == 0.0 and seg["chainage_end_m"] == 2000.0
    assert (p["status"], p["degree"], p["max_degree"]) == ("present", 5, 5)
    assert p["extent"] == 1                       # 10 m of 2,000 m is 0.5 percent: isolated
    assert p["affected_length_m"] == 10.0 and p["count"] == 6 and p["count_per_km"] == pytest.approx(3.0)
    assert p["worst_at_m"] == [735.0]
    # Averaging the twenty section codes would give degree 0.25 and extent 0.1: the defect would vanish.
    mean_degree = sum(s["distresses"]["potholes"]["degree"] for s in _twenty()) / 20
    assert mean_degree == 0.25 and p["degree"] != round(mean_degree)
    assert len(seg["image_sha256"]) == 200 and len(seg["section_ids"]) == 20


def test_merged_degree_is_the_dominant_one_and_the_worst_is_still_reported():
    secs = [section(i, {"crocodile_cracks": {"status": "present", "degree": 2, "frames": [1, 2, 3, 4, 5, 6]}}) for i in range(4)]
    secs.append(section(4, {"crocodile_cracks": {"status": "present", "degree": 5, "frames": [2, 3]}}))
    c = R.merge_sections(METHOD, secs)["distresses"]["crocodile_cracks"]
    assert (c["degree"], c["max_degree"], c["worst_at_m"]) == (2, 5, [415.0, 425.0])
    assert c["degree_lengths_m"] == {"2": 240.0, "5": 20.0}
    assert c["affected_length_m"] == 260.0 and c["extent"] == 5          # 260 of 500 m


def test_road_nobody_saw_is_not_counted_as_sound():
    secs = [section(0, {"potholes": {"status": "present", "degree": 3, "frames": [1, 2], "count": 2}}),
            R.section_rating(METHOD, {**answer(hidden=tuple(range(1, N + 1))),
                                      "distresses": {d: {"status": "not_assessable", "reason": "hidden"} for d in ASKED}}, meta(1))]
    seg = R.merge_sections(METHOD, secs)
    p = seg["distresses"]["potholes"]
    assert seg["assessed_length_m"] == 100.0 and seg["assessed_share"] == pytest.approx(0.5)
    assert (p["assessed_length_m"], p["sections_not_assessable"], p["extent"]) == (100.0, 1, 3)   # 20 m of the 100 m seen
    assert p["count_per_km"] == pytest.approx(20.0)
    hidden_only = R.merge_sections(METHOD, secs[1:])
    assert hidden_only["distresses"]["potholes"]["status"] == "not_assessable"
    assert hidden_only["distresses"]["potholes"]["degree"] is None


def test_ratings_from_different_models_or_passes_are_not_merged():
    a, b = section(0), section(1)
    for key, value in (("model", "other-model"), ("pass_id", "return"), ("prompt_version", "section_v2"), ("method_sha256", "0" * 64)):
        c = copy.deepcopy(b)
        c[key] = value
        with pytest.raises(R.RatingError, match=key):
            R.merge_sections(METHOD, [a, c])
    with pytest.raises(R.RatingError):
        R.merge_sections(METHOD, [])


# --- the indices ------------------------------------------------------------------------------

def test_vci_follows_the_published_formula():
    # ReCAP Part B, section B.5, p. 48: VCI = 100 (1 - C sum F), F = D x E x W, C = 1 / sum F(max).
    clean = R.merge_sections(METHOD, [section(i) for i in range(3)])
    v = R.vci(METHOD, clean["distresses"])
    assert v["value"] == pytest.approx(100.0)                                  # VCImax, p. 48
    worst = {d: {"status": "present", "degree": 5, "extent": 5} for d in ASKED}
    assert R.vci(METHOD, worst)["value"] == pytest.approx(0.0)                 # VCImin, p. 48
    one = {d: {"status": "absent", "degree": 0, "extent": None} for d in ASKED}
    one["potholes"] = {"status": "present", "degree": 4, "extent": 3}
    one["edge_break"] = {"status": "present", "degree": 2, "extent": 5}
    top = 25 * sum(METHOD.distress(d)["vci_weight"] for d in ASKED)
    assert R.vci(METHOD, one)["value"] == pytest.approx(100 * (1 - (4 * 3 * 1.2 + 2 * 5 * 0.7) / top))


def test_vci_reproduces_the_published_example():
    # ReCAP Part B, Annex C, p. 53: section RR100, panel 1. (degree, extent) per item in the order of
    # Table B.5-1; unpaved shoulders were not rated and are left out of both sums. Published result: 81.4.
    weighted = [d["id"] for d in METHOD.distresses if d["vci_weight"] is not None]
    published = [(1, 2), (2, 2), (3, 3), (0, 0), (1, 5), (0, 0),
                 (0, 0), (2, 3), (0, 0), (0, 0), (0, 0), (3, 5), (0, 0), (0, 0), (2, 2), (2, 1),
                 (3, 5), (2, 5), (1, 5), None, (1, 2), (0, 0), (2, 2)]
    assert len(weighted) == len(published) == 23 and weighted[19] == "unpaved_shoulders"
    ratings = {}
    for item, pair in zip(weighted, published):
        if pair is None:
            continue
        degree, extent = pair
        ratings[item] = ({"status": "present", "degree": degree, "extent": extent} if degree
                         else {"status": "absent", "degree": 0, "extent": None})
    v = R.vci(METHOD, ratings)
    assert round(v["value"], 1) == 81.4
    assert v["missing"] == ["unpaved_shoulders"] and v["complete"] is False


def test_a_dashcam_index_is_labelled_partial_and_gets_no_category():
    seg = R.merge_sections(METHOD, _twenty())
    v = R.vci(METHOD, seg["distresses"])
    assert v["complete"] is False and v["label"].startswith("partial") and v["category"] is None
    assert set(NOT_ASKED) & {"rutting", "roughness"} <= set(v["missing"]) and set(v["included"]) == set(ASKED)
    weighted = [d["id"] for d in METHOD.distresses if d["vci_weight"] is not None]
    full = {d: {"status": "present", "degree": 1, "extent": 1} for d in weighted}
    f = R.vci(METHOD, full)
    assert f["complete"] is True and f["label"] == "full" and f["value"] == pytest.approx(96.0)
    assert f["category"] == "Very good"                                        # Table B.5-2, pp. 49-50: 85 to 100
    assert R.vci(METHOD, {})["value"] is None


def test_is_index_reproduces_figure_3_1():
    # MoWT 2004 Pavement Rehabilitation Manual, Figure 3.1, p. 3.2. (cracking, deformation, repairs) -> Is
    cases = [
        ((None, None, None), 1),
        (((1, 5), None, None), 2),          # If 1, Id 0
        (((1, 60), None, None), 3),         # If 3
        (((3, 60), None, None), 4),         # If 5
        ((None, (1, 5), None), 3),          # Id 1
        ((None, (2, 30), None), 4),         # Id 3
        ((None, (3, 30), None), 5),         # Id 4
        (((2, 30), (2, 30), None), 5),      # If 3, Id 3
        (((3, 30), (2, 30), None), 6),      # If 4, Id 3
        (((2, 30), (3, 60), None), 7),      # If 3, Id 5
        (((1, 10), (1, 10), None), 3),      # 10 percent is still the first band
        (((1, 10.5), (1, 10), None), 4),    # severity 1 over 10 to 50 percent is printed as index 3
        (((1, 30), None, None), 3),
        (((1, 5), None, (2, 60)), 3),       # repairs severity 2 over 50 percent: +1
        (((1, 5), None, (2, 50)), 2),
        (((1, 5), None, (3, 30)), 3),
        (((1, 5), None, (1, 90)), 2),
        (((3, 60), (3, 60), (3, 60)), 7),   # the scale ends at 7
    ]
    for (cracking, deformation, repairs), expected in cases:
        assert R.is_index(METHOD, cracking, deformation, repairs) == expected, (cracking, deformation, repairs)
    with pytest.raises(ValueError):
        R.is_index(METHOD, (4, 20), None, None)


def test_is_is_not_derived_until_the_severity_rule_is_published():
    seg = R.merge_sections(METHOD, _twenty())
    out = R.is_from_segment(METHOD, seg)
    assert out["value"] is None and out["status"] == "not_derived" and "deformation" in out["reason"]


def test_iri_is_a_labelled_band_and_never_a_measurement():
    seg = R.merge_sections(METHOD, _twenty())
    v = R.vci(METHOD, seg["distresses"])
    none = R.iri_band(seg, v)
    assert METHOD.data["iri_formulas"] == []
    assert none["status"] == "unavailable" and none["reason"] and none["source"] == "visual_estimate"
    assert none["iri_visual_estimate_low_m_km"] is None and none["iri_visual_estimate_high_m_km"] is None
    made_up = {"id": "test-only", "calibration": "none: invented for this test",
               "bands": [{"vci_from": 90, "vci_to": 100, "low": 2.0, "high": 3.5}]}
    est = R.iri_band(seg, v, made_up)
    assert (est["iri_visual_estimate_low_m_km"], est["iri_visual_estimate_high_m_km"]) == (2.0, 3.5)
    assert est["status"] == "estimated" and est["source"] == "visual_estimate" and est["formula"] == "test-only"
    outside = R.iri_band(seg, {"value": 40.0}, made_up)
    assert outside["status"] == "unavailable" and outside["iri_visual_estimate_low_m_km"] is None
    for key in est:
        assert key not in ("iri", "iri_m_km", "roughness") and "measured" not in key


def test_export_marks_what_a_dashcam_did_not_survey():
    seg = R.merge_sections(METHOD, _twenty())
    rows = R.export_rows(METHOD, seg)
    assert [r["distress"] for r in rows] == [d["id"] for d in METHOD.distresses]
    by = {r["distress"]: r for r in rows}
    for d in NOT_ASKED:
        assert by[d]["status"] == "not_surveyed" and by[d]["degree"] is None and by[d]["reason"]
    assert (by["potholes"]["status"], by["potholes"]["max_degree"], by["potholes"]["extent"]) == ("present", 5, 1)
    assert by["edge_break"]["status"] == "absent"
    for r in rows:
        assert r["model"] == "test-model" and r["prompt_version"] == "section_v1"
        assert r["method_sha256"] == METHOD.sha256 and r["method_version"] == METHOD.version
        assert len(r["image_sha256"]) == 200
