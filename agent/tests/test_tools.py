"""The chat agent's tools say what was assumed and what is missing. No call is made."""

import pytest

from agent.prompts import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS, execute_tool
from config.parameters import EOCK

ROAD = {"road_length_km": 10, "construction_cost_total": 8_000_000, "base_adt": 3000}
UPKEEP = {"old_road_routine_per_km_year": 2560, "old_road_repair_per_km": 0}


def test_a_growth_rate_nobody_gave_is_called_assumed():
    assert "assumed" in execute_tool("run_cba", ROAD)["summary"]
    assert "assumed" not in execute_tool("run_cba", ROAD | {"growth_rate": 0.035, "discount_rate": 0.12, "construction_years": 3} | UPKEEP)["summary"]


def test_the_discount_rate_and_period_nobody_gave_are_called_assumed():
    summary = execute_tool("run_cba", ROAD | {"growth_rate": 0.0})["summary"]
    assert "discount rate 11.0%" in summary and "construction period 3 years" in summary and "growth" not in summary


def test_a_forecast_without_a_road_length_is_an_error():
    assert "road_length_km" in execute_tool("forecast_traffic", {"base_adt": 3000})["error"]


def test_equity_without_a_facility_search_is_an_error():
    assert "facilities" in execute_tool("calculate_equity", {"road_data": {"total_length_km": 10}})["error"]
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "calculate_equity")
    assert "facilities_data" in tool["input_schema"]["required"]


def test_sensitivity_uses_the_requested_discount_rate():
    """The chat's sensitivity base case is the appraisal it follows."""
    inputs = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": 8e6,
              "construction_years": 3, "discount_rate": 0.10} | UPKEEP
    appraisal = execute_tool("run_cba", inputs)["_full_result"]
    sensitivity = execute_tool("run_sensitivity", inputs)
    assert sensitivity["result"]["base_case"]["npv"] == pytest.approx(appraisal["npv"])
    assert "assumed" not in sensitivity["summary"]


def test_sensitivity_says_when_it_assumed_the_discount_rate():
    found = execute_tool("run_sensitivity", {"base_adt": 3000, "road_length_km": 10, "construction_cost_total": 8e6})
    assert "discount rate 11.0%" in found["summary"]
    assert "traffic growth" in found["summary"]


def test_the_tools_state_the_standard_discount_rate():
    for name in ("run_cba", "run_sensitivity"):
        tool = next(t for t in TOOL_DEFINITIONS if t["name"] == name)
        assert tool["input_schema"]["properties"]["discount_rate"]["default"] == EOCK
        assert "11%" in tool["input_schema"]["properties"]["discount_rate"]["description"]
    assert "Discount rate: 11%" in SYSTEM_PROMPT


def test_sensitivity_tool_offers_the_discount_rate():
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "run_sensitivity")
    assert "discount_rate" in tool["input_schema"]["properties"]
