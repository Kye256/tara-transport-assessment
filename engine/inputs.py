"""The appraisal form as arguments for run_cba. An empty field is asked for, never filled in."""

from typing import Optional, Sequence

from config.parameters import VEHICLE_CLASSES, VOC_RATES

# Surface names in the road records, as the form's choices. "Unsealed" is left out: it may be gravel or earth.
RECORDED_SURFACES = {
    "asphalt": "asphalt", "paved": "asphalt", "bituminous": "asphalt", "concrete": "concrete", "gravel": "gravel",
    "compacted": "compacted", "earth": "earth", "dirt": "earth", "sand": "earth", "ground": "earth",
}
SMOOTH_IRI = 4.0  # m/km; at or below this the project saves no operating cost
ROUGH_IRI = 14.0  # m/km; the standard costs without the project assume a road this rough


def surface_from_record(surface_types: Sequence[str]) -> Optional[str]:
    """The form's surface for a road record, or None when it is unknown, unclear or mixed."""
    surfaces = {RECORDED_SURFACES.get(name.strip().lower()) for name in surface_types or []}
    return surfaces.pop() if len(surfaces) == 1 else None


def voc_without_project(iri: float) -> dict[str, float]:
    """Operating cost per vehicle-km on the road as it is, scaled by roughness (m/km) between smooth and rough."""
    share = max(0.0, min(1.0, (iri - SMOOTH_IRI) / (ROUGH_IRI - SMOOTH_IRI)))
    smooth, rough = VOC_RATES["with_project"], VOC_RATES["without_project"]
    return {vc: smooth[vc] + share * (rough[vc] - smooth[vc]) for vc in rough}


def known_road_length_km(road_data: Optional[dict], video_data: Optional[dict]) -> Optional[float]:
    """
    Road length in km: the surveyed length if there is one, else the road database's, else None.

    Args:
        road_data: The selected road, with total_length_km
        video_data: The video pipeline's result, with interventions.route_summary.total_length_km
    """
    route = ((video_data or {}).get("interventions") or {}).get("route_summary") or {}
    return route.get("total_length_km") or (road_data or {}).get("total_length_km") or None


def appraisal_inputs(
    *,
    road_data: Optional[dict],
    video_data: Optional[dict],
    adt: Optional[float],
    growth_rate_pct: Optional[float],
    traffic_pct_values: Sequence[Optional[float]],
    total_cost: Optional[float],
    construction_years: Optional[int],
    discount_rate_pct: Optional[float],
    analysis_period: Optional[int],
    base_year: Optional[int],
) -> dict:
    """
    Arguments for engine.cba.run_cba from what the form holds.

    A typed 0 is kept as 0. Shares are scaled to add up to 1; a single empty share counts as none
    of that class, but at least one must be given.

    Returns:
        Dict of keyword arguments for run_cba

    Raises:
        ValueError: naming every field that is empty
    """
    road_length = known_road_length_km(road_data, video_data)
    shares = {vc: float(pct or 0) for vc, pct in zip(VEHICLE_CLASSES, traffic_pct_values or [])}
    total_share = sum(shares.values())
    fields = {
        "traffic (ADT)": adt,
        "growth rate": growth_rate_pct,
        "vehicle shares": total_share or None,
        "construction cost": total_cost,
        "construction period": construction_years,
        "discount rate": discount_rate_pct,
        "analysis period": analysis_period,
        "base year": base_year,
        "road length (select a road or analyse a survey video)": road_length,
    }
    missing = [label for label, value in fields.items() if value is None]
    if missing:
        raise ValueError(f"Empty or outside the allowed range: {'; '.join(missing)}.")

    return {
        "base_adt": float(adt),
        "growth_rate": growth_rate_pct / 100.0,
        "road_length_km": road_length,
        "construction_cost_total": float(total_cost),
        "construction_years": construction_years,
        "discount_rate": discount_rate_pct / 100.0,
        "analysis_period": analysis_period,
        "base_year": base_year,
        "vehicle_split": {vc: share / total_share for vc, share in shares.items()},
    }
