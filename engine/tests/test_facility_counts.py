"""Hospitals, clinics, schools and markets near the road are counted one by one; there is no equity score."""

import pytest

import engine.equity as equity
from agent.prompts import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS, execute_tool
from engine.cba import run_cba
from engine.equity import count_facilities, describe_facility_counts
from output.report import generate_report_markdown, get_report_summary
from skills.road_database import line_parts

KM = 1 / 111.195  # degrees of latitude in a km; near the equator a degree of longitude is as long
ROAD = {"total_length_km": 10, "lines": [[(1.0, 32.0), (1.0 + 10 * KM, 32.0)]]}


def place(fclass: str, north_km: float, east_km: float) -> dict:
    return {"name": "Made up", "lat": 1.0 + north_km * KM, "lon": 32.0 + east_km * KM, "tags": {"fclass": fclass}}


def search(**places: list) -> dict:
    found = {"health": [], "education": [], "market": []} | places
    return {"facilities": found, "total_count": sum(map(len, found.values())), "buffer_km": 3.0}


def counts(road: dict = ROAD, **places: list) -> dict:
    return count_facilities(road, search(**places))["counts"]


def test_each_kind_is_counted_by_itself() -> None:
    assert counts(health=[place("hospital", 1, 0), place("clinic", 2, 1), place("clinic", 3, 1)],
                  education=[place("school", 4, 1)], market=[place("", 5, 1), place("", 6, 1)]
                  ) == {"hospitals": 1, "clinics": 2, "schools": 1, "markets": 2}


def test_doctors_pharmacies_and_colleges_are_not_counted() -> None:
    assert set(counts(health=[place("pharmacy", 1, 0), place("doctors", 1, 0)],
                      education=[place("college", 1, 0), place("kindergarten", 1, 0)]).values()) == {0}


@pytest.mark.parametrize("north, east, near", [
    (5, 1.9, True), (5, 2.1, False),  # beside the middle of a 10 km straight, far from both of its points
    (5, -1.9, True), (11.9, 0, True), (12.1, 0, False), (11.5, 1.5, False),  # past the end
])
def test_distance_is_to_the_road_line(north: float, east: float, near: bool) -> None:
    assert counts(education=[place("school", north, east)])["schools"] == int(near)


def test_the_gap_between_two_parts_of_a_road_is_not_road() -> None:
    parts = {"total_length_km": 2, "lines": [
        [(1.0, 32.0), (1.0 + KM, 32.0)], [(1.0 + 20 * KM, 32.0), (1.0 + 21 * KM, 32.0)]]}
    assert counts(parts, education=[place("school", 10, 0), place("school", 20.5, 1)])["schools"] == 1


def test_a_search_that_found_nothing_counts_none() -> None:
    assert set(counts().values()) == {0}


@pytest.mark.parametrize("road, found, missing", [
    ({"total_length_km": 10}, search(), "line"), (None, search(), "line"), (ROAD, None, "search"), (ROAD, {}, "search"),
    (ROAD, search() | {"buffer_km": 1.0}, "2 km"), (ROAD, {"facilities": {"health": []}, "buffer_km": 3.0}, "education"),
])
def test_nothing_is_counted_without_its_data(road: dict, found: dict, missing: str) -> None:
    with pytest.raises(ValueError, match=missing):
        count_facilities(road, found)


def test_no_score_is_left() -> None:
    result = count_facilities(ROAD, search(education=[place("school", 1, 0)]))
    assert set(result) == {"within_km", "counts"}
    assert not hasattr(equity, "calculate_equity_score")


def test_the_report_lists_the_counts_and_gives_no_score() -> None:
    result = count_facilities(ROAD, search(health=[place("hospital", 1, 0)], education=[place("school", 1, 0)] * 3))
    cba = run_cba(road_length_km=10, construction_cost_total=8e6, base_adt=3000, growth_rate=0.035)
    text = generate_report_markdown(road_data=ROAD | {"found": True, "name": "R"}, facilities_data=search(),
                                    cba_results=cba, equity_results=result)
    assert "| Hospitals | 1 |" in text and "| Schools | 3 |" in text and "| Markets | 0 |" in text
    assert "within 2 km of the road" in text and "No equity score" in text
    assert "/100" not in text and "on equity" not in text
    assert "Hospitals: 1, clinics: 0, schools: 3, markets: 0" in get_report_summary(cba, None, result)
    assert "2 km" in describe_facility_counts(result)


def test_the_chat_lists_counts_too() -> None:
    names = [tool["name"] for tool in TOOL_DEFINITIONS]
    assert "count_facilities" in names and "calculate_equity" not in names
    said = execute_tool("count_facilities", {"road_data": ROAD, "facilities_data": search(health=[place("clinic", 1, 0)])})
    assert "clinics: 1" in said["summary"] and said["_equity_results"]["counts"]["clinics"] == 1
    assert "search" in execute_tool("count_facilities", {"road_data": ROAD})["error"]
    assert "equity score" not in SYSTEM_PROMPT.lower().replace("no equity score", "")


def test_a_road_in_two_parts_keeps_them_apart() -> None:
    geometry = {"type": "MultiLineString", "coordinates": [[[32.0, 1.0], [32.0, 1.1]], [[32.0, 1.5], [32.0, 1.6]]]}
    assert line_parts({"geometries": [geometry, {"type": "LineString", "coordinates": [[32.1, 2.0], [32.1, 2.1]]}]}) == [
        [(1.0, 32.0), (1.1, 32.0)], [(1.5, 32.0), (1.6, 32.0)], [(2.0, 32.1), (2.1, 32.1)]]
