"""
TARA Agent Tool Definitions & Dispatcher
Defines the 11 tools available to the Claude agent and routes execution.
"""

import json
import traceback
from typing import Any

from skills.osm_lookup import search_road, get_road_summary
from skills.osm_facilities import find_facilities, get_facilities_summary, calculate_distances_to_road
from output.maps import create_road_map
from engine.traffic import describe_congestion, forecast_traffic
from engine.cba import run_cba
from engine.inputs import ROUGH_IRI, describe_new_road, new_road_arguments
from engine.sensitivity import run_sensitivity_analysis
from engine.equity import calculate_equity_score, get_equity_summary
from output.report import generate_report_markdown, generate_report_pdf, get_report_summary
from config.parameters import (
    ANALYSIS_PERIOD,
    CONSTRUCTION_COST_BENCHMARKS,
    DEFAULT_VEHICLE_SPLIT,
    ROAD_CAPACITY,
    IRI_BENCHMARKS,
    DEFAULT_CONSTRUCTION_YEARS,
    EOCK,
    FINISHED_SURFACES,
    MAINTENANCE_COSTS,
    RECENT_ECONOMIC_GROWTH,
    RECENT_ECONOMIC_GROWTH_SOURCE,
    ROAD_CAPACITY,
    ROAD_TYPE_LABELS,
)


# --- Tool Definitions (Anthropic tool_use format) ---

# What would be spent on the old road if nothing is built, for run_cba and run_sensitivity
OLD_ROAD_UPKEEP = {
    "old_road_routine_per_km_year": {
        "type": "number",
        "description": "Routine upkeep of the old road if nothing is built, USD per km a year (default: 2560)",
    },
    "old_road_repair_per_km": {
        "type": "number",
        "description": (
            "Big repair of the old road expected if nothing is built, such as regravelling or an overlay, USD per km. "
            "Ask the user; 0 if they expect none. Never make one up: it makes the project look better."
        ),
    },
    "old_road_repair_year": {
        "type": "integer",
        "description": "Calendar year of that repair; needed with its cost",
    },
    "old_road_repair_every_years": {
        "type": "integer",
        "description": "Years between repairs, if it comes back; leave out if it happens once",
    },
}

NEW_ROAD = {
    "finished_surface": {
        "type": "string",
        "enum": list(FINISHED_SURFACES),
        "description": "Surface of the road after the works. Ask the user; there is no standard answer",
    },
    "gravel_iri": {
        "type": "number",
        "description": "Gravel finish only: average roughness the road will be kept at, IRI in m/km. Ask the user",
    },
    "gravel_routine_per_km_year": {
        "type": "number",
        "description": "Gravel finish only: routine upkeep such as grading, USD per km a year. Ask the user",
    },
    "regravel_per_km": {
        "type": "number",
        "description": "Gravel finish only: cost of each regravelling, USD per km. Ask the user",
    },
    "regravel_every_years": {
        "type": "integer",
        "description": "Gravel finish only: years between regravellings. Ask the user",
    },
}

TOOL_DEFINITIONS = [
    {
        "name": "search_road",
        "description": (
            "Search for a road by name on OpenStreetMap. Returns geometry, length, "
            "surface type, and other attributes. Use this as the first step in any road appraisal."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "road_name": {
                    "type": "string",
                    "description": "Name of the road (e.g., 'Kasangati-Matugga road')",
                },
                "country": {
                    "type": "string",
                    "description": "Country to search in (default: Uganda)",
                    "default": "Uganda",
                },
            },
            "required": ["road_name"],
        },
    },
    {
        "name": "find_facilities",
        "description": (
            "Find health facilities, schools, markets, and other amenities near a road corridor. "
            "Requires a bounding box (typically from search_road results)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "bbox": {
                    "type": "object",
                    "description": "Bounding box with south, north, west, east coordinates",
                    "properties": {
                        "south": {"type": "number"},
                        "north": {"type": "number"},
                        "west": {"type": "number"},
                        "east": {"type": "number"},
                    },
                    "required": ["south", "north", "west", "east"],
                },
                "buffer_km": {
                    "type": "number",
                    "description": "Buffer distance around corridor in km (default: 3.0)",
                    "default": 3.0,
                },
            },
            "required": ["bbox"],
        },
    },
    {
        "name": "forecast_traffic",
        "description": (
            "Forecast traffic over the analysis period. Calculates yearly ADT, "
            "vehicle-km by class, generated traffic, and capacity warnings."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "base_adt": {
                    "type": "number",
                    "description": "Base-year Average Daily Traffic (all vehicles)",
                },
                "growth_rate": {
                    "type": "number",
                    "description": "Annual traffic growth as a decimal, 0.05 for 5%. Ask the user; there is no standard value",
                },
                "road_length_km": {
                    "type": "number",
                    "description": "Road length in km",
                },
                "construction_years": {
                    "type": "integer",
                    "description": "Number of construction years (default: 3)",
                    "default": 3,
                },
                "analysis_period": {
                    "type": "integer",
                    "description": f"Years of use counted after construction (default: {ANALYSIS_PERIOD})",
                    "default": ANALYSIS_PERIOD,
                },
                "road_type": {
                    "type": "string",
                    "description": "Road type for capacity check: single_lane_gravel, two_lane_gravel, two_lane_paved, dual_carriageway",
                    "default": "two_lane_paved",
                },
            },
            "required": ["base_adt", "growth_rate", "road_length_km"],
        },
    },
    {
        "name": "run_cba",
        "description": (
            "Run a full cost-benefit analysis. Internally forecasts traffic, then calculates "
            "NPV, EIRR, BCR, FYRR, and year-by-year cashflows. Returns economic viability assessment."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                **OLD_ROAD_UPKEEP,
                **NEW_ROAD,
                "road_type": {
                    "type": "string",
                    "enum": list(ROAD_TYPE_LABELS),
                    "description": "Lanes of the finished road; benefits stop at its capacity (default: two_lane_paved)",
                },
                "road_length_km": {
                    "type": "number",
                    "description": "Road length in km",
                },
                "construction_cost_total": {
                    "type": "number",
                    "description": "Total construction cost in USD",
                },
                "base_adt": {
                    "type": "number",
                    "description": "Base-year Average Daily Traffic (all vehicles)",
                },
                "growth_rate": {
                    "type": "number",
                    "description": "Annual traffic growth as a decimal, 0.05 for 5%. Ask the user; there is no standard value",
                },
                "construction_years": {
                    "type": "integer",
                    "description": "Construction period in years (default: 3)",
                    "default": 3,
                },
                "analysis_period": {
                    "type": "integer",
                    "description": f"Years of use counted after construction (default: {ANALYSIS_PERIOD})",
                    "default": ANALYSIS_PERIOD,
                },
                "discount_rate": {
                    "type": "number",
                    "description": "Economic discount rate (default: 0.11 = 11%)",
                    "default": EOCK,
                },
            },
            "required": ["road_length_km", "construction_cost_total", "base_adt", "growth_rate", "finished_surface"],
        },
    },
    {
        "name": "run_sensitivity",
        "description": (
            "Run sensitivity analysis on CBA results. Tests how NPV, EIRR, and BCR change "
            "when construction cost, traffic volume, growth rate, VOC savings, and discount rate are varied. "
            "Also finds switching values and runs optimistic/pessimistic/worst-case scenarios."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                **OLD_ROAD_UPKEEP,
                **NEW_ROAD,
                "road_type": {
                    "type": "string",
                    "enum": list(ROAD_TYPE_LABELS),
                    "description": "Lanes of the finished road; benefits stop at its capacity (default: two_lane_paved)",
                },
                "road_length_km": {
                    "type": "number",
                    "description": "Road length in km",
                },
                "construction_cost_total": {
                    "type": "number",
                    "description": "Total construction cost in USD",
                },
                "base_adt": {
                    "type": "number",
                    "description": "Base-year Average Daily Traffic",
                },
                "growth_rate": {
                    "type": "number",
                    "description": "Annual traffic growth as a decimal, 0.05 for 5%. Ask the user; there is no standard value",
                },
                "construction_years": {
                    "type": "integer",
                    "description": "Construction period in years (default: 3)",
                    "default": 3,
                },
                "analysis_period": {
                    "type": "integer",
                    "description": f"Years of use counted after construction (default: {ANALYSIS_PERIOD})",
                    "default": ANALYSIS_PERIOD,
                },
                "discount_rate": {
                    "type": "number",
                    "description": "Economic discount rate, the same as in the appraisal (default: 0.11 = 11%)",
                    "default": EOCK,
                },
                "variables_to_test": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Which variables to test. Options: construction_cost, traffic_volume, "
                        "traffic_growth, voc_savings, discount_rate, construction_delay. Default: all."
                    ),
                },
            },
            "required": ["road_length_km", "construction_cost_total", "base_adt", "growth_rate", "finished_surface"],
        },
    },
    {
        "name": "create_map",
        "description": (
            "Create an interactive map showing the road alignment and nearby facilities. "
            "Returns a Folium map object for display in the UI."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "road_data": {
                    "type": "object",
                    "description": "Road data from search_road (pass the full result)",
                },
                "facilities_data": {
                    "type": "object",
                    "description": "Facilities data from find_facilities (optional)",
                },
            },
            "required": ["road_data"],
        },
    },
    {
        "name": "validate_inputs",
        "description": (
            "Validate road appraisal inputs against Uganda benchmarks. Checks construction cost "
            "per km, traffic volume, growth rate, and road condition."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "construction_cost_per_km": {
                    "type": "number",
                    "description": "Construction cost per km in USD",
                },
                "base_adt": {
                    "type": "number",
                    "description": "Base Average Daily Traffic",
                },
                "growth_rate": {
                    "type": "number",
                    "description": "Traffic growth rate as decimal",
                },
                "road_type": {
                    "type": "string",
                    "description": "Type of road improvement (e.g., gravel_to_paved_rural)",
                },
                "iri": {
                    "type": "number",
                    "description": "International Roughness Index (m/km)",
                },
            },
            "required": [],
        },
    },
    {
        "name": "calculate_equity",
        "description": (
            "Calculate equity impact score for the road project. Assesses accessibility improvement "
            "and facility access. Returns a composite score (0-100) with breakdown by index."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "road_data": {
                    "type": "object",
                    "description": "Road data from search_road (pass the full result)",
                },
                "facilities_data": {
                    "type": "object",
                    "description": "Facilities data from find_facilities. Without it no score can be given.",
                },
                "cba_results": {
                    "type": "object",
                    "description": "CBA results from run_cba (optional)",
                },
            },
            "required": ["road_data", "facilities_data"],
        },
    },
    {
        "name": "generate_report",
        "description": (
            "Generate a complete appraisal report in markdown or PDF format. Includes executive summary, "
            "road description, corridor context, traffic analysis, CBA results, sensitivity analysis, "
            "equity assessment, risk assessment, and recommendation. Call this as the final step."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "description": "Report format: 'markdown' or 'pdf' or 'both' (default: 'both')",
                    "enum": ["markdown", "pdf", "both"],
                    "default": "both",
                },
            },
            "required": [],
        },
    },
]


# --- Tool Execution Dispatcher ---

def execute_tool(tool_name: str, tool_input: dict) -> dict[str, Any]:
    """
    Execute a tool and return its result.

    Args:
        tool_name: Name of the tool to execute
        tool_input: Input parameters for the tool

    Returns:
        Dict with 'result' (the data) and optionally 'map' (Folium map object),
        or 'error' string on failure.
    """
    try:
        if tool_name == "search_road":
            return _exec_search_road(tool_input)
        elif tool_name == "find_facilities":
            return _exec_find_facilities(tool_input)
        elif tool_name == "forecast_traffic":
            return _exec_forecast_traffic(tool_input)
        elif tool_name == "run_cba":
            return _exec_run_cba(tool_input)
        elif tool_name == "run_sensitivity":
            return _exec_run_sensitivity(tool_input)
        elif tool_name == "create_map":
            return _exec_create_map(tool_input)
        elif tool_name == "validate_inputs":
            return _exec_validate_inputs(tool_input)
        elif tool_name == "calculate_equity":
            return _exec_calculate_equity(tool_input)
        elif tool_name == "generate_report":
            return _exec_generate_report(tool_input)
        else:
            return {"error": f"Unknown tool: {tool_name}"}
    except Exception as e:
        return {"error": f"Tool '{tool_name}' failed: {str(e)}\n{traceback.format_exc()}"}


# --- Individual Tool Implementations ---

def _old_road_upkeep(tool_input: dict) -> dict[str, float]:
    """The old road's upkeep from a request; a repair's year or cost without the other is refused by run_cba."""
    routine = tool_input.get("old_road_routine_per_km_year")
    given = {"routine_annual": MAINTENANCE_COSTS["without_project"]["routine_annual"] if routine is None else routine}
    if tool_input.get("old_road_repair_per_km") == 0:
        return given
    for key in ("repair_per_km", "repair_year", "repair_every_years"):
        if tool_input.get(f"old_road_{key}") is not None:
            given[key] = tool_input[f"old_road_{key}"]
    return given


def _new_road(tool_input: dict) -> dict:
    """The arguments of run_cba for the road after the works; what the request leaves out is refused."""
    if tool_input.get("finished_surface") == "gravel" and tool_input.get("road_type") == "dual_carriageway":
        raise ValueError("a gravel dual carriageway cannot be appraised")
    return {"road_type": tool_input.get("road_type", "two_lane_paved")} | new_road_arguments(
        tool_input.get("finished_surface"), gravel_iri=tool_input.get("gravel_iri"),
        gravel_routine=tool_input.get("gravel_routine_per_km_year"), regravel_per_km=tool_input.get("regravel_per_km"),
        regravel_every_years=tool_input.get("regravel_every_years"))


def _assumed(tool_input: dict, *, discounted: bool = True) -> str:
    """One line naming each standard value used because the request did not give one, or nothing."""
    used = []
    if discounted and tool_input.get("discount_rate") is None:
        used.append(f"discount rate {EOCK:.1%}")
    if discounted and tool_input.get("old_road_routine_per_km_year") is None:
        used.append(f"routine upkeep of the old road ${MAINTENANCE_COSTS['without_project']['routine_annual']:,} per km a year")
    if discounted and tool_input.get("old_road_repair_per_km") is None:
        used.append("no big repair of the old road if nothing is built")
    if tool_input.get("road_type") is None:
        lanes = "two_lane_gravel" if tool_input.get("finished_surface") == "gravel" else "two_lane_paved"
        used.append(f"two lanes, which carry {ROAD_CAPACITY[lanes]:,} vehicles a day")
    if tool_input.get("construction_years") is None:
        used.append(f"construction period {DEFAULT_CONSTRUCTION_YEARS} years")
    if tool_input.get("analysis_period") is None:
        used.append(f"analysis period {ANALYSIS_PERIOD} years")
    return f"\n  Not given, so assumed: {'; '.join(used)}" if used else ""


def _fixed_here() -> str:
    """One line naming the standard values that the chat tools always use, because they take no input for them."""
    mix = ", ".join(f"{name.replace('_', ' ')} {share:.0%}" for name, share in DEFAULT_VEHICLE_SPLIT.items())
    return (f"\n  Standard values always used in this chat: vehicle mix ({mix}) and the operating costs of a road today "
            f"with an IRI of {ROUGH_IRI:g} m/km. A surveyed vehicle mix or road condition can be entered only in the app's form")


def _congestion(forecast: dict) -> str:
    """One line on the traffic filling the road, or nothing."""
    said = describe_congestion(forecast)
    return f"\n  Tell the user: {said}" if said else ""


def _exec_search_road(tool_input: dict) -> dict:
    road_name = tool_input["road_name"]

    from skills.road_database import search_roads, get_road_by_id

    matches = search_roads(road_name, limit=10)
    if not matches:
        return {
            "result": {"found": False, "road_name": road_name},
            "summary": f"Could not find '{road_name}' in the local UNRA database. "
                       f"Try a different name or road reference (e.g. 'A109', 'C194').",
        }

    # Use the top match
    best = matches[0]
    road_record = get_road_by_id(best["id"])
    if not road_record:
        return {
            "result": {"found": False, "road_name": road_name},
            "summary": f"Road '{best['name']}' found in index but could not load geometry.",
        }

    # Build road_data in the format expected by all downstream consumers
    surface_types = [s.strip() for s in (road_record["surface"] or "unknown").split(",")]
    road_data = {
        "road_name": road_record["name"],
        "name": road_record["name"],
        "found": True,
        "source": "unra_local",
        "total_length_km": road_record["length_km"],
        "segment_count": road_record["segment_count"],
        "center": road_record["center"],
        "bbox": road_record["bbox"],
        "attributes": {
            "surface_types": surface_types,
            "highway_types": [road_record.get("unra_class_raw") or road_record["highway_class"]],
            "avg_width_m": None,
            "lanes": [road_record["lanes"]] if road_record.get("lanes") else [],
            "names_found": [road_record["name"]],
        },
        "segments": [{
            "osm_id": road_record["id"],
            "name": road_record["name"],
            "highway_type": road_record.get("unra_class_raw") or road_record["highway_class"],
            "surface": road_record["surface"] or "unknown",
            "width": "unknown",
            "lanes": road_record.get("lanes") or "unknown",
            "length_km": road_record["length_km"],
            "coordinates": road_record["coordinates"],
        }],
        "coordinates_all": road_record["coordinates"],
    }

    # List other matches for the agent's awareness
    other_matches = ""
    if len(matches) > 1:
        others = [f"  - {m['name']} ({m['length_km']}km)" for m in matches[1:5]]
        other_matches = "\nOther matches:\n" + "\n".join(others)

    summary = (
        f"**{road_record['name']}**\n"
        f"- Total length: {road_record['length_km']} km\n"
        f"- Surface: {road_record['surface'] or 'unknown'}\n"
        f"- Road class: {road_record.get('unra_class') or road_record['highway_class']}\n"
        f"- Road ref: {road_record.get('road_ref') or 'N/A'}\n"
        f"- Source: Local UNRA database"
        f"{other_matches}"
    )

    return {
        "result": road_data,
        "summary": f"Found {road_record['name']}: {road_record['length_km']}km, "
                   f"{road_record['segment_count']} segment(s).\n{summary}",
        "_road_data": road_data,
    }


def _exec_find_facilities(tool_input: dict) -> dict:
    bbox = tool_input["bbox"]
    buffer_km = tool_input.get("buffer_km", 3.0)

    facilities_data = find_facilities(bbox, buffer_km=buffer_km)
    summary = get_facilities_summary(facilities_data)

    return {
        "result": _truncate_facilities(facilities_data),
        "summary": summary,
        "_facilities_data": facilities_data,  # Full data for map
    }


def _exec_forecast_traffic(tool_input: dict) -> dict:
    result = forecast_traffic(
        base_adt=tool_input["base_adt"],
        growth_rate=tool_input.get("growth_rate"),
        road_length_km=tool_input["road_length_km"],
        construction_years=tool_input.get("construction_years", DEFAULT_CONSTRUCTION_YEARS),
        analysis_period=tool_input.get("analysis_period", ANALYSIS_PERIOD),
        road_type=tool_input.get("road_type", "two_lane_paved"),
    )

    # Truncate yearly data for API response
    return {
        "result": _truncate_traffic(result),
        "summary": (
            f"Traffic forecast: Base ADT={result['base_adt']}, "
            f"Final year ADT={result['summary']['final_year_adt']}, "
            f"Growth={result['growth_rate']:.1%}, "
            f"Capacity warnings: {result['summary']['years_with_capacity_issues']}{_congestion(result)}"
            f"{_assumed(tool_input, discounted=False)}"
        ),
        "_full_result": result,
    }


def _exec_run_cba(tool_input: dict) -> dict:
    result = run_cba(
        road_length_km=tool_input["road_length_km"],
        construction_cost_total=tool_input["construction_cost_total"],
        base_adt=tool_input["base_adt"],
        growth_rate=tool_input.get("growth_rate"),
        construction_years=tool_input.get("construction_years", DEFAULT_CONSTRUCTION_YEARS),
        analysis_period=tool_input.get("analysis_period", ANALYSIS_PERIOD),
        discount_rate=tool_input.get("discount_rate", EOCK),
        maintenance_without=_old_road_upkeep(tool_input),
        **_new_road(tool_input),
    )

    # Truncate for API
    return {
        "result": _truncate_cba(result),
        "summary": (
            f"CBA Results:\n"
            f"  NPV: ${result['npv']:,.0f}\n"
            f"  EIRR: {result['summary']['eirr_pct']}%\n"
            f"  BCR: {result['bcr']:.2f}\n"
            f"  FYRR: {result['summary']['fyrr_pct']}%\n"
            f"  NPV/km: ${result['npv_per_km']:,.0f}\n"
            f"  Recommendation: {result['summary']['recommendation']}\n"
            f"  {describe_new_road(result['new_road'])}"
            f"{_assumed(tool_input)}{_fixed_here()}"
            f"{_congestion(result['traffic_forecast'])}"
        ),
        "_full_result": result,
    }


def _exec_run_sensitivity(tool_input: dict) -> dict:
    base_inputs = {
        "road_length_km": tool_input["road_length_km"],
        "construction_cost_total": tool_input["construction_cost_total"],
        "base_adt": tool_input["base_adt"],
        "growth_rate": tool_input.get("growth_rate"),
        "construction_years": tool_input.get("construction_years", DEFAULT_CONSTRUCTION_YEARS),
        "analysis_period": tool_input.get("analysis_period", ANALYSIS_PERIOD),
        "discount_rate": tool_input.get("discount_rate", EOCK),
        "maintenance_without": _old_road_upkeep(tool_input),
        **_new_road(tool_input),
    }
    variables = tool_input.get("variables_to_test")

    result = run_sensitivity_analysis(base_inputs, variables)

    return {
        "result": result,
        "summary": (
            f"Sensitivity Analysis:\n"
            f"  Base NPV: ${result['base_case']['npv']:,.0f}\n"
            f"  Most sensitive to: {result['summary']['most_sensitive_variable']}\n"
            f"  Viable under all scenarios: {result['summary']['viable_under_all_scenarios']}\n"
            f"  Risk: {result['summary']['risk_assessment']}\n"
            f"  Switching values: {json.dumps(result['switching_values'], indent=2)}\n"
            f"  {describe_new_road(result['new_road'])}"
            f"{_assumed(tool_input)}{_fixed_here()}"
        ),
    }


def _exec_create_map(tool_input: dict) -> dict:
    road_data = tool_input["road_data"]
    facilities_data = tool_input.get("facilities_data")
    if not any(segment.get("coordinates") for segment in road_data.get("segments", [])):
        raise ValueError("no map was made: the road has no coordinates. Search for the road first.")

    shown = sum(len(items) for items in (facilities_data or {}).get("facilities", {}).values())
    road_map = create_road_map(road_data, facilities_data)

    return {
        "result": {"map_created": True, "facilities_shown": shown},
        "summary": f"Interactive map created showing the road and {shown} facilities.",
        "map": road_map,
    }


def _exec_validate_inputs(tool_input: dict) -> dict:
    warnings = []
    info = []

    cost_per_km = tool_input.get("construction_cost_per_km")
    base_adt = tool_input.get("base_adt")
    growth_rate = tool_input.get("growth_rate")
    road_type = tool_input.get("road_type", "gravel_to_paved_rural")
    iri = tool_input.get("iri")

    # Validate construction cost
    if cost_per_km is not None:
        benchmarks = CONSTRUCTION_COST_BENCHMARKS.get(road_type, {})
        if benchmarks:
            if cost_per_km < benchmarks.get("low", 0):
                warnings.append(
                    f"Construction cost (${cost_per_km:,.0f}/km) is below the typical "
                    f"low range for {road_type} (${benchmarks['low']:,.0f}/km). "
                    "This may be unrealistically low."
                )
            elif cost_per_km > benchmarks.get("high", float("inf")):
                warnings.append(
                    f"Construction cost (${cost_per_km:,.0f}/km) exceeds the typical "
                    f"high range for {road_type} (${benchmarks['high']:,.0f}/km). "
                    "Verify this is correct."
                )
            else:
                info.append(
                    f"Construction cost (${cost_per_km:,.0f}/km) is within the typical "
                    f"range for {road_type} (${benchmarks['low']:,.0f}-${benchmarks['high']:,.0f}/km)."
                )

    # Validate ADT
    if base_adt is not None:
        if base_adt < 50:
            warnings.append(
                f"ADT of {base_adt} is very low. Verify this is correct — "
                "most roads considered for investment have ADT > 200."
            )
        elif base_adt > 30000:
            warnings.append(
                f"ADT of {base_adt:,.0f} is very high for a single road. "
                "Verify this is not a multi-road corridor aggregate."
            )
        else:
            info.append(f"ADT of {base_adt:,.0f} is plausible.")

    # Validate growth rate
    if growth_rate is not None:
        if growth_rate < 0.01:
            warnings.append(
                f"Growth rate of {growth_rate:.1%} is below 1%. "
                f"{RECENT_ECONOMIC_GROWTH} ({RECENT_ECONOMIC_GROWTH_SOURCE})."
            )
        elif growth_rate > 0.07:
            warnings.append(
                f"Growth rate of {growth_rate:.1%} exceeds 7%. "
                "This is aggressive — verify with traffic study data."
            )
        else:
            info.append(f"Growth rate of {growth_rate:.1%} is between 1% and 7%.")

    # Validate IRI
    if iri is not None:
        if iri < 2:
            warnings.append(f"IRI of {iri} m/km is unusually smooth for Uganda conditions.")
        elif iri > 25:
            warnings.append(f"IRI of {iri} m/km exceeds typical range. Road may be impassable.")
        else:
            info.append(f"IRI of {iri} m/km noted.")

    return {
        "result": {
            "valid": len(warnings) == 0,
            "warnings": warnings,
            "info": info,
        },
        "summary": (
            "All inputs look reasonable."
            if not warnings
            else "Input validation warnings:\n" + "\n".join(f"- {w}" for w in warnings)
        ),
    }


def _exec_calculate_equity(tool_input: dict) -> dict:
    road_data = tool_input.get("road_data", {})
    facilities_data = tool_input.get("facilities_data")
    cba_results = tool_input.get("cba_results")

    result = calculate_equity_score(
        road_data=road_data,
        facilities_data=facilities_data,
        population_data=None,
        cba_results=cba_results,
    )

    summary = get_equity_summary(result)
    return {
        "result": result,
        "summary": summary,
        "_equity_results": result,
    }


def _exec_generate_report(tool_input: dict) -> dict:
    fmt = tool_input.get("format", "both")

    # This tool uses agent state data, injected by the orchestrator
    road_data = tool_input.get("_road_data")
    facilities_data = tool_input.get("_facilities_data")
    cba_results = tool_input.get("_cba_results")
    sensitivity_results = tool_input.get("_sensitivity_results")
    equity_results = tool_input.get("_equity_results")

    result = {}

    if fmt in ("markdown", "both"):
        md = generate_report_markdown(
            road_data=road_data,
            facilities_data=facilities_data,
            population_data=None,
            cba_results=cba_results,
            sensitivity_results=sensitivity_results,
            equity_results=equity_results,
        )
        result["markdown"] = md

    if fmt in ("pdf", "both"):
        try:
            pdf_bytes = generate_report_pdf(
                road_data=road_data,
                facilities_data=facilities_data,
                population_data=None,
                cba_results=cba_results,
                sensitivity_results=sensitivity_results,
                equity_results=equity_results,
            )
            result["pdf_generated"] = True
            result["_pdf_bytes"] = pdf_bytes
        except Exception as e:
            result["pdf_generated"] = False
            result["pdf_error"] = str(e)

    summary = get_report_summary(cba_results, sensitivity_results, equity_results)
    return {
        "result": {k: v for k, v in result.items() if k != "_pdf_bytes"},
        "summary": summary,
        "_report_data": result,
    }


# --- Truncation Helpers ---

def _truncate_facilities(data: dict) -> dict:
    """Truncate facility data for API response (keep counts, drop individual items)."""
    truncated = {
        "total_count": data["total_count"],
        "buffer_km": data.get("buffer_km"),
        "by_category": {
            cat: len(items) for cat, items in data.get("facilities", {}).items()
        },
    }
    return truncated


def _truncate_traffic(data: dict) -> dict:
    """Truncate traffic forecast — keep summary + first/last 3 years."""
    yearly = data.get("yearly", [])
    truncated_yearly = yearly[:3] + yearly[-3:] if len(yearly) > 6 else yearly

    return {
        "summary": data["summary"],
        "growth_rate": data["growth_rate"],
        "capacity": data["capacity"],
        "capacity_warnings": data.get("capacity_warnings", []),
        "yearly_sample": truncated_yearly,
    }


def _truncate_cba(data: dict) -> dict:
    """Truncate CBA — keep summary metrics + first/last years of cashflows."""
    cashflows = data.get("yearly_cashflows", [])
    truncated_cf = cashflows[:3] + cashflows[-3:] if len(cashflows) > 6 else cashflows

    return {
        "npv": data["npv"],
        "eirr": data["eirr"],
        "bcr": data["bcr"],
        "fyrr": data["fyrr"],
        "npv_per_km": data["npv_per_km"],
        "discount_rate": data["discount_rate"],
        "analysis_period": data["traffic_forecast"]["analysis_period"],
        "old_road_upkeep": data["old_road_upkeep"],
        "economic_construction_cost": data["economic_construction_cost"],
        "pv_benefits": data["pv_benefits"],
        "pv_costs": data["pv_costs"],
        "summary": data["summary"],
        "yearly_cashflows_sample": truncated_cf,
        "traffic_summary": data.get("traffic_forecast", {}).get("summary", {}),
    }
