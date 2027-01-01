"""Traffic above the road's capacity earns no benefit: a full road cannot carry it."""

import pytest

from agent.tools import execute_tool
from engine.cba import run_cba
from engine.inputs import appraisal_inputs
from engine.sensitivity import run_sensitivity_analysis
from engine.tests.test_missing_inputs import FORM
from engine.traffic import describe_congestion, forecast_traffic
from output.report import generate_report_markdown

ROAD = {"road_length_km": 10, "construction_cost_total": 20e6}
USERS = ("voc_savings", "vot_savings", "accident_savings", "generated_traffic")


def yearly(**changes):
    result = run_cba(**ROAD | changes)
    return [y["benefits"] for y in result["yearly_cashflows"] if not y["is_construction"]], result


def test_benefits_stop_growing_once_the_road_is_full():
    """8,000 vehicles a day on a two-lane road is full from the first year, so every year earns the same."""
    benefits, _ = yearly(base_adt=9000, growth_rate=0.05)
    for name in USERS:
        assert len({b[name] for b in benefits}) == 1
    at_capacity, _ = yearly(base_adt=8000, growth_rate=0.0, include_generated_traffic=False)
    assert sum(benefits[0][n] for n in USERS) == pytest.approx(sum(at_capacity[0][n] for n in USERS), abs=2)


def test_todays_traffic_fills_the_road_before_new_trips_do():
    """7,500 already there leaves room for 500 of the new trips."""
    forecast = forecast_traffic(7500, 0.0, road_length_km=10, generated_traffic_pct=0.2)
    full = run_cba(**ROAD, traffic_forecast=forecast)["yearly_cashflows"][-2]["benefits"]
    roomy = run_cba(**ROAD, traffic_forecast=forecast | {"capacity": 10_000})["yearly_cashflows"][-2]["benefits"]
    assert full["voc_savings"] == roomy["voc_savings"]
    assert full["generated_traffic"] == pytest.approx(roomy["generated_traffic"] * 500 / 1500, abs=1)


def test_a_road_that_never_fills_is_untouched():
    forecast = forecast_traffic(3000, 0.035, road_length_km=10)
    assert run_cba(**ROAD, traffic_forecast=forecast)["npv"] == run_cba(**ROAD, traffic_forecast=forecast | {"capacity": 1e9})["npv"]


def test_the_forecast_still_shows_the_traffic_that_wants_to_use_the_road():
    _, result = yearly(base_adt=9000, growth_rate=0.05)
    assert result["traffic_forecast"]["yearly"][-1]["total_adt"] > 20_000


def test_a_forecast_without_a_capacity_is_refused():
    forecast = forecast_traffic(3000, 0.035, road_length_km=10)
    del forecast["capacity"]
    with pytest.raises(ValueError, match="capacity"):
        run_cba(**ROAD, traffic_forecast=forecast)


def test_the_result_says_the_benefits_are_held():
    said = describe_congestion(forecast_traffic(6000, 0.035, road_length_km=10))
    assert "No benefit is counted for traffic above capacity" in said


def test_a_dual_carriageway_is_held_at_its_own_capacity():
    """15,000 a day is far over two lanes and well inside 25,000, in the form, the chat and the sensitivity tests."""
    form = FORM | {"adt": 15_000, "growth_rate_pct": 0}
    two, dual = (run_cba(**appraisal_inputs(**form | {"road_type": kind})) for kind in ("two_lane_paved", "dual_carriageway"))
    assert dual["traffic_forecast"]["capacity"] == 25_000 and dual["npv"] > two["npv"]
    assert run_sensitivity_analysis(appraisal_inputs(**form | {"road_type": "dual_carriageway"}), ["construction_cost"])[
        "base_case"]["npv"] == dual["npv"]
    asked = ROAD | {"base_adt": 15_000, "growth_rate": 0.0, "finished_surface": "sealed"}
    assert execute_tool("run_cba", asked | {"road_type": "dual_carriageway"})["_full_result"]["traffic_forecast"]["capacity"] == 25_000
    assert "two lanes, which carry 8,000" in execute_tool("run_cba", asked)["summary"]
    assert "| Road Capacity | 25,000 vehicles/day |" in generate_report_markdown(cba_results=dual)


def test_the_lanes_of_the_finished_road_are_needed():
    with pytest.raises(ValueError, match="lanes"):
        appraisal_inputs(**FORM | {"road_type": None})
