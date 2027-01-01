"""What would be spent on the old road if nothing is built: a person's figure, never an assumed big repair."""

import pytest

from agent.tools import execute_tool
from engine.cba import run_cba
from engine.inputs import appraisal_inputs, describe_old_road_upkeep
from engine.sensitivity import run_sensitivity_analysis
from engine.tests.test_missing_inputs import FORM
from output.report import generate_report_markdown

BASE = {"road_length_km": 10, "construction_cost_total": 4_000_000, "base_adt": 300, "growth_rate": 0.035,
        "construction_years": 3, "discount_rate": 0.12, "analysis_period": 20, "base_year": 2026}
ROUTINE = {"routine_annual": 2560}


def npv(**upkeep: float) -> float:
    return run_cba(**BASE, maintenance_without=ROUTINE | upkeep)["npv"]


def test_no_big_repair_is_assumed() -> None:
    assert run_cba(**BASE)["npv"] == npv()
    assert npv() == pytest.approx(-930_000, abs=10_000)  # was +$0.44M with $600,000/km every 10 years
    nobody = run_cba(**BASE | {"base_adt": 0, "construction_cost_total": 1_500_000})
    assert nobody["npv"] < 0 and not nobody["summary"]["economically_viable"]


@pytest.mark.parametrize("repair, years", [
    ({"repair_year": 2026}, [0]), ({"repair_year": 2027}, [1]), ({"repair_year": 2039}, [13]), ({"repair_year": 2048}, [22]),
    ({"repair_year": 2030, "repair_every_years": 5}, [4, 9, 14, 19]),
    ({"repair_year": 2030, "repair_every_years": 30}, [4]),
])
def test_a_repair_is_saved_in_its_own_years(repair: dict, years: list[int]) -> None:
    saved = sum(600_000 * 10 / 1.12 ** year for year in years)
    assert npv(repair_per_km=600_000, **repair) - npv() == pytest.approx(saved, abs=5)


@pytest.mark.parametrize("upkeep, named", [
    ({"repair_per_km": 600_000}, "repair_year"), ({"repair_per_km": 600_000, "repair_year": 2025}, "2026 to 2048"),
    ({"repair_per_km": 600_000, "repair_year": 2049}, "2026 to 2048"), ({"repair_year": 2030}, "repair_per_km"),
    ({"repair_every_years": 5}, "repair_per_km"), ({"repair_per_km": -1, "repair_year": 2030}, "repair_per_km"),
    ({"repair_per_km": 1, "repair_year": 2030.5}, "repair_year"),
    ({"repair_per_km": 1, "repair_year": 2030, "repair_every_years": 0}, "repair_every_years"),
    ({"routine_annual": None}, "routine_annual"), ({"major_periodic": 600_000}, "major_periodic"),
])
def test_an_unclear_repair_is_refused(upkeep: dict, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        npv(**upkeep)


def test_a_construction_delay_leaves_the_repair_in_its_year() -> None:
    upkeep = ROUTINE | {"repair_per_km": 100_000, "repair_year": 2030}
    delayed = run_cba(**BASE | {"construction_years": 5}, maintenance_without=upkeep)
    plain = run_cba(**BASE | {"construction_years": 5})
    changed = [a["calendar_year"] for a, b in zip(delayed["yearly_cashflows"], plain["yearly_cashflows"])
               if a["costs"] != b["costs"]]
    assert changed == [2030]
    tests = run_sensitivity_analysis(BASE | {"maintenance_without": upkeep})
    assert tests["base_case"]["npv"] == npv(repair_per_km=100_000, repair_year=2030)
    assert all("error" not in s for s in tests["scenarios"].values())


def test_the_form_passes_the_repair_on() -> None:
    got = appraisal_inputs(**FORM | {"repair_per_km": 50_000, "repair_year": 2030, "repair_every_years": 5})
    assert got["maintenance_without"] == {"routine_annual": 2560, "repair_per_km": 50_000, "repair_year": 2030,
                                          "repair_every_years": 5}
    assert appraisal_inputs(**FORM)["maintenance_without"] == ROUTINE
    assert appraisal_inputs(**FORM | {"repair_per_km": 0, "repair_year": None})["maintenance_without"]["routine_annual"] == 2560


@pytest.mark.parametrize("change, label", [
    ({"old_road_routine": None}, "routine upkeep"), ({"repair_per_km": 50_000}, "year of the big repair"),
    ({"repair_year": 2030}, "cost of the big repair"), ({"repair_every_years": 5}, "cost of the big repair"),
])
def test_half_a_repair_is_asked_for(change: dict, label: str) -> None:
    with pytest.raises(ValueError, match=label):
        appraisal_inputs(**FORM | change)


@pytest.mark.parametrize("upkeep, words", [
    (ROUTINE, "$2,560 per km a year, and no big repair"),
    (ROUTINE | {"repair_per_km": 50_000, "repair_year": 2030}, "and a big repair of $50,000 per km in 2030"),
    (ROUTINE | {"repair_per_km": 50_000, "repair_year": 2030, "repair_every_years": 5}, "in 2030 and every 5 years after"),
])
def test_the_report_says_what_was_counted(upkeep: dict, words: str) -> None:
    result = run_cba(**BASE, maintenance_without=upkeep)
    assert words in describe_old_road_upkeep(result["old_road_upkeep"])
    assert words in generate_report_markdown(cba_results=result)


def test_the_chat_passes_the_repair_on_and_says_when_it_was_not_given() -> None:
    road = {"road_length_km": 10, "construction_cost_total": 4_000_000, "base_adt": 300, "growth_rate": 0.035,
            "finished_surface": "sealed"}
    repair = {"old_road_repair_per_km": 600_000, "old_road_repair_year": 2030}
    for tool in ("run_cba", "run_sensitivity"):
        assert "no big repair" in execute_tool(tool, road)["summary"]
        assert "big repair" not in execute_tool(tool, road | repair)["summary"].split("assumed")[1]
    plain, with_repair = (execute_tool("run_cba", r)["_full_result"] for r in (road, road | repair))
    assert with_repair["npv"] > plain["npv"]
    sensitivity = execute_tool("run_sensitivity", road | repair)["result"]
    assert sensitivity["base_case"]["npv"] == with_repair["npv"]
