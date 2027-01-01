"""The traffic forecast by hand, each benefit by itself, and the words that go with the figures."""

import pytest

from config.parameters import ACCIDENT_RATES, VEHICLE_CLASSES, VOC_RATES, VOT_RATES
from engine.cba import _get_recommendation, calculate_eirr, calculate_npv, financial_to_economic, run_cba
from engine.traffic import calculate_generalised_cost_change, describe_congestion, forecast_traffic

SPLIT = {"Cars": 0.5, "Buses_LGV": 0.2, "HGV": 0.2, "Semi_Trailers": 0.1}


def test_a_forecast_worked_out_by_hand() -> None:
    f = forecast_traffic(1000, 0.10, 2, 1, road_length_km=10, vehicle_split=SPLIT, generated_traffic_pct=0.2, base_year=2030)
    building, first, second = f["yearly"]
    assert (building["calendar_year"], building["normal_adt"], building["generated_adt"], building["operation_year"]) == (2030, 1000, 0, None)
    assert building["is_construction"] and not first["is_construction"]
    assert (first["normal_adt"], first["generated_adt"], first["total_adt"]) == (1100, 220, 1320)
    assert (second["year_index"], second["operation_year"], second["total_adt"]) == (2, 1, 1452)
    assert first["total_annual_vkm"] == 1320 * 10 * 365
    assert first["by_class"]["Cars"] == {"adt": 660, "annual_vkm": 660 * 3650}
    assert sum(c["annual_vkm"] for c in first["by_class"].values()) == first["total_annual_vkm"]
    assert f["summary"] == {"base_year_adt": 1000, "final_year_adt": 1452, "total_vkm_over_period": (1000 + 1320 + 1452) * 3650,
                            "years_with_capacity_issues": 0}
    assert (f["vehicle_split"], f["road_length_km"], f["analysis_period"], f["construction_years"]) == (SPLIT, 10, 2, 1)


def test_no_growth_rate_is_assumed() -> None:
    with pytest.raises(ValueError, match="growth_rate"):
        forecast_traffic(1000, None, road_length_km=1)
    with pytest.raises(ValueError, match="growth_rate"):
        run_cba(base_adt=1000, road_length_km=1, construction_cost_total=1e6)


def test_generated_traffic_is_half_the_fall_in_user_cost() -> None:
    def total(rates: dict, option: str) -> float:
        return sum(rates[option].values())
    before = total(VOC_RATES, "without_project") + total(VOT_RATES, "without_project")
    fall = (total(VOC_RATES, "with_project") + total(VOT_RATES, "with_project") - before) / before
    f = forecast_traffic(1000, 0.0, road_length_km=1)
    assert f["generated_traffic_cost_change"] == pytest.approx(fall, abs=5e-5)
    assert f["yearly"][-1]["generated_adt"] == pytest.approx(-fall * 0.5 * 1000, abs=0.05)
    nothing = dict.fromkeys(VEHICLE_CLASSES, 0)
    assert calculate_generalised_cost_change(nothing, nothing, nothing, nothing) == 0


def test_crowding_is_reported_from_80_percent_of_capacity() -> None:
    f = forecast_traffic(6100, 0.10, 3, 1, road_length_km=1, generated_traffic_pct=0.0)
    assert [(w["year"], w["adt"], w["vc_ratio"], w["warning"]) for w in f["capacity_warnings"]] == [
        (2027, 6710, 0.84, "approaching capacity"), (2028, 7381, 0.92, "approaching capacity"), (2029, 8119, 1.01, "congested")]
    assert [y["vc_ratio"] for y in f["yearly"]] == [0.76, 0.84, 0.92, 1.01]
    assert f["capacity"] == 8000 and f["summary"]["years_with_capacity_issues"] == 3
    gravel = forecast_traffic(6000, 0.0, road_length_km=1, road_type="two_lane_gravel")
    assert gravel["capacity"] == 3000 and gravel["capacity_warnings"][0]["warning"] == "congested"
    assert forecast_traffic(6400, 0.0, road_length_km=1, generated_traffic_pct=0.0)["capacity_warnings"] == []


def test_an_unknown_road_type_has_no_assumed_capacity() -> None:
    with pytest.raises(ValueError, match="road_type.*two_lane_paved"):
        forecast_traffic(1000, 0.0, road_length_km=1, road_type="footpath")


def test_each_benefit_is_its_own_saving_times_the_traffic() -> None:
    result = run_cba(road_length_km=10, construction_cost_total=1_000_000, base_adt=1000, growth_rate=0.0, construction_years=1,
                     analysis_period=2, vehicle_split=SPLIT, maintenance_without={"routine_annual": 1000},
                     maintenance_with={"routine_annual": 3000, "periodic": 50_000, "periodic_frequency_years": 1})
    vkm = 1000 * 10 * 365
    saving = {name: vkm * sum(SPLIT[vc] * (rates["without_project"][vc] - rates["with_project"][vc]) for vc in SPLIT)
              for name, rates in (("voc_savings", VOC_RATES), ("vot_savings", VOT_RATES), ("accident_savings", ACCIDENT_RATES))}
    building, first, last = result["yearly_cashflows"]
    economic = financial_to_economic(1_000_000)
    for name, value in saving.items():
        assert building["benefits"][name] == 0 and first["benefits"][name] == pytest.approx(value, abs=1)
    generated = result["traffic_forecast"]["yearly"][1]["generated_adt"] / 1000 * sum(saving.values()) / 2
    assert first["benefits"]["generated_traffic"] == pytest.approx(generated, abs=1)
    assert first["benefits"]["total"] == pytest.approx(sum(saving.values()) + generated, abs=2)
    assert (first["benefits"]["residual_value"], last["benefits"]["residual_value"]) == (0, pytest.approx(0.75 * economic, abs=1))
    assert building["costs"] == {"construction": pytest.approx(economic, abs=1), "net_maintenance": -10_000,
                                 "total": pytest.approx(economic - 10_000, abs=1)}
    assert (first["costs"]["net_maintenance"], last["costs"]["net_maintenance"]) == (20_000, 520_000)
    for year in result["yearly_cashflows"]:
        assert year["net_benefit"] == pytest.approx(year["benefits"]["total"] - year["costs"]["total"], abs=1)
    assert [y["is_construction"] for y in result["yearly_cashflows"]] == [True, False, False]
    assert result["economic_construction_cost"] == pytest.approx(economic, abs=1)
    assert result["npv_per_km"] == pytest.approx(result["npv"] / 10, abs=1)
    s = result["summary"]
    assert (s["npv_usd"], s["bcr"], s["npv_per_km_usd"]) == (result["npv"], result["bcr"], result["npv_per_km"])
    assert (s["eirr_pct"], s["fyrr_pct"]) == (pytest.approx(result["eirr"] * 100, abs=0.06), pytest.approx(result["fyrr"] * 100, abs=0.06))
    assert s["economically_viable"] and "VIABLE" in s["recommendation"]
    flows = [y["net_benefit"] for y in result["yearly_cashflows"]]
    assert calculate_npv(flows, result["eirr"]) == pytest.approx(0, abs=100)


def test_present_values_add_up_with_a_class_that_is_absent() -> None:
    cars = {"road_length_km": 2, "construction_cost_total": 500_000, "base_adt": 800, "growth_rate": 0.02,
            "vehicle_split": {"Cars": 1.0}, "discount_rate": 0.10, "analysis_period": 10}
    result = run_cba(**cars)
    zeros = run_cba(**cars | {"vehicle_split": {"Cars": 1.0, "Buses_LGV": 0, "HGV": 0, "Semi_Trailers": 0}})
    assert result["yearly_cashflows"] == zeros["yearly_cashflows"]
    assert result["traffic_forecast"]["yearly"][0]["by_class"]["HGV"] == {"adt": 0, "annual_vkm": 0}
    for name, side in (("pv_benefits", "benefits"), ("pv_costs", "costs")):
        by_hand = sum(y[side]["total"] / 1.10 ** n for n, y in enumerate(result["yearly_cashflows"]))
        assert result[name] == pytest.approx(by_hand, abs=1)
    assert result["npv"] == pytest.approx(result["pv_benefits"] - result["pv_costs"], abs=2)
    assert result["bcr"] == pytest.approx(result["pv_benefits"] / result["pv_costs"], abs=0.006)
    assert result["fyrr"] == pytest.approx(result["yearly_cashflows"][3]["net_benefit"] / result["economic_construction_cost"], abs=1e-4)


@pytest.mark.parametrize("upkeep, named", [
    ({"periodic": 1, "periodic_frequency_years": 10}, "routine_annual"), ({"routine_annual": 1, "periodic_frequency_years": 10}, "periodic"),
    ({"routine_annual": 1, "periodic": 1}, "periodic_frequency_years"), ({"routine_annual": -1, "periodic": 1, "periodic_frequency_years": 10}, "routine_annual"),
])
def test_half_given_upkeep_of_the_new_road_is_refused(upkeep: dict, named: str) -> None:
    with pytest.raises(ValueError, match=rf"maintenance_with\[{named}\]"):
        run_cba(road_length_km=1, construction_cost_total=1e6, base_adt=100, growth_rate=0.0, maintenance_with=upkeep)


@pytest.mark.parametrize("flows, rate", [([-100, 110], 0.10), ([-100, 0, 121], 0.10), ([-100, 450], 3.5), ([-100, 50], None),
                                         ([100, 100], None), ([-100, 900], None)])
def test_rates_of_return_known_by_hand(flows: list[float], rate: float | None) -> None:
    assert calculate_eirr(flows) == (None if rate is None else pytest.approx(rate, abs=1e-5))


@pytest.mark.parametrize("npv, eirr, bcr, words", [
    (-1, 0.05, 0.9, "NOT VIABLE: NPV"), (0, 0.11, 1.0, "NOT VIABLE: NPV"), (1, 0.10, 1.2, "MARGINAL"),
    (1, 0.2, 0.9, "NOT VIABLE: BCR"), (1, 0.2, 1.0, "VIABLE: Positive returns but modest"), (1, 0.11, 1.49, "VIABLE: Positive"),
    (1, 0.2, 1.5, "VIABLE: Good"), (1, 0.2, 1.99, "VIABLE: Good"), (1, 0.2, 2.0, "HIGHLY VIABLE"), (1, None, 2.5, "HIGHLY VIABLE"),
])
def test_the_words_for_each_result(npv: float, eirr: float | None, bcr: float, words: str) -> None:
    assert _get_recommendation(npv, eirr, bcr, 0.11).startswith(words)


ROAD = {"road_length_km": 10, "construction_cost_total": 1_000_000, "base_adt": 1000, "growth_rate": 0.02}


@pytest.mark.parametrize("change, named", [
    ({"residual_value_factor": -0.1}, "residual_value_factor"), ({"road_length_km": -1}, "road_length_km"),
    ({"voc_with": dict.fromkeys(VEHICLE_CLASSES, -0.1)}, "voc_with"), ({"maintenance_without": {"routine_annual": -1}}, "routine_annual"),
])
def test_a_value_below_zero_is_refused(change: dict, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        run_cba(**ROAD | change)


@pytest.mark.parametrize("change, named", [
    ({"road_length_km": 0}, "road_length_km"), ({"construction_years": 0}, "construction_years"), ({"analysis_period": 0}, "analysis_period"),
])
def test_the_forecast_refuses_it_too(change: dict, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        forecast_traffic(**{"base_adt": 1000, "growth_rate": 0.0, "road_length_km": 1} | change)


def test_a_supplied_forecast_is_checked_for_traffic_below_zero() -> None:
    forecast = forecast_traffic(1000, 0.0, road_length_km=10)
    forecast["yearly"][4]["normal_adt"] = -5
    with pytest.raises(ValueError, match="2030 normal_adt"):
        run_cba(road_length_km=10, construction_cost_total=1e6, traffic_forecast=forecast)


def test_years_are_counted_from_the_base_year() -> None:
    assert [y["calendar_year"] for y in run_cba(**ROAD, base_year=2031)["yearly_cashflows"]][::22] == [2031, 2053]


def test_a_year_without_spending_is_allowed() -> None:
    spread = run_cba(**ROAD, construction_years=3, construction_phasing={1: 0.5, 2: 0.0, 3: 0.5})
    assert [y["costs"]["construction"] > 0 for y in spread["yearly_cashflows"][:3]] == [True, False, True]


def test_the_verdict_agrees_with_the_words_when_the_return_is_below_the_rate() -> None:
    assert run_cba(**ROAD)["summary"]["recommendation"] == _get_recommendation(
        *(run_cba(**ROAD)[k] for k in ("npv", "eirr", "bcr", "discount_rate")))


def test_congestion_names_the_year_and_the_peak():
    forecast = forecast_traffic(base_adt=6000, growth_rate=0.035, road_length_km=10, base_year=2026)
    first = next(y for y in forecast["yearly"] if y["total_adt"] > 8000)
    said = describe_congestion(forecast)
    assert f"8,000 vehicles a day in {first['calendar_year']}" in said
    assert f"{forecast['yearly'][-1]['vc_ratio']:.1f} times" in said


def test_a_road_nearing_capacity_is_not_called_full():
    forecast = forecast_traffic(base_adt=7000, growth_rate=0.0, road_length_km=10, generated_traffic_pct=0.0)
    assert "88% of the road's capacity" in describe_congestion(forecast)
    assert "passes" not in describe_congestion(forecast)


def test_a_quiet_road_has_nothing_to_say_about_congestion():
    assert describe_congestion(forecast_traffic(base_adt=500, growth_rate=0.035, road_length_km=10)) is None
