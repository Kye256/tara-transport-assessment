"""The appraisal form as arguments for run_cba. An empty field is asked for, never filled in."""

from typing import Optional, Sequence

from config.parameters import ACCIDENT_RATES, FINISHED_SURFACES, VEHICLE_CLASSES, VOC_RATES, VOT_RATES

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
    return _rates_at(VOC_RATES, iri)


def _rates_at(rates: dict[str, dict[str, float]], iri: float) -> dict[str, float]:
    """USD a vehicle-km at one roughness (m/km), on a straight line between the smooth and the rough road's rates."""
    share = max(0.0, min(1.0, (iri - SMOOTH_IRI) / (ROUGH_IRI - SMOOTH_IRI)))
    smooth, rough = rates["with_project"], rates["without_project"]
    return {vc: smooth[vc] + share * (rough[vc] - smooth[vc]) for vc in rough}


def new_road_arguments(
    finished_surface: Optional[str], iri_today: Optional[float] = None, *, gravel_iri: Optional[float] = None,
    gravel_routine: Optional[float] = None, regravel_per_km: Optional[float] = None,
    regravel_every_years: Optional[int] = None,
) -> dict:
    """
    The arguments of run_cba that depend on what the road will be after the works.

    A sealed road uses the standard rates and upkeep. A gravel road has no standard values: a person gives its
    upkeep and the average roughness it is kept at. Operating cost and time then follow the change in roughness
    from today, and no saving in accidents is counted because the road stays unsealed.

    Args:
        finished_surface: "sealed" or "gravel"
        iri_today: Roughness of the road as it is, m/km; if None, the standard rough road
        gravel_iri: Average roughness of the gravel road over its life, m/km
        gravel_routine: Routine upkeep of the gravel road, USD per km a year
        regravel_per_km: Cost of each regravelling, USD per km
        regravel_every_years: Years between regravellings

    Raises:
        ValueError: naming every value that is missing
    """
    if finished_surface is None:
        raise ValueError("Empty or outside the allowed range: finished road's surface (sealed or gravel).")
    if finished_surface not in FINISHED_SURFACES:
        raise ValueError(f"finished_surface must be one of {', '.join(FINISHED_SURFACES)}, got {finished_surface!r}")
    if finished_surface == "sealed":
        return {"new_road_surface": "sealed"}
    missing = [label for label, value in {
        "average roughness of the gravel road": gravel_iri, "routine upkeep of the gravel road": gravel_routine,
        "cost of regravelling": regravel_per_km, "years between regravelling": regravel_every_years,
    }.items() if value is None]
    if missing:
        raise ValueError(f"Empty or outside the allowed range: {'; '.join(missing)}.")
    return {
        "new_road_surface": "gravel",
        "road_type": "two_lane_gravel",
        "new_road_iri": gravel_iri,
        "voc_with": _rates_at(VOC_RATES, gravel_iri),
        "vot_without": _rates_at(VOT_RATES, ROUGH_IRI if iri_today is None else iri_today),
        "vot_with": _rates_at(VOT_RATES, gravel_iri),
        "accident_with": dict(ACCIDENT_RATES["without_project"]),
        "maintenance_with": {"routine_annual": gravel_routine, "periodic": regravel_per_km,
                             "periodic_frequency_years": regravel_every_years},
    }


def describe_new_road(new_road: dict) -> str:
    """One or two sentences saying what kind of finished road the appraisal assumes, and its upkeep."""
    routine = f"routine upkeep of ${new_road['routine_annual']:,.0f} per km a year"
    again = f"${new_road['periodic']:,.0f} per km every {new_road['periodic_frequency_years']:.0f} years"
    if new_road["surface"] == "sealed":
        return f"Finished road: sealed, with {routine} and resurfacing at {again}."
    return (f"Finished road: gravel, kept at an average IRI of {new_road['iri']:g} m/km, with {routine} and "
            f"regravelling at {again}. Vehicle and time costs follow the change in roughness. "
            "No saving in accidents is counted.")


def old_road_upkeep(
    routine: float, repair_per_km: Optional[float], repair_year: Optional[int], repair_every_years: Optional[int],
) -> dict[str, float]:
    """The maintenance_without argument of run_cba; no big repair when its cost is empty or 0."""
    upkeep = {"routine_annual": routine}
    if repair_per_km:
        upkeep |= {"repair_per_km": repair_per_km, "repair_year": repair_year}
        if repair_every_years is not None:
            upkeep["repair_every_years"] = repair_every_years
    return upkeep


def describe_old_road_upkeep(upkeep: dict[str, float]) -> str:
    """One sentence saying what the appraisal counts as spent on the old road if nothing is built."""
    text = f"Old road if nothing is built: routine upkeep of ${upkeep['routine_annual']:,.0f} per km a year, and "
    if not upkeep.get("repair_per_km"):
        return text + "no big repair."
    every = upkeep.get("repair_every_years")
    return (text + f"a big repair of ${upkeep['repair_per_km']:,.0f} per km in {upkeep['repair_year']:.0f}"
            + (f" and every {every:.0f} years after." if every else "."))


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
    old_road_routine: Optional[float],
    repair_per_km: Optional[float],
    repair_year: Optional[int],
    repair_every_years: Optional[int],
    road_type: Optional[str],
    finished_surface: Optional[str],
    gravel_iri: Optional[float] = None,
    gravel_routine: Optional[float] = None,
    regravel_per_km: Optional[float] = None,
    regravel_every_years: Optional[int] = None,
    iri: Optional[float] = None,
) -> dict:
    """
    Arguments for engine.cba.run_cba from what the form holds.

    A typed 0 is kept as 0. Shares are scaled to add up to 1; a single empty share counts as none
    of that class, but at least one must be given. A big repair of the old road is optional: none is
    counted when its three fields are empty, but a cost needs a year and a year needs a cost.
    A gravel finish needs its own roughness and upkeep. iri is today's roughness in m/km: the smoother
    the road is now, the less the project saves its users; if None, the standard rough road is used.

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
        "lanes of the finished road": road_type,
        "old road's routine upkeep": old_road_routine,
        "finished road's surface": finished_surface,
        "road length (select a road or analyse a survey video)": road_length,
    }
    if repair_per_km:
        fields["year of the big repair"] = repair_year
    elif repair_year is not None or repair_every_years is not None:
        fields["cost of the big repair"] = repair_per_km
    missing = [label for label, value in fields.items() if value is None]
    if missing:
        raise ValueError(f"Empty or outside the allowed range: {'; '.join(missing)}.")

    finished = new_road_arguments(
        finished_surface, iri, gravel_iri=gravel_iri, gravel_routine=gravel_routine,
        regravel_per_km=regravel_per_km, regravel_every_years=regravel_every_years)
    today = {} if iri is None else {"voc_without": voc_without_project(iri)}
    return {
        **today,
        "base_adt": float(adt),
        "growth_rate": growth_rate_pct / 100.0,
        "road_length_km": road_length,
        "construction_cost_total": float(total_cost),
        "construction_years": construction_years,
        "discount_rate": discount_rate_pct / 100.0,
        "analysis_period": analysis_period,
        "base_year": base_year,
        "road_type": road_type,
        "vehicle_split": {vc: share / total_share for vc, share in shares.items()},
        "maintenance_without": old_road_upkeep(old_road_routine, repair_per_km, repair_year, repair_every_years),
        **finished,  # a gravel road also has its own capacity, whatever lanes were chosen for a sealed one
    }
