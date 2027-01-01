"""
Who could use the road: hospitals, clinics, schools and markets near it, counted one by one.

There is no equity score. The one TARA had gave most roads full marks for facilities and always assumed a gravel road
being paved, so the counts are shown as they are until a method is agreed.
"""

from typing import Optional

from config.parameters import FACILITY_DISTANCE_KM
from skills.osm_facilities import distance_to_lines_km

# What is counted: the search's category and, where its file mixes kinds, the OpenStreetMap class
COUNTED = {
    "hospitals": ("health", "hospital"),
    "clinics": ("health", "clinic"),
    "schools": ("education", "school"),
    "markets": ("market", None),
}


def count_facilities(road_data: Optional[dict], facilities_data: Optional[dict]) -> dict:
    """
    Count hospitals, clinics, schools and markets within FACILITY_DISTANCE_KM of the road, in a straight line.

    Doctors' practices, pharmacies, nurseries and colleges are not counted.

    Args:
        road_data: The selected road, with lines: each unbroken part as (lat, lon) points
        facilities_data: Output from skills.osm_facilities.find_facilities()

    Returns:
        Dict with within_km and counts by kind; a kind that was searched for and not found is 0

    Raises:
        ValueError: the road's line or the facility search is missing or too small
    """
    lines = (road_data or {}).get("lines")
    if not lines:
        raise ValueError("facilities are not counted: the road's line is not known")
    if not facilities_data or "facilities" not in facilities_data:
        raise ValueError("facilities are not counted: there is no search for facilities along this road")
    if facilities_data["buffer_km"] < FACILITY_DISTANCE_KM:
        raise ValueError(f"facilities are not counted: the search must reach {FACILITY_DISTANCE_KM:g} km from the road, "
                         f"and it reached {facilities_data['buffer_km']:g} km")
    counts = {}
    for kind, (category, fclass) in COUNTED.items():
        if category not in facilities_data["facilities"]:
            raise ValueError(f"facilities are not counted: the search left out {category}")
        counts[kind] = sum(
            distance_to_lines_km(place["lat"], place["lon"], lines) <= FACILITY_DISTANCE_KM
            for place in facilities_data["facilities"][category]
            if fclass is None or place["tags"].get("fclass") == fclass
        )
    return {"within_km": FACILITY_DISTANCE_KM, "counts": counts}


def describe_facility_counts(result: dict) -> str:
    """One paragraph saying what the counts cover and why there is no score."""
    return (
        f"Counted within {result['within_km']:g} km of the road in a straight line. Hospitals, clinics and schools are those "
        "on OpenStreetMap (March 2026) and markets are the trading centres of the Uganda Bureau of Statistics (2018), so "
        "places missing from those are not counted. Doctors' practices, pharmacies, nurseries and colleges are left out. "
        "No equity score is given, because no method for one has been agreed."
    )


def list_facility_counts(result: dict) -> str:
    """The counts in one line, such as 'Hospitals: 1, clinics: 4, schools: 12, markets: 2'."""
    return ", ".join(f"{kind}: {number}" for kind, number in result["counts"].items()).capitalize()
