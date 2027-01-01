"""The chat agent's tools say what was assumed and what is missing. No call is made."""

from agent.tools import TOOL_DEFINITIONS, execute_tool

ROAD = {"road_length_km": 10, "construction_cost_total": 8_000_000, "base_adt": 3000}


def test_a_growth_rate_nobody_gave_is_called_assumed():
    assert "assumed" in execute_tool("run_cba", ROAD)["summary"]
    assert "assumed" not in execute_tool("run_cba", ROAD | {"growth_rate": 0.035, "discount_rate": 0.12, "construction_years": 3})["summary"]


def test_the_discount_rate_and_period_nobody_gave_are_called_assumed():
    summary = execute_tool("run_cba", ROAD | {"growth_rate": 0.0})["summary"]
    assert "discount rate 12.0%" in summary and "construction period 3 years" in summary and "growth" not in summary


def test_a_forecast_without_a_road_length_is_an_error():
    assert "road_length_km" in execute_tool("forecast_traffic", {"base_adt": 3000})["error"]


def test_equity_without_a_facility_search_is_an_error():
    assert "facilities" in execute_tool("calculate_equity", {"road_data": {"total_length_km": 10}})["error"]
    tool = next(t for t in TOOL_DEFINITIONS if t["name"] == "calculate_equity")
    assert "facilities_data" in tool["input_schema"]["required"]
