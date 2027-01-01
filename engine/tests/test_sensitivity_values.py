"""Each sensitivity figure is the appraisal run again with that one thing changed, and nothing is left out in silence."""

import pytest

from config.parameters import SENSITIVITY_VARIABLES, VOC_RATES
from engine.cba import run_cba
from engine.sensitivity import build_scenario, find_switching_value, run_sensitivity_analysis
from output.charts import format_switching_value

BASE = {"road_length_km": 10, "construction_cost_total": 8_000_000, "base_adt": 1500, "growth_rate": 0.035,
        "construction_years": 3, "discount_rate": 0.11, "analysis_period": 20}


def without_savings(share: float) -> dict:
    """Operating costs with the project when that share of the saving is lost."""
    without, with_ = VOC_RATES["without_project"], VOC_RATES["with_project"]
    return {vc: without[vc] - (1 - share) * (without[vc] - with_[vc]) for vc in without}


CHANGED = {
    "construction_cost": lambda c: {"construction_cost_total": 8_000_000 * (1 + c)},
    "traffic_volume": lambda c: {"base_adt": 1500 * (1 + c)},
    "traffic_growth": lambda c: {"growth_rate": 0.035 + c},
    "voc_savings": lambda c: {"voc_with": without_savings(-c)},
    "discount_rate": lambda v: {"discount_rate": v},
    "construction_delay": lambda v: {"construction_years": 3 + v,
                                     "construction_phasing": {y: 1 / (3 + v) for y in range(1, 4 + v)}},
}


@pytest.fixture
def analysis() -> dict:
    return run_sensitivity_analysis(BASE)


@pytest.mark.parametrize("variable", SENSITIVITY_VARIABLES)
def test_every_change_is_the_appraisal_run_again(analysis: dict, variable: str) -> None:
    setting = SENSITIVITY_VARIABLES[variable]
    tried = setting.get("test_range") or setting["test_values"]
    rows = analysis["single_variable"][variable]
    assert [row.get("change", row.get("value")) for row in rows] == tried
    for row, amount in zip(rows, tried):
        again = run_cba(**BASE | CHANGED[variable](amount))
        assert row["npv"] == pytest.approx(again["npv"], abs=2)
        assert (row["eirr"], row["bcr"]) == (pytest.approx(again["eirr"], abs=2e-4), pytest.approx(again["bcr"], abs=0.011))
        if "test_range" in setting:
            growth = variable == "traffic_growth"
            assert row["change_absolute"] == (amount if growth else None)
            assert row["change_pct"] == (None if growth else round(amount * 100, 1))


@pytest.mark.parametrize("scenario, change", [
    ("optimistic", {"construction_cost_total": 6_800_000, "base_adt": 1725, "growth_rate": 0.045}),
    ("pessimistic", {"construction_cost_total": 9_600_000, "base_adt": 1275, "growth_rate": 0.025}),
    ("worst_case", {"construction_cost_total": 10_400_000, "base_adt": 1050, "growth_rate": 0.02, "construction_years": 5}),
])
def test_scenarios(analysis: dict, scenario: str, change: dict) -> None:
    again, found = run_cba(**BASE | change), analysis["scenarios"][scenario]
    assert found["npv"] == pytest.approx(again["npv"], abs=2)
    assert (found["eirr"], found["bcr"]) == (pytest.approx(again["eirr"], abs=2e-4), pytest.approx(again["bcr"], abs=0.011))
    assert found["viable"] is (again["npv"] > 0)
    before = dict(BASE)
    build_scenario(BASE, scenario)
    assert before == BASE


@pytest.mark.parametrize("variable", ["construction_cost", "traffic_volume", "voc_savings"])
def test_a_switching_value_brings_npv_to_zero(analysis: dict, variable: str) -> None:
    value = analysis["switching_values"][variable]
    assert (value > 0) is (variable == "construction_cost")
    assert abs(run_cba(**BASE | CHANGED[variable](value))["npv"]) < 3_000


FAST = {"road_length_km": 10, "construction_cost_total": 4_000_000, "base_adt": 380, "growth_rate": 0.08}


def test_growth_can_fall_all_the_way_to_none() -> None:
    """The search stopped at 3.5 points, so a fast-growing road was said to have no switching value."""
    fall = run_sensitivity_analysis(FAST)["switching_values"]["traffic_growth"]
    assert -0.08 < fall < -0.035
    assert abs(run_cba(**FAST | {"growth_rate": 0.08 + fall})["npv"]) < 3_000


SLOW = {"road_length_km": 10, "construction_cost_total": 4_000_000, "base_adt": 600, "growth_rate": 0.0}


def test_a_delay_is_counted_in_whole_years() -> None:
    """It was reported as a percentage, such as +200%."""
    adt = next(a for a in range(400, 1200, 5) if 0 < run_cba(**SLOW | {"base_adt": a})["npv"] < 60_000)
    years = run_sensitivity_analysis(SLOW | {"base_adt": adt})["switching_values"]["construction_delay"]
    assert isinstance(years, int) and 1 <= years <= 5
    npv = [run_cba(**SLOW | {"base_adt": adt, "construction_years": 3 + y,
                            "construction_phasing": {n: 1 / (3 + y) for n in range(1, 4 + y)}})["npv"] for y in (years - 1, years)]
    assert npv[1] <= 0 and (years == 1 or npv[0] > 0)


@pytest.mark.parametrize("variable, value, words", [
    ("construction_delay", 1, "+1 year"), ("construction_delay", 2, "+2 years"),
    ("traffic_growth", -0.0167, "-1.7 percentage points"), ("construction_cost", 0.2148, "+21%"),
])
def test_switching_values_read_in_their_own_unit(variable: str, value: float, words: str) -> None:
    assert format_switching_value(variable, value) == words


def test_no_switching_value_where_there_is_none() -> None:
    losing = BASE | {"base_adt": 100}
    assert run_sensitivity_analysis(losing)["switching_values"] == {}
    assert find_switching_value("discount_rate", BASE, 1.0) is None
    assert find_switching_value("traffic_growth", BASE | {"growth_rate": -0.01}, 1.0) is None


def test_the_summary_follows_the_tests(analysis: dict) -> None:
    swings = {v: max(r["npv"] for r in rows) - min(r["npv"] for r in rows) for v, rows in analysis["single_variable"].items()}
    summary = analysis["summary"]
    assert summary["most_sensitive_variable"] == max(swings, key=swings.get)
    assert not summary["viable_under_all_scenarios"] and summary["risk_assessment"].startswith("MODERATE/HIGH RISK")
    strong = run_sensitivity_analysis(BASE | {"base_adt": 6000}, ["traffic_volume"])
    assert list(strong["single_variable"]) == ["traffic_volume"]
    assert strong["summary"]["viable_under_all_scenarios"] and strong["summary"]["risk_assessment"].startswith("LOW RISK")
    assert strong["summary"]["most_sensitive_switching_value"] == strong["switching_values"].get("traffic_volume")
    weak = run_sensitivity_analysis(BASE | {"base_adt": 100})["summary"]
    assert weak["risk_assessment"].startswith("NOT VIABLE")
    base = run_cba(**BASE)
    assert analysis["base_case"] == {"npv": base["npv"], "eirr": base["eirr"], "bcr": base["bcr"]}


def test_a_test_that_cannot_run_is_not_left_out_in_silence() -> None:
    with pytest.raises(ValueError, match="growth_rate"):
        run_sensitivity_analysis(BASE | {"growth_rate": -0.985})
    with pytest.raises(ValueError, match="rainfall"):
        run_sensitivity_analysis(BASE, ["rainfall"])


def test_tests_start_from_every_figure_of_the_base_case() -> None:
    """Rates and a period given for this road are kept, and its own inputs are not altered."""
    given = {vc: rate * 0.9 for vc, rate in VOC_RATES["with_project"].items()}
    base = BASE | {"construction_years": 2, "voc_with": given, "traffic_forecast": None}
    before = {**base, "voc_with": dict(given)}
    found = run_sensitivity_analysis(base, ["voc_savings", "construction_delay"])
    assert base == before
    without = VOC_RATES["without_project"]
    lost = {vc: without[vc] - 0.7 * (without[vc] - given[vc]) for vc in without}
    assert found["single_variable"]["voc_savings"][0]["npv"] == pytest.approx(run_cba(**base | {"voc_with": lost})["npv"], abs=2)
    later = run_cba(**base | {"construction_years": 3, "construction_phasing": {1: 1 / 3, 2: 1 / 3, 3: 1 / 3}})
    assert found["single_variable"]["construction_delay"][0]["npv"] == pytest.approx(later["npv"], abs=2)
