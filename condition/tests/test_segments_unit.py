"""Cases of the stage 10 grouping that the acceptance tests do not reach."""

from __future__ import annotations

import pytest

from condition import report, segments
from condition.method import load_method

METHOD = load_method()


def row(index: int, **given: dict) -> dict:
    """A rated section where everything is absent except what is given."""
    absent = {"status": "absent", "degree": 0, "extent": None, "affected_length_m": 0.0, "assessed_length_m": 100.0,
              "count": 0, "confidence": "high", "reason": None, "gap_passes": []}
    return {"section_id": f"0+{index}00", "section_index": index, "start_m": index * 100.0, "end_m": index * 100.0 + 100,
            "length_m": 100.0, "state": "rated", "image_sha256": [], "sources": {},
            "distresses": {i["id"]: {**absent, **given.get(i["id"], {})} for i in METHOD.asked}}


def unseen(reason: str = "wet") -> dict:
    return {"status": "not_assessable", "degree": None, "affected_length_m": None, "assessed_length_m": None,
            "count": None, "confidence": "person", "reason": reason}


def test_a_section_where_nothing_could_be_assessed_is_not_sound():
    blind = row(0, **{i["id"]: unseen() for i in METHOD.asked})
    assert segments.condition_class(blind) == "not_rated"
    assert len(segments.homogeneous([blind, row(1), row(2)], 200.0)) == 2
    merged = segments.merge(METHOD, [blind])
    assert merged["distresses"]["potholes"]["status"] == "not_assessable" and merged["vci"]["value"] is None


def test_a_length_that_could_not_be_assessed_is_kept_apart():
    d = segments.merge(METHOD, [row(0, potholes=unseen()), row(1)])["distresses"]["potholes"]
    assert (d["status"], d["judged_m"], d["not_assessable_m"], d["assessed_length_m"]) == ("absent", 100.0, 100.0, 100.0)


def test_sections_out_of_order_or_repeated_are_refused():
    for bad in ([row(1), row(0)], [row(0), row(0)], []):
        with pytest.raises(segments.SegmentError):
            segments.merge(METHOD, bad)


def test_sections_of_different_origin_are_not_merged():
    with pytest.raises(segments.SegmentError, match="different"):
        segments.merge(METHOD, [row(0), {**row(1), "sources": {"models": "other"}}])


def test_chainages_round_to_the_metre():
    assert [report._chainage(m) for m in (0, 999.6, 1240.0, 30738.2)] == ["0+000", "1+000", "1+240", "30+738"]


def test_a_short_last_panel_keeps_its_chainages_apart():
    names = {i["id"]: i["name"] for i in METHOD.asked}
    road = [{**row(0), "section_index": i, "start_m": i * 100.0, "end_m": i * 100.0 + 100} for i in range(108)]
    chart = report._strip(road, names)
    assert ">10+000<" in chart and ">10+500<" not in chart
    assert ">0+500<" in report._strip(road[:8], names)          # a short road has room for them
