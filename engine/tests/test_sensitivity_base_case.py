"""Sensitivity tests start from the inputs they were given, including condition-based operating costs."""

import pytest

from config.parameters import VOC_RATES
from engine.cba import run_cba
from engine.sensitivity import _apply_change

# Halfway between the two default rate sets, as the app does for a road of moderate roughness.
SURVEYED = {vc: (VOC_RATES["with_project"][vc] + VOC_RATES["without_project"][vc]) / 2
            for vc in VOC_RATES["without_project"]}
PLAIN = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": 8_000_000.0}
WITH_CONDITION = PLAIN | {"voc_without": SURVEYED}


@pytest.mark.parametrize("base", [PLAIN, WITH_CONDITION, WITH_CONDITION | {"construction_years": 3}])
@pytest.mark.parametrize("variable, absolute", [
    ("construction_cost", False), ("traffic_volume", False), ("traffic_growth", True),
    ("voc_savings", False), ("construction_delay", False),
])
def test_no_change_gives_the_base_case(base: dict, variable: str, absolute: bool) -> None:
    changed = run_cba(**_apply_change(base, variable, 0.0, absolute))
    assert changed["yearly_cashflows"] == run_cba(**base)["yearly_cashflows"]


@pytest.mark.parametrize("base", [PLAIN, WITH_CONDITION])
def test_operating_cost_savings_scale_by_the_change(base: dict) -> None:
    def savings(inputs: dict) -> float:
        return sum(c["benefits"]["voc_savings"] for c in run_cba(**inputs)["yearly_cashflows"])
    assert savings(_apply_change(base, "voc_savings", -0.5)) == pytest.approx(0.5 * savings(base), rel=1e-5)


def test_inputs_are_not_changed_in_place() -> None:
    base = PLAIN | {"voc_without": dict(SURVEYED)}
    _apply_change(base, "voc_savings", -0.5)
    assert base["voc_without"] == SURVEYED and "voc_with" not in base
