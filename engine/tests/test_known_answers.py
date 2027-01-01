"""The appraisal against answers worked out elsewhere.

1. World Bank RED model, version 3.2, case study 1 (Archondo-Callao, SSATP Working Paper 78, 2004):
   a 10 km gravel road with 200 vehicles a day and three ways to improve it.
   https://openknowledge.worldbank.org/entities/publication/5dd54c00-84b5-5aef-ad23-43e26f1750fe
   Unit costs and answers are read from its workbook. Two things TARA cannot take are left out of both
   sides: maintenance that varies with traffic, and a demand elasticity for each vehicle type.
2. Twelve roads recalculated in a spreadsheet with its own formulas, from the same inputs.
"""

import pytest

from config.parameters import BASE_YEAR, VEHICLE_CLASSES, VOC_RATES
from engine.cba import financial_to_economic, run_cba

# --- 1. RED ---------------------------------------------------------------------------------------
ECONOMIC_FACTOR = 0.85
ACCIDENT_COSTS = (70_000, 13_000, 2_000)  # fatal, injury, damage only
# RED's nine vehicles in TARA's four classes: share, then operating cost and time cost per 10 km trip
# (financial dollars) without the project and for options 1, 2 and 3.
RED_VEHICLES = {
    "Cars": [
        (0.2, (1.71993, 1.55177, 1.38166, 1.36722), (0.56957, 0.48516, 0.37655, 0.36346)),  # Car Medium
        (0.2, (2.12258, 1.86405, 1.59531, 1.55964), (0.09679, 0.08251, 0.06495, 0.06287)),  # Goods Vehicle
    ],
    "Buses_LGV": [
        (0.05, (2.30841, 2.05277, 1.7434, 1.69008), (1.01257, 0.87554, 0.71538, 0.69827)),  # Bus Light
        (0.1, (3.11955, 2.69282, 2.15458, 2.05208), (2.06343, 1.79431, 1.48419, 1.45437)),  # Bus Medium
        (0.05, (4.38738, 3.7791, 3.02079, 2.89217), (4.18078, 3.53195, 2.94437, 2.87337)),  # Bus Heavy
    ],
    "HGV": [
        (0.05, (3.27735, 2.81709, 2.23188, 2.12478), (0.0, 0.0, 0.0, 0.0)),  # Truck Light
        (0.15, (4.89165, 4.24543, 3.44224, 3.29557), (0.0, 0.0, 0.0, 0.0)),  # Truck Medium
    ],
    "Semi_Trailers": [
        (0.15, (7.1774, 6.25831, 5.13603, 4.94493), (0.0, 0.0, 0.0, 0.0)),  # Truck Heavy
        (0.05, (10.64114, 9.23563, 7.44334, 7.13021), (0.0, 0.0, 0.0, 0.0)),  # Truck Articulated
    ],
}
# option: investment $/km, fixed maintenance $/km/year, accidents per 100 million vehicle-km, their mix,
# and RED's present values of the savings to existing traffic and of the whole like-for-like stream
RED_OPTIONS = {
    1: (21_000, 5_000, 200, (0.11, 0.17, 0.72), 330_980, 152_480),
    2: (100_000, 5_200, 100, (0.08, 0.27, 0.65), 806_545, -55_976),
    3: (150_000, 1_500, 100, (0.08, 0.27, 0.65), 869_587, -186_281),
}
RED_WITHOUT = (0, 5_000, 200, (0.11, 0.17, 0.72))


def _class_rates(column: int, option: int) -> dict[str, float]:
    """Share-weighted economic cost per vehicle-km; column 1 is operating cost, 2 is time."""
    return {vc: sum(v[0] * v[column][option] for v in rows) / sum(v[0] for v in rows) / 10 * ECONOMIC_FACTOR
            for vc, rows in RED_VEHICLES.items()}


def _accident_rate(per_100m: float, mix: tuple[float, ...]) -> dict[str, float]:
    return dict.fromkeys(VEHICLE_CLASSES, per_100m / 1e8 * sum(m * c for m, c in zip(mix, ACCIDENT_COSTS)))


@pytest.mark.parametrize("option", [1, 2, 3])
def test_matches_the_world_bank_red_model(option: int) -> None:
    investment, upkeep, accidents, mix, red_savings, red_npv = RED_OPTIONS[option]
    old_upkeep = RED_WITHOUT[1] * ECONOMIC_FACTOR
    result = run_cba(
        road_length_km=10, construction_years=1, analysis_period=19, discount_rate=0.12, residual_value_factor=0,
        construction_cost_total=investment * 10 * ECONOMIC_FACTOR / financial_to_economic(1.0),
        base_adt=200, growth_rate=0.03, include_generated_traffic=False,
        vehicle_split={vc: sum(v[0] for v in rows) for vc, rows in RED_VEHICLES.items()},
        voc_without=_class_rates(1, 0), voc_with=_class_rates(1, option),
        vot_without=_class_rates(2, 0), vot_with=_class_rates(2, option),
        accident_without=_accident_rate(*RED_WITHOUT[2:]), accident_with=_accident_rate(accidents, mix),
        maintenance_without={"routine_annual": old_upkeep},
        maintenance_with={"routine_annual": upkeep * ECONOMIC_FACTOR, "periodic": 0, "periodic_frequency_years": 10},
    )
    assert result["pv_benefits"] == pytest.approx(red_savings, rel=5e-4)
    # TARA counts the old road's upkeep as saved during construction too; RED does not.
    assert result["npv"] - old_upkeep * 10 == pytest.approx(red_npv, abs=100)


# --- 2. The spreadsheet ---------------------------------------------------------------------------
SPLIT = {"Cars": 0.45, "Buses_LGV": 0.25, "HGV": 0.20, "Semi_Trailers": 0.10}
BASE = {"road_length_km": 10, "construction_cost_total": 8_000_000, "base_adt": 3000, "growth_rate": 0.035,
        "construction_years": 3, "discount_rate": 0.12, "analysis_period": 20, "vehicle_split": SPLIT}
ROUGHNESS_8 = {vc: w + 0.4 * (VOC_RATES["without_project"][vc] - w) for vc, w in VOC_RATES["with_project"].items()}
# The spreadsheet has a $600,000 per km repair of the old road 10 years after opening, and every 10 years after.
REPAIR = {"routine_annual": 2560, "repair_per_km": 600_000, "repair_every_years": 10}
# change to the base case: NPV, BCR, EIRR, FYRR from the spreadsheet
SPREADSHEET = [
    ({}, 16_329_747, 4.416, 0.3424, 0.4246),
    ({"construction_years": 1}, 19_592_330, 4.796, 0.4385, 0.3962),
    ({"construction_years": 5}, 13_693_138, 4.176, 0.2975, 0.4551),
    ({"growth_rate": 0.0}, 10_562_102, 3.209, 0.2943, 0.3827),
    ({"growth_rate": 0.08}, 28_175_789, 6.894, 0.4059, 0.4829),
    ({"discount_rate": 0.06}, 35_022_493, 9.935, 0.3424, 0.4246),
    ({"discount_rate": 0.18}, 7_830_171, 2.543, 0.3424, 0.4246),
    ({"analysis_period": 40}, 20_724_153, 5.824, 0.3436, 0.4246),
    ({"base_adt": 300}, -2_306_710, 0.517, 0.0746, 0.0398),
    ({"voc_without": ROUGHNESS_8}, 6_709_145, 2.403, 0.2243, 0.2260),
    ({"include_generated_traffic": False, "residual_value_factor": 0.0}, 14_482_892, 4.029, 0.3257, 0.3948),
    ({"road_length_km": 9.54, "construction_cost_total": 5_000_000,
      "vehicle_split": {"Cars": 0.55, "Buses_LGV": 0.25, "HGV": 0.15, "Semi_Trailers": 0.05}}, 13_485_297, 6.148, 0.3951, 0.5192),
]


@pytest.mark.parametrize("change, npv, bcr, eirr, fyrr", SPREADSHEET)
def test_matches_the_independent_spreadsheet(change: dict, npv: float, bcr: float, eirr: float, fyrr: float) -> None:
    road = BASE | change
    repair_year = BASE_YEAR + road["construction_years"] + 10
    result = run_cba(**road, maintenance_without=REPAIR | {"repair_year": repair_year})
    assert result["npv"] == pytest.approx(npv, abs=200)  # traffic is rounded to 0.1 vehicle a year
    assert result["bcr"] == pytest.approx(bcr, abs=0.006)
    assert result["eirr"] == pytest.approx(eirr, abs=0.0001)
    assert result["fyrr"] == pytest.approx(fyrr, abs=0.0001)
