"""The whole construction cost is spent, whatever construction period is chosen."""

import pytest

from engine.cba import construction_phasing_for, financial_to_economic, run_cba

COST = 8_000_000.0
BASE = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": COST}


def spend(result: dict) -> list[float]:
    """Construction cost in each construction year."""
    return [c["costs"]["construction"] for c in result["yearly_cashflows"] if c["is_construction"]]


@pytest.mark.parametrize("years", range(1, 11))
def test_every_period_spends_the_whole_cost_over_all_its_years(years: int) -> None:
    spent = spend(run_cba(**BASE, construction_years=years))
    assert len(spent) == years
    assert sum(spent) == pytest.approx(financial_to_economic(COST), abs=years)  # each year is rounded to a dollar
    assert min(spent) > 0


def test_three_years_keep_the_configured_40_30_30_profile() -> None:
    assert construction_phasing_for(3) == {1: 0.40, 2: 0.30, 3: 0.30}


def test_a_profile_that_is_supplied_is_used() -> None:
    spent = spend(run_cba(**BASE, construction_years=2, construction_phasing={1: 0.7, 2: 0.3}))
    assert spent[0] / sum(spent) == pytest.approx(0.7, abs=1e-6)


@pytest.mark.parametrize("phasing", [
    {1: 0.4, 2: 0.3, 3: 0.3},   # more years than the period
    {1: 1.0},                   # fewer years than the period
    {1: 0.4, 2: 0.3},           # does not add up to 1
    {1: 1.2, 2: -0.2},          # negative share
])
def test_a_profile_that_does_not_fit_the_period_is_refused(phasing: dict[int, float]) -> None:
    with pytest.raises(ValueError, match="construction_phasing"):
        run_cba(**BASE, construction_years=2, construction_phasing=phasing)


def test_a_period_of_zero_years_is_refused() -> None:
    with pytest.raises(ValueError, match="construction_years"):
        run_cba(**BASE, construction_years=0)
