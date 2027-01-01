"""The chat agent's tools say what was assumed and what is missing. No call is made."""

import json

import pytest

from agent.prompts import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS, execute_tool
from config.parameters import EOCK
from engine.cba import run_cba

ROAD = {"road_length_km": 10, "construction_cost_total": 8_000_000, "base_adt": 3000, "growth_rate": 0.035,
        "finished_surface": "sealed"}
UPKEEP = {"old_road_routine_per_km_year": 2560, "old_road_repair_per_km": 0, "road_type": "two_lane_paved"}


@pytest.mark.parametrize("name", ["forecast_traffic", "run_cba", "run_sensitivity"])
def test_a_growth_rate_nobody_gave_is_asked_for(name):
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == name)
    assert "growth_rate" in tool["input_schema"]["required"]
    without = {key: value for key, value in ROAD.items() if key != "growth_rate"}
    assert "growth_rate" in execute_tool(name, without)["error"]


def test_the_chat_is_told_no_standard_growth_rate():
    assert "3.5%" not in SYSTEM_PROMPT and "0.035" not in json.dumps(TOOL_DEFINITIONS)


def test_nothing_is_called_assumed_when_everything_is_given():
    assert "assumed" not in execute_tool("run_cba", ROAD | {"growth_rate": 0.035, "discount_rate": 0.12, "construction_years": 3, "analysis_period": 20} | UPKEEP)["summary"]


def test_the_discount_rate_and_period_nobody_gave_are_named():
    summary = execute_tool("run_cba", ROAD | {"growth_rate": 0.0})["summary"]
    assert "discount rate 11.0%" in summary and "construction period 3 years" in summary and "growth" not in summary


def test_a_forecast_without_a_road_length_is_an_error():
    assert "road_length_km" in execute_tool("forecast_traffic", {"base_adt": 3000})["error"]


def test_counting_without_a_facility_search_is_an_error():
    assert "facilities" in execute_tool("count_facilities", {"road_data": {"lines": [[(1.0, 32.0), (1.1, 32.0)]]}})["error"]
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "count_facilities")
    assert "facilities_data" in tool["input_schema"]["required"]


def test_sensitivity_uses_the_requested_discount_rate():
    """The chat's sensitivity base case is the appraisal it follows."""
    inputs = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": 8e6,
              "construction_years": 3, "analysis_period": 20, "discount_rate": 0.10,
              "finished_surface": "sealed"} | UPKEEP
    appraisal = execute_tool("run_cba", inputs)["_full_result"]
    sensitivity = execute_tool("run_sensitivity", inputs)
    assert sensitivity["result"]["base_case"]["npv"] == pytest.approx(appraisal["npv"])
    assert "assumed" not in sensitivity["summary"]


def test_sensitivity_says_when_it_assumed_the_discount_rate():
    found = execute_tool("run_sensitivity", ROAD)
    assert "discount rate 11.0%" in found["summary"]


def test_the_tools_state_the_standard_discount_rate():
    for name in ("run_cba", "run_sensitivity"):
        tool = next(t for t in TOOL_DEFINITIONS if t["name"] == name)
        assert tool["input_schema"]["properties"]["discount_rate"]["default"] == EOCK
        assert "11%" in tool["input_schema"]["properties"]["discount_rate"]["description"]
    assert "Discount rate: 11%" in SYSTEM_PROMPT


def test_sensitivity_tool_offers_the_discount_rate():
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "run_sensitivity")
    assert "discount_rate" in tool["input_schema"]["properties"]


@pytest.mark.parametrize("road", [{}, {"found": True, "name": "R", "center": {"lat": 0.4, "lon": 32.5}}])
def test_a_map_with_no_road_line_is_an_error(road):
    found = execute_tool("create_map", {"road_data": road})
    assert "no coordinates" in found["error"]
    assert "map" not in found


def test_a_map_draws_the_road():
    line = [[0.40, 32.50], [0.41, 32.51]]
    road = {"found": True, "name": "R", "center": {"lat": 0.4, "lon": 32.5}, "coordinates_all": line,
            "segments": [{"name": "R", "coordinates": line, "surface": "gravel", "length_km": 1.5}]}
    found = execute_tool("create_map", {"road_data": road})
    assert any(type(layer).__name__ == "GeoJSON" for layer in found["map"]["children"])


@pytest.mark.parametrize("name", ["forecast_traffic", "run_cba", "run_sensitivity"])
def test_the_analysis_period_can_be_chosen(name):
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == name)
    assert "analysis_period" in tool["input_schema"]["properties"]
    assert "analysis period 20 years" in execute_tool(name, ROAD)["summary"]
    assert "analysis period" not in execute_tool(name, ROAD | {"analysis_period": 30})["summary"]


def test_a_longer_period_reaches_the_appraisal_and_its_sensitivity():
    inputs = ROAD | {"analysis_period": 30}
    appraisal = execute_tool("run_cba", inputs)
    engine_inputs = {key: value for key, value in ROAD.items() if key != "finished_surface"}
    assert appraisal["_full_result"]["npv"] == pytest.approx(run_cba(**engine_inputs, analysis_period=30)["npv"])
    assert appraisal["result"]["analysis_period"] == 30
    assert execute_tool("run_sensitivity", inputs)["result"]["base_case"]["npv"] == pytest.approx(appraisal["_full_result"]["npv"])
    assert len(execute_tool("forecast_traffic", inputs)["_full_result"]["yearly"]) == 33


def test_standard_vehicle_mix_and_road_condition_are_named():
    """The chat cannot take either, so every appraisal it runs uses the standard ones."""
    for name in ("run_cba", "run_sensitivity"):
        summary = execute_tool(name, ROAD)["summary"]
        assert "vehicle mix" in summary
        assert "IRI of 14 m/km" in summary


def test_the_appraisal_says_when_the_road_fills_up():
    assert "capacity" in execute_tool("run_cba", ROAD | {"base_adt": 6000})["summary"]
    assert "capacity" not in execute_tool("run_cba", ROAD | {"base_adt": 500})["summary"]
