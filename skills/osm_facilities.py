"""
TARA Facility Data
Finds health facilities, schools, markets, and water points near a road corridor.

Facilities loaded from local GeoJSON files at startup.
Overpass API removed — see TARA Data Pipeline Plan.
Sources:
  Health:  gis_osm_pois_free_1.shp (Geofabrik OSM Uganda, 2026-03-31)
  Schools: gis_osm_pois_free_1.shp (Geofabrik OSM Uganda, 2026-03-31)
  Markets: Trading_Centres_UBOS.shp (UBOS, 2018)
  Water:   gis_osm_pois_free_1.shp (Geofabrik OSM Uganda, 2026-03-31)
"""

import json
import math
import os
import logging
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

# Facility categories and their display config (imported by output/maps.py)
FACILITY_CATEGORIES = {
    "health": {
        "tags": [],  # retained for compatibility
        "icon": "🏥",
        "color": "red",
    },
    "education": {
        "tags": [],
        "icon": "🏫",
        "color": "blue",
    },
    "market": {
        "tags": [],
        "icon": "🏪",
        "color": "green",
    },
    "water": {
        "tags": [],
        "icon": "💧",
        "color": "cyan",
    },
    "transport": {
        "tags": [],
        "icon": "🚌",
        "color": "orange",
    },
    "worship": {
        "tags": [],
        "icon": "⛪",
        "color": "purple",
    },
}

# ---------------------------------------------------------------------------
# Load local facility data at module import time
# ---------------------------------------------------------------------------

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

_FACILITY_FILES = {
    "health": os.path.join(_DATA_DIR, "uganda_health_facilities.geojson"),
    "education": os.path.join(_DATA_DIR, "uganda_schools.geojson"),
    "market": os.path.join(_DATA_DIR, "uganda_markets.geojson"),
    "water": os.path.join(_DATA_DIR, "uganda_water_points.geojson"),
}

# In-memory cache: category -> list of {"lat": ..., "lon": ..., "name": ..., ...}
_FACILITIES: dict[str, list[dict]] = {}


_PREPARE_HINT = (
    "Build it with scripts/prepare_facilities.py; see docs/DATA_FILES.md for the sources."
)


def _load_facilities() -> None:
    """Load all facility GeoJSON files into memory.

    Raises:
        FileNotFoundError: a facility file is missing (the message names it).
        ValueError: a facility file cannot be read or parsed.
    """
    loaded: dict[str, list[dict]] = {}
    for category, path in _FACILITY_FILES.items():
        if not os.path.exists(path):
            raise FileNotFoundError(f"data file missing: {path}. {_PREPARE_HINT}")

        try:
            with open(path) as f:
                geojson = json.load(f)

            facilities = []
            for feat in geojson.get("features", []):
                props = feat.get("properties", {})
                geom = feat.get("geometry", {})
                coords = geom.get("coordinates", [])
                if not coords or len(coords) < 2:
                    continue

                lon, lat = coords[0], coords[1]

                name = props.get("name") or "Unnamed"
                fclass = props.get("fclass", "")

                # Build subcategory label
                if category == "market":
                    subcategory = "Trading Centre"
                else:
                    subcategory = _fclass_to_subcategory(fclass)

                facilities.append({
                    "osm_id": props.get("osm_id", ""),
                    "name": name,
                    "category": category,
                    "subcategory": subcategory,
                    "lat": lat,
                    "lon": lon,
                    "tags": {k: v for k, v in props.items()
                             if k in ("name", "fclass", "district", "population", "source")},
                })

            loaded[category] = facilities
            logger.info(f"Loaded {len(facilities)} {category} facilities from {os.path.basename(path)}")

        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            raise ValueError(f"data file unreadable: {path}: {e}. {_PREPARE_HINT}") from e

    # Only a complete set is kept, so a failed load is retried rather than half-used.
    _FACILITIES.update(loaded)


def _fclass_to_subcategory(fclass: str) -> str:
    """Convert OSM fclass to a readable subcategory label."""
    mapping = {
        "hospital": "Hospital",
        "clinic": "Health Clinic",
        "doctors": "Doctor",
        "pharmacy": "Pharmacy",
        "school": "School",
        "university": "University",
        "college": "College",
        "kindergarten": "Kindergarten",
        "drinking_water": "Water Point",
        "water_well": "Water Well",
        "water_tower": "Water Tower",
    }
    return mapping.get(fclass, fclass.replace("_", " ").title())


def _ensure_loaded() -> None:
    """Load the facility files on first use, so importing this module needs no data."""
    if not _FACILITIES:
        _load_facilities()


def find_facilities(
    bbox: dict,
    buffer_km: float = 5.0,
    categories: Optional[list[str]] = None,
    timeout: int = 30,
) -> dict:
    """
    Find facilities near a road corridor using local data.

    Args:
        bbox: Bounding box dict with south, north, west, east
        buffer_km: Buffer distance around corridor in km (default 5km)
        categories: List of categories to search (default: all)
        timeout: Ignored (kept for API compatibility)

    Returns:
        dict with facilities grouped by category
    """
    if not bbox:
        raise ValueError("bbox is missing: there is no place to search for facilities")

    _ensure_loaded()

    # Expand bbox by buffer
    lat_buffer = buffer_km / 111.0
    lon_buffer = buffer_km / (111.0 * math.cos(math.radians((bbox["south"] + bbox["north"]) / 2)))

    south = bbox["south"] - lat_buffer
    west = bbox["west"] - lon_buffer
    north = bbox["north"] + lat_buffer
    east = bbox["east"] + lon_buffer

    # Select categories
    if categories is None:
        categories = list(_FACILITY_FILES.keys())

    facilities = {}
    for cat in categories:
        if cat not in _FACILITIES:
            raise ValueError(f"no local data for facility category: {cat!r}")

        # Filter by expanded bbox
        filtered = []
        for f in _FACILITIES.get(cat, []):
            if south <= f["lat"] <= north and west <= f["lon"] <= east:
                filtered.append(f)
        facilities[cat] = filtered

    total = sum(len(v) for v in facilities.values())

    return {
        "facilities": facilities,
        "total_count": total,
        "bbox_searched": {
            "south": south,
            "west": west,
            "north": north,
            "east": east,
        },
        "buffer_km": buffer_km,
        "categories_searched": categories,
    }


def get_facilities_summary(facilities_data: dict) -> str:
    """Generate a human-readable summary of facilities found."""
    if facilities_data["total_count"] == 0:
        return "No facilities found in the search area."

    parts = [
        f"**In a rectangle around the road, widened by {facilities_data['buffer_km']:g} km** "
        f"({facilities_data['total_count']} in all, for the map; count_facilities gives those near the road):",
    ]

    for category, items in facilities_data["facilities"].items():
        if items:
            cat_info = FACILITY_CATEGORIES.get(category, {})
            icon = cat_info.get("icon", "📍")
            named = [f["name"] for f in items if f["name"] != "Unnamed"]

            line = f"- {icon} **{category.title()}:** {len(items)}"
            if named and len(named) <= 5:
                line += f" ({', '.join(named)})"
            elif named:
                line += f" (including {', '.join(named[:3])} and {len(named)-3} more)"

            parts.append(line)

    return "\n".join(parts)


def distance_to_lines_km(lat: float, lon: float, lines: list[list[tuple[float, float]]]) -> float:
    """
    Shortest distance in km from a place to a road, to the line between its points and not only to the points.

    Args:
        lat: Latitude of the place
        lon: Longitude of the place
        lines: The road's unbroken parts, each a list of (lat, lon) points
    """
    north, east = 111.195, 111.195 * math.cos(math.radians(lat))  # km in a degree here; flat enough at a few km
    nearest = math.inf
    for line in lines:
        points = np.array([(point[0], point[1]) for point in line], dtype=float)
        points = (points - (lat, lon)) * (north, east)  # the place is now at (0, 0)
        starts, steps = points[:-1], np.diff(points, axis=0)
        if not len(steps):
            starts, steps = points, np.zeros_like(points)
        lengths = np.maximum((steps ** 2).sum(axis=1), 1e-12)
        along = np.clip(-(starts * steps).sum(axis=1) / lengths, 0.0, 1.0)
        nearest = min(nearest, float(np.hypot(*(starts + along[:, None] * steps).T).min()))
    return nearest


def calculate_distances_to_road(facilities: list[dict], lines: list[list[tuple[float, float]]]) -> list[dict]:
    """Copies of the facilities with their distance to the road (see distance_to_lines_km), nearest first."""
    measured = [place | {"distance_to_road_km": round(distance_to_lines_km(place["lat"], place["lon"], lines), 2)}
                for place in facilities]
    return sorted(measured, key=lambda place: place["distance_to_road_km"])


# Quick test
if __name__ == "__main__":
    test_bbox = {
        "south": 0.38,
        "north": 0.46,
        "west": 32.52,
        "east": 32.62,
    }

    print("Searching for facilities near Matugga-Kasangati corridor...")
    result = find_facilities(test_bbox, buffer_km=3.0)
    print(get_facilities_summary(result))

    print(f"\nBreakdown:")
    for cat, items in result["facilities"].items():
        print(f"  {cat}: {len(items)}")
