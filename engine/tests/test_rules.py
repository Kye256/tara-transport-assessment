"""Rules every appraisal must obey, whatever the right answer is, tried on 60 made-up roads."""

import random

import pytest

from config.parameters import ACCIDENT_RATES, SENSITIVITY_VARIABLES, VEHICLE_CLASSES, VOC_RATES, VOT_RATES
from engine.cba import calculate_npv, run_cba
from engine.sensitivity import _apply_change, run_sensitivity_analysis


def _road(seed: int) -> dict:
    rng = random.Random(seed)
    weights = [rng.random() for _ in VEHICLE_CLASSES]
    length = rng.uniform(1, 80)
    return {
        "road_length_km": length,
        "construction_cost_total": length * rng.choice([150_000, 400_000, 800_000, 2_000_000]),
        "base_adt": rng.choice([50, 200, 500, 1500, 5000]),
        "growth_rate": rng.choice([-0.02, 0, 0.02, 0.035, 0.08]),
        "construction_years": rng.randint(1, 6),
        "discount_rate": rng.choice([0.06, 0.10, 0.12, 0.18]),
        "analysis_period": rng.choice([10, 15, 20, 30, 40]),
        "vehicle_split": {vc: w / sum(weights) for vc, w in zip(VEHICLE_CLASSES, weights)},
    }


ROADS = [_road(seed) for seed in range(60)]
ROUNDING = 100  # dollars of slack for the yearly rounding


@pytest.mark.parametrize("road", ROADS)
def test_more_traffic_helps_and_more_cost_hurts(road: dict) -> None:
    npv = run_cba(**road)["npv"]
    assert run_cba(**road | {"base_adt": road["base_adt"] * 1.2})["npv"] > npv
    assert run_cba(**road | {"construction_cost_total": road["construction_cost_total"] * 1.2})["npv"] < npv
    assert run_cba(**road, include_generated_traffic=False)["npv"] < npv


@pytest.mark.parametrize("road", ROADS)
def test_a_road_twice_as_long_at_the_same_cost_per_km_is_worth_twice_as_much(road: dict) -> None:
    once = run_cba(**road)
    twice = run_cba(**road | {"road_length_km": road["road_length_km"] * 2,
                              "construction_cost_total": road["construction_cost_total"] * 2})
    assert twice["npv"] == pytest.approx(2 * once["npv"], abs=ROUNDING)
    assert twice["eirr"] == once["eirr"]


@pytest.mark.parametrize("road", ROADS)
def test_the_indicators_agree_with_each_other(road: dict) -> None:
    result = run_cba(**road)
    flows = [year["net_benefit"] for year in result["yearly_cashflows"]]
    assert result["npv"] == pytest.approx(calculate_npv(flows, road["discount_rate"]), abs=1)
    assert result["npv"] == pytest.approx(result["pv_benefits"] - result["pv_costs"], abs=ROUNDING)
    if result["pv_costs"] > 0 and abs(result["bcr"] - 1) > 0.01:
        assert (result["bcr"] > 1) == (result["npv"] > 0)
    if result["eirr"] is not None:
        below, above = (calculate_npv(flows, result["eirr"] + step) for step in (-0.0002, 0.0002))
        assert below > 0 > above


@pytest.mark.parametrize("road", ROADS)
def test_no_saving_for_users_gives_no_user_benefit(road: dict) -> None:
    result = run_cba(**road, voc_without=VOC_RATES["with_project"], vot_without=VOT_RATES["with_project"],
                     accident_without=ACCIDENT_RATES["with_project"])
    assert all(y["benefits"]["total"] == y["benefits"]["residual_value"] for y in result["yearly_cashflows"])


@pytest.mark.parametrize("road", ROADS[:12])
def test_sensitivity_runs_every_test_and_switching_values_bring_npv_to_zero(road: dict) -> None:
    results = run_sensitivity_analysis(road)
    for name, settings in SENSITIVITY_VARIABLES.items():
        assert len(results["single_variable"][name]) == len(settings.get("test_range") or settings["test_values"])
    for name, value in results["switching_values"].items():
        if name == "construction_delay":
            continue  # delays are whole years, so they rarely land on zero
        step = 0.0002 if name != "traffic_growth" else 0.0001
        either_side = [run_cba(**_apply_change(road, name, value + s, name == "traffic_growth"))["npv"]
                       for s in (-step, step)]
        assert min(either_side) <= 1000 and max(either_side) >= -1000
