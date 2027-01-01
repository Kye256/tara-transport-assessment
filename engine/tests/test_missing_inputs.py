"""A missing or impossible input stops the appraisal; it never becomes a default or a verdict."""

import copy
import math

import pytest

from engine.cba import run_cba
from engine.deterioration import get_deterioration_summary
from engine.equity import calculate_equity_score
from engine.inputs import appraisal_inputs, known_road_length_km
from engine.sensitivity import run_sensitivity_analysis
from engine.traffic import forecast_traffic
from skills.osm_facilities import find_facilities
from video.vision_assess import assess_road

NAN = float("nan")
BASE = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": 8_000_000.0}
FORM = {
    "road_data": {"total_length_km": 12.5}, "video_data": None, "adt": 3000, "growth_rate_pct": 3.5,
    "traffic_pct_values": [45, 25, 20, 10], "total_cost": 8_000_000, "construction_years": 3,
    "discount_rate_pct": 12, "analysis_period": 20, "base_year": 2026,
    "old_road_routine": 2560, "repair_per_km": None, "repair_year": None, "repair_every_years": None,
    "road_type": "two_lane_paved",
}


# --- the cost-benefit analysis -------------------------------------------------------------------

@pytest.mark.parametrize("name, value", [
    ("base_adt", NAN), ("base_adt", -1), ("base_adt", math.inf), ("base_adt", "3000"),
    ("road_length_km", 0), ("road_length_km", NAN), ("road_length_km", None),
    ("construction_cost_total", 0), ("construction_cost_total", NAN), ("construction_cost_total", None),
    ("growth_rate", NAN), ("growth_rate", -1),
    ("discount_rate", NAN), ("discount_rate", -0.1), ("discount_rate", None),
    ("residual_value_factor", NAN),
    ("construction_years", 2.5), ("analysis_period", 0), ("analysis_period", NAN),
])
def test_a_missing_or_impossible_value_is_refused_by_name(name: str, value: object) -> None:
    with pytest.raises(ValueError, match=name):
        run_cba(**BASE | {name: value})


@pytest.mark.parametrize("name", ["road_length_km", "construction_cost_total"])
def test_length_and_cost_have_no_default(name: str) -> None:
    with pytest.raises(TypeError, match=name):
        run_cba(**{k: v for k, v in BASE.items() if k != name})


@pytest.mark.parametrize("key", ["normal_adt", "generated_adt"])
def test_a_gap_in_a_supplied_forecast_is_refused(key: str) -> None:
    forecast = copy.deepcopy(forecast_traffic(3000, growth_rate=0.035, road_length_km=10))
    forecast["yearly"][5][key] = NAN
    with pytest.raises(ValueError, match=key):
        run_cba(traffic_forecast=forecast, road_length_km=10, construction_cost_total=8_000_000.0)


@pytest.mark.parametrize("split", [{"Cars": NAN, "HGV": 0.5}, {"Cars": 0.5}, {"Cars": 1.5, "HGV": -0.5}, {"Lorries": 1.0}])
def test_a_vehicle_split_that_is_not_whole_is_refused(split: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="vehicle_split"):
        run_cba(**BASE, vehicle_split=split)


def test_a_missing_operating_cost_is_refused() -> None:
    with pytest.raises(ValueError, match="voc_without"):
        run_cba(**BASE, voc_without={"Cars": NAN, "Buses_LGV": 0.5, "HGV": 1.0, "Semi_Trailers": 1.0})


def test_no_growth_and_no_traffic_are_values_not_gaps() -> None:
    assert run_cba(**BASE | {"growth_rate": 0})["traffic_forecast"]["growth_rate"] == 0
    assert not run_cba(**BASE | {"base_adt": 0})["summary"]["economically_viable"]


def test_the_forecast_needs_a_road_length() -> None:
    with pytest.raises(TypeError, match="road_length_km"):
        forecast_traffic(3000)


# --- sensitivity ---------------------------------------------------------------------------------

def test_sensitivity_changes_the_growth_the_base_case_used() -> None:
    derived = run_sensitivity_analysis(BASE | {"growth_rate": None})
    given = run_sensitivity_analysis(BASE | {"growth_rate": run_cba(**BASE | {"growth_rate": None})["traffic_forecast"]["growth_rate"]})
    assert derived == given


def test_sensitivity_without_traffic_is_refused() -> None:
    forecast = forecast_traffic(3000, growth_rate=0.035, road_length_km=10)
    with pytest.raises(ValueError, match="base_adt"):
        run_sensitivity_analysis({"traffic_forecast": forecast, "road_length_km": 10, "construction_cost_total": 8_000_000.0})


# --- what the form holds -------------------------------------------------------------------------

def test_the_form_reaches_the_analysis_as_typed() -> None:
    got = appraisal_inputs(**FORM)
    assert got["road_length_km"] == 12.5
    assert (got["growth_rate"], got["discount_rate"]) == pytest.approx((0.035, 0.12))
    assert got["vehicle_split"]["Cars"] == pytest.approx(0.45)
    assert run_cba(**got)["npv"]


def test_a_typed_zero_growth_stays_zero() -> None:
    assert appraisal_inputs(**FORM | {"growth_rate_pct": 0})["growth_rate"] == 0


@pytest.mark.parametrize("name, label", [
    ("adt", "traffic"), ("growth_rate_pct", "growth rate"), ("total_cost", "construction cost"),
    ("construction_years", "construction period"), ("discount_rate_pct", "discount rate"),
    ("analysis_period", "analysis period"), ("base_year", "base year"), ("road_data", "road length"),
])
def test_an_empty_field_is_asked_for(name: str, label: str) -> None:
    with pytest.raises(ValueError, match=label):
        appraisal_inputs(**FORM | {name: None})


def test_vehicle_shares_left_empty_are_asked_for() -> None:
    with pytest.raises(ValueError, match="vehicle shares"):
        appraisal_inputs(**FORM | {"traffic_pct_values": [None, 0, None, 0]})


def test_the_surveyed_length_is_the_one_appraised() -> None:
    video = {"interventions": {"route_summary": {"total_length_km": 8.2}}}
    assert appraisal_inputs(**FORM | {"video_data": video})["road_length_km"] == 8.2


def test_every_empty_field_is_named_at_once() -> None:
    with pytest.raises(ValueError, match="growth rate.*discount rate"):
        appraisal_inputs(**FORM | {"growth_rate_pct": None, "discount_rate_pct": None})


def test_the_surveyed_length_comes_before_the_database_length() -> None:
    video = {"interventions": {"route_summary": {"total_length_km": 8.2}}}
    assert known_road_length_km({"total_length_km": 12.5}, video) == 8.2
    assert known_road_length_km({"total_length_km": 12.5}, None) == 12.5
    assert known_road_length_km(None, None) is None


# --- equity --------------------------------------------------------------------------------------

@pytest.mark.parametrize("road, facilities, missing", [
    ({}, {"total_count": 4}, "road length"), (None, {"total_count": 4}, "road length"),
    ({"total_length_km": 10}, None, "facilities"), ({"total_length_km": 10}, {}, "facilities"),
])
def test_equity_is_not_scored_without_its_data(road: dict, facilities: dict, missing: str) -> None:
    with pytest.raises(ValueError, match=missing):
        calculate_equity_score(road, facilities)


def test_a_search_that_found_nothing_scores_zero_access() -> None:
    assert calculate_equity_score({"total_length_km": 10}, {"total_count": 0})["facility_access_index"] == 0


def test_a_facility_search_without_a_place_is_refused() -> None:
    with pytest.raises(ValueError, match="bbox"):
        find_facilities({})


# --- roughness and deterioration -----------------------------------------------------------------

def test_the_deterioration_summary_needs_a_road_length() -> None:
    with pytest.raises(TypeError, match="road_length_km"):
        get_deterioration_summary(iri_current=9.0, surface_type="gravel", adt=3000)


def test_a_survey_with_no_assessed_frame_has_no_roughness() -> None:
    assert assess_road([], use_mock=True)["summary"]["average_iri"] is None
