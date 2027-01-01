"""
TARA Traffic Forecasting Engine
Forecasts traffic growth over the analysis period and calculates generalised cost changes.
"""

from typing import Optional
from config.parameters import (
    ANALYSIS_PERIOD,
    BASE_YEAR,
    DEFAULT_TRAFFIC_GROWTH_RATE,
    DEFAULT_VEHICLE_SPLIT,
    GDP_GROWTH_RATE,
    TRAFFIC_GDP_ELASTICITY,
    PRICE_ELASTICITY_DEMAND,
    ROAD_CAPACITY,
    VEHICLE_CLASSES,
    VOC_RATES,
    VOT_RATES,
    DEFAULT_CONSTRUCTION_YEARS,
)
from engine.checks import require_number, require_split, require_years


def forecast_traffic(
    base_adt: float,
    growth_rate: Optional[float] = None,
    analysis_period: int = ANALYSIS_PERIOD,
    construction_years: int = DEFAULT_CONSTRUCTION_YEARS,
    *,
    road_length_km: float,
    vehicle_split: Optional[dict[str, float]] = None,
    gdp_growth: Optional[float] = None,
    gdp_elasticity: Optional[float] = None,
    generated_traffic_pct: Optional[float] = None,
    road_type: str = "two_lane_paved",
    base_year: int = BASE_YEAR,
) -> dict:
    """
    Forecast traffic over the analysis period.

    Args:
        base_adt: Base-year Average Daily Traffic (all vehicles)
        growth_rate: Annual growth rate (decimal). If None, derived from GDP.
        analysis_period: Years of operation after construction
        construction_years: Number of construction years
        road_length_km: Road length in km
        vehicle_split: Dict of vehicle class → share (must sum to ~1.0).
            Defaults to Uganda typical split.
        gdp_growth: GDP growth rate for elasticity method
        gdp_elasticity: Traffic-GDP elasticity
        generated_traffic_pct: Override generated traffic as % of normal traffic
        road_type: Road type key for capacity check
        base_year: Calendar year for year 0

    Returns:
        Dict with yearly forecasts, vehicle-km, capacity warnings.

    Raises:
        ValueError: an input is missing, not a number or impossible; the message names it
    """
    # Determine growth rate
    if growth_rate is None:
        gdp_g = gdp_growth if gdp_growth is not None else GDP_GROWTH_RATE
        elast = gdp_elasticity if gdp_elasticity is not None else TRAFFIC_GDP_ELASTICITY
        growth_rate = gdp_g * elast

    # Default vehicle split (Uganda typical)
    if vehicle_split is None:
        vehicle_split = dict(DEFAULT_VEHICLE_SPLIT)

    require_number("base_adt", base_adt, at_least=0)
    require_number("growth_rate", growth_rate, above=-1)
    require_number("road_length_km", road_length_km, above=0)
    require_years("construction_years", construction_years)
    require_years("analysis_period", analysis_period)
    construction_years, analysis_period = int(construction_years), int(analysis_period)
    require_split(vehicle_split)

    # Calculate generalised cost change for generated traffic
    gen_cost_change = calculate_generalised_cost_change(
        VOC_RATES["without_project"],
        VOC_RATES["with_project"],
        VOT_RATES["without_project"],
        VOT_RATES["with_project"],
    )

    # Total analysis years = construction + operation
    total_years = construction_years + analysis_period
    if road_type not in ROAD_CAPACITY:
        raise ValueError(f"road_type must be one of {', '.join(ROAD_CAPACITY)}, got {road_type!r}")
    capacity = ROAD_CAPACITY[road_type]

    yearly_forecasts = []
    capacity_warnings = []

    for year_idx in range(total_years):
        calendar_year = base_year + year_idx
        is_construction = year_idx < construction_years
        operation_year = year_idx - construction_years if not is_construction else None

        # Normal traffic growth (compounds from base year)
        normal_adt = base_adt * (1 + growth_rate) ** year_idx

        # Generated traffic only applies after project completion
        if is_construction or generated_traffic_pct is not None:
            gen_pct = generated_traffic_pct if generated_traffic_pct is not None and not is_construction else 0.0
        else:
            gen_pct = abs(PRICE_ELASTICITY_DEMAND * gen_cost_change)

        generated_adt = normal_adt * gen_pct if not is_construction else 0.0
        total_adt = normal_adt + generated_adt

        # Vehicle-km
        total_vkm = total_adt * road_length_km * 365

        # Per-class breakdown
        class_data = {}
        for vc in VEHICLE_CLASSES:
            share = vehicle_split.get(vc, 0.0)
            class_data[vc] = {
                "adt": round(total_adt * share, 1),
                "annual_vkm": round(total_vkm * share, 0),
            }

        # Capacity check
        vc_ratio = total_adt / capacity
        if vc_ratio > 0.8:
            capacity_warnings.append({
                "year": calendar_year,
                "adt": round(total_adt, 0),
                "vc_ratio": round(vc_ratio, 2),
                "warning": "congested" if vc_ratio > 1.0 else "approaching capacity",
            })

        yearly_forecasts.append({
            "year_index": year_idx,
            "calendar_year": calendar_year,
            "is_construction": is_construction,
            "operation_year": operation_year,
            "normal_adt": round(normal_adt, 1),
            "generated_adt": round(generated_adt, 1),
            "total_adt": round(total_adt, 1),
            "total_annual_vkm": round(total_vkm, 0),
            "by_class": class_data,
            "vc_ratio": round(vc_ratio, 2),
        })

    return {
        "base_adt": base_adt,
        "growth_rate": growth_rate,
        "analysis_period": analysis_period,
        "construction_years": construction_years,
        "road_length_km": road_length_km,
        "vehicle_split": vehicle_split,
        "road_type": road_type,
        "capacity": capacity,
        "generated_traffic_cost_change": round(gen_cost_change, 4),
        "yearly": yearly_forecasts,
        "capacity_warnings": capacity_warnings,
        "summary": {
            "base_year_adt": base_adt,
            "final_year_adt": round(yearly_forecasts[-1]["total_adt"], 0),
            "total_vkm_over_period": round(
                sum(y["total_annual_vkm"] for y in yearly_forecasts), 0
            ),
            "years_with_capacity_issues": len(capacity_warnings),
        },
    }


def calculate_generalised_cost_change(
    voc_without: dict[str, float],
    voc_with: dict[str, float],
    vot_without: dict[str, float],
    vot_with: dict[str, float],
) -> float:
    """
    Calculate the weighted average generalised cost change (fractional).

    Generalised cost = VOC + VoT. A negative change means costs decreased
    (improvement), positive means costs increased.

    Args:
        voc_without: VOC rates by vehicle class without project
        voc_with: VOC rates by vehicle class with project
        vot_without: VoT rates by vehicle class without project
        vot_with: VoT rates by vehicle class with project

    Returns:
        Weighted average fractional cost change (negative = improvement)
    """
    total_without = 0.0
    total_with = 0.0

    for vc in VEHICLE_CLASSES:
        gc_without = voc_without[vc] + vot_without[vc]
        gc_with = voc_with[vc] + vot_with[vc]
        total_without += gc_without
        total_with += gc_with

    if total_without == 0:
        return 0.0

    return (total_with - total_without) / total_without


def describe_congestion(forecast: dict) -> Optional[str]:
    """
    Say when the forecast traffic fills the road, or None while it stays under 80 % of capacity.

    Args:
        forecast: Output from forecast_traffic()

    Returns:
        Plain sentences for a result screen or a report.
    """
    warnings = forecast["capacity_warnings"]
    if not warnings:
        return None
    peak = max(warnings, key=lambda w: w["adt"])
    full = [w for w in warnings if w["warning"] == "congested"]
    if not full:
        return f"Traffic reaches {peak['vc_ratio']:.0%} of the road's capacity by {peak['year']}."
    return (
        f"Traffic passes the road's capacity of {forecast['capacity']:,} vehicles a day in {full[0]['year']} "
        f"and reaches {peak['vc_ratio']:.1f} times that by {peak['year']}. No benefit is counted for "
        "traffic above capacity, and the slower traffic a full road brings is not costed, so check a wider road."
    )
