"""Whether the finished road is sealed or gravel is asked for, and its costs, savings and roughness follow the answer."""

import pytest

from agent.prompts import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS, execute_tool
from config.parameters import ROAD_CAPACITY, VEHICLE_CLASSES, VOC_RATES, VOT_RATES
from engine.cba import run_cba
from engine.deterioration import generate_narrative, get_deterioration_summary
from engine.inputs import appraisal_inputs, describe_new_road
from engine.sensitivity import run_sensitivity_analysis
from engine.tests.test_missing_inputs import FORM
from engine.traffic import describe_congestion
from output.report import generate_report_markdown

QUIET = FORM | {"adt": 500, "total_cost": 4_000_000, "iri": 14.0}
GRAVEL = {"finished_surface": "gravel", "gravel_iri": 7.0, "gravel_routine": 1500,
          "regravel_per_km": 20_000, "regravel_every_years": 5}


def appraise(**changes: object) -> dict:
    return run_cba(**appraisal_inputs(**QUIET | changes))


def test_the_surface_is_asked_for() -> None:
    with pytest.raises(ValueError, match="finished road's surface"):
        appraisal_inputs(**QUIET | {"finished_surface": None})
    with pytest.raises(ValueError, match="finished_surface"):
        appraisal_inputs(**QUIET | {"finished_surface": "cobbles"})


@pytest.mark.parametrize("field, named", [
    ("gravel_iri", "roughness"), ("gravel_routine", "routine upkeep"), ("regravel_per_km", "cost of regravelling"),
    ("regravel_every_years", "years between regravelling"),
])
def test_a_gravel_road_needs_its_own_figures(field: str, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        appraisal_inputs(**QUIET | GRAVEL | {field: None})


def test_a_sealed_road_is_appraised_as_before() -> None:
    inputs = appraisal_inputs(**QUIET)
    surface = inputs.pop("new_road_surface")
    assert surface == "sealed" and run_cba(**inputs)["npv"] == appraise()["npv"]


def test_gravel_saves_road_users_part_of_what_a_sealed_road_does() -> None:
    sealed, gravel = (appraise(**kind)["yearly_cashflows"][3]["benefits"] for kind in ({}, GRAVEL))
    for name in ("voc_savings", "vot_savings"):  # IRI 14 to 7 is 7 of the 10 points between rough and smooth
        assert gravel[name] == pytest.approx(0.7 * sealed[name], rel=1e-4)
    assert gravel["accident_savings"] == 0
    assert gravel["generated_traffic"] < 0.7 * sealed["generated_traffic"]


def test_gravel_no_smoother_than_today_saves_nobody_anything() -> None:
    benefits = appraise(**GRAVEL | {"iri": 7.0})["yearly_cashflows"][3]["benefits"]
    assert {benefits[n] for n in ("voc_savings", "vot_savings", "accident_savings", "generated_traffic")} == {0}


def test_a_rougher_road_brings_no_new_trips() -> None:
    result = appraise(**GRAVEL | {"iri": 5.0})
    assert result["yearly_cashflows"][3]["benefits"]["voc_savings"] < 0
    assert all(year["generated_adt"] == 0 for year in result["traffic_forecast"]["yearly"])


def test_gravel_upkeep_is_what_the_person_entered() -> None:
    costs = [year["costs"]["net_maintenance"] for year in appraise(**GRAVEL)["yearly_cashflows"]]
    length = FORM["road_data"]["total_length_km"]
    yearly = (1500 - FORM["old_road_routine"]) * length
    assert costs[4] == pytest.approx(yearly, abs=1)
    assert max(costs) == pytest.approx(yearly + 20_000 * length, abs=1)
    assert appraise(**GRAVEL)["traffic_forecast"]["capacity"] == ROAD_CAPACITY["two_lane_gravel"]


def test_run_cba_refuses_a_gravel_road_with_sealed_road_figures() -> None:
    inputs = appraisal_inputs(**QUIET | GRAVEL)
    for name in ("voc_with", "vot_with", "accident_with", "maintenance_with", "new_road_iri"):
        with pytest.raises(ValueError, match=name):
            run_cba(**{key: value for key, value in inputs.items() if key != name})
    with pytest.raises(ValueError, match="new_road_surface"):
        run_cba(**inputs | {"new_road_surface": "cobbles"})


def test_sensitivity_keeps_the_gravel_road() -> None:
    found = run_sensitivity_analysis(appraisal_inputs(**QUIET | GRAVEL), ["voc_savings"])
    assert found["base_case"]["npv"] == appraise(**GRAVEL)["npv"]
    below, above = found["single_variable"]["voc_savings"][0]["npv"], found["single_variable"]["voc_savings"][-1]["npv"]
    assert below < found["base_case"]["npv"] < above


@pytest.mark.parametrize("today", ["gravel", "earth", "paved_fair"])
def test_the_roughness_forecast_follows_the_finished_surface(today: str) -> None:
    def forecast(result: dict) -> dict:
        return get_deterioration_summary(12.0, today, 500, 23, 3, road_length_km=10, new_road=result["new_road"])
    sealed, gravel = forecast(appraise()), forecast(appraise(**GRAVEL))
    assert sealed["post_construction_iri"] == 3.0 and sealed["iri_with_project_end"] < 5
    assert 6 < gravel["post_construction_iri"] < 7.0
    assert gravel["iri_with_project_mean"] == pytest.approx(7.0, abs=0.1)  # the roughness the costs used


def test_a_sealed_road_is_not_forecast_rougher_than_today() -> None:
    summary = get_deterioration_summary(2.0, "paved_fair", 500, 20, 3, road_length_km=10, new_road=appraise()["new_road"])
    assert summary["post_construction_iri"] == 2.0


def test_the_words_do_not_call_a_rougher_road_a_saving() -> None:
    summary = get_deterioration_summary(4.0, "paved_fair", 100, 10, 3, road_length_km=10,
                                        new_road=appraise(**GRAVEL | {"gravel_iri": 12.0})["new_road"])
    assert summary["iri_saving_end"] < 0
    assert "saving" not in generate_narrative(summary) and "rougher" in generate_narrative(summary)


def test_a_full_gravel_road_may_need_sealing() -> None:
    full = appraise(**GRAVEL | {"adt": 2900})["traffic_forecast"]
    assert "check a wider or sealed road." in describe_congestion(full)


def test_the_report_says_which_road_was_appraised() -> None:
    sealed, gravel = appraise(), appraise(**GRAVEL)
    assert "Finished road: sealed" in generate_report_markdown(cba_results=sealed)
    said = describe_new_road(gravel["new_road"])
    for part in ("gravel", "IRI of 7", "$1,500", "$20,000", "every 5 years", "No saving in accidents"):
        assert part in said
    assert said in generate_report_markdown(cba_results=gravel)


ROAD = {"road_length_km": 10, "construction_cost_total": 4e6, "base_adt": 500, "growth_rate": 0.035}
CHAT_GRAVEL = {"finished_surface": "gravel", "gravel_iri": 7, "gravel_routine_per_km_year": 1500,
               "regravel_per_km": 20_000, "regravel_every_years": 5}


@pytest.mark.parametrize("tool", ["run_cba", "run_sensitivity"])
def test_the_chat_asks_too(tool: str) -> None:
    schema = next(t for t in TOOL_DEFINITIONS if t["name"] == tool)["input_schema"]
    assert "finished_surface" in schema["required"] and set(CHAT_GRAVEL) <= set(schema["properties"])
    assert "finished road's surface" in execute_tool(tool, ROAD)["error"]
    assert "roughness" in execute_tool(tool, ROAD | {"finished_surface": "gravel"})["error"]
    assert "Finished road: gravel" in execute_tool(tool, ROAD | CHAT_GRAVEL)["summary"]
    assert "sealed or gravel" in SYSTEM_PROMPT


def test_a_gravel_road_is_not_given_a_sealed_roads_capacity() -> None:
    assert appraise(**GRAVEL | {"road_type": "dual_carriageway"})["traffic_forecast"]["capacity"] == 3000
    assert "cannot be appraised" in execute_tool("run_cba", ROAD | CHAT_GRAVEL | {"road_type": "dual_carriageway"})["error"]
    assert "which carry 3,000" in execute_tool("run_cba", ROAD | CHAT_GRAVEL)["summary"]
    with pytest.raises(ValueError, match="road_type"):
        run_cba(**appraisal_inputs(**QUIET | GRAVEL) | {"road_type": "two_lane_paved"})


def test_the_chat_and_the_form_agree() -> None:
    chat = execute_tool("run_cba", ROAD | CHAT_GRAVEL | {"discount_rate": 0.12})["_full_result"]
    form = appraise(**GRAVEL | {"road_data": {"total_length_km": 10}, "growth_rate_pct": 3.5, "discount_rate_pct": 12,
                                "traffic_pct_values": [45, 25, 20, 10]})
    assert chat["npv"] == form["npv"]


def test_rates_at_the_ends_are_the_standard_ones() -> None:
    inputs = appraisal_inputs(**QUIET | GRAVEL | {"gravel_iri": 14.0})
    for vc in VEHICLE_CLASSES:
        assert inputs["voc_with"][vc] == pytest.approx(VOC_RATES["without_project"][vc])
        assert inputs["vot_with"][vc] == pytest.approx(VOT_RATES["without_project"][vc])
