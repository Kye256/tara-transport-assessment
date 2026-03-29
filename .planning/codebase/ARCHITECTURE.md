# Architecture

**Analysis Date:** 2026-03-29

## Pattern Overview

**Overall:** Multi-layer agent-orchestrated system with separate concerns for data gathering, analysis, visualization, and UI.

**Key Characteristics:**
- Agent-driven orchestration (Claude Opus 4.6) coordinates all analysis via a tool_use loop
- Decoupled skill modules (road lookup, facilities, population) fetch data independently
- Analysis engines (CBA, traffic, equity) are pure functions with no side effects
- Dash web framework provides interactive 7-step wizard UI with persistent maps
- Video pipeline processes dashcam footage for road condition assessment
- Output layer handles map rendering, chart generation, and PDF reports

## Layers

**Presentation (UI):**
- Purpose: Interactive web interface for the 7-step road appraisal wizard
- Location: `app.py`
- Contains: Dash callbacks, step builders, form components, map/chart rendering
- Depends on: `config/parameters.py`, `agent/orchestrator.py`, `output/maps.py`, `output/charts.py`, `video/datasets.py`
- Used by: End users via web browser (port 8050)

**Orchestration:**
- Purpose: Agent loop that manages the appraisal workflow, calls tools, and maintains conversation state
- Location: `agent/orchestrator.py`, `agent/tools.py`, `agent/prompts.py`
- Contains: Agent state machine, tool definitions (11 tools), tool dispatcher, system prompts
- Depends on: All skill modules, all analysis engines, Anthropic API client
- Used by: UI callbacks, CLI scripts

**Skills (Data Gathering):**
- Purpose: Fetch road, facilities, population, and condition data from external sources
- Location: `skills/`
- Contains:
  - `road_database.py` - Local road network lookup (GeoJSON, ~738 Uganda roads)
  - `osm_lookup.py` - Road search via Overpass API
  - `osm_facilities.py` - Facility search (health, education, market, water, transport, worship)
  - `worldpop.py` - Population density and poverty estimates
  - `dashcam.py` - Upload and process dashcam media
  - `kontur_population.py` - Alternative population source
- Depends on: Overpass API, WorldPop rasters, local GeoJSON
- Used by: Orchestrator tools, agent

**Analysis Engines:**
- Purpose: Core economic and transport analysis algorithms
- Location: `engine/`
- Contains:
  - `traffic.py` - Traffic forecasting with growth rate, vehicle split, generated traffic
  - `cba.py` - Cost-benefit analysis (NPV, EIRR, BCR, FYRR, year-by-year cashflows)
  - `sensitivity.py` - Sensitivity analysis (tornado charts, scenario testing, switching values)
  - `equity.py` - Equity scoring (accessibility, population benefit, poverty impact, facility access)
  - `deterioration.py` - Road condition deterioration modeling and IRI prediction
- Depends on: `config/parameters.py` (economic parameters, vehicle classes, benchmarks)
- Used by: Orchestrator tools

**Video Processing:**
- Purpose: Extract road condition from dashcam footage
- Location: `video/`
- Contains:
  - `video_pipeline.py` - Main orchestrator (frame extraction, GPS matching, assessment)
  - `video_frames.py` - Extract frames from clips
  - `gps_utils.py` - Parse GPX, match frames to GPS locations
  - `vision_assess.py` - Claude Vision API prompting for road condition
  - `video_map.py` - GeoJSON generation from condition assessments
  - `intervention.py` - Recommend interventions per section
  - `equity.py` - Equity narrative generation from video data
  - `datasets.py` - Scan available video datasets
- Depends on: Claude Vision API, GPX parsing, OpenCV (frame extraction)
- Used by: Orchestrator, UI step 2

**Output Generation:**
- Purpose: Render results as maps, charts, and reports
- Location: `output/`
- Contains:
  - `maps.py` - Dash-leaflet map rendering (roads, facilities, condition overlays)
  - `charts.py` - Plotly chart generation (tornado, waterfall, cashflow, traffic, scenarios)
  - `report.py` - Markdown and PDF report generation
- Depends on: Analysis results, dash-leaflet, plotly, markdown libraries
- Used by: UI, orchestrator

**Configuration:**
- Purpose: Centralize all Uganda-calibrated parameters
- Location: `config/parameters.py`
- Contains: EOCK (12%), vehicle classes, VOC/VoT/accident rates, construction benchmarks, road capacity, IRI benchmarks, sensitivity defaults
- Used by: All analysis engines, UI defaults

## Data Flow

**7-Step Appraisal Flow (User Perspective):**

1. **Road Selection** → `app.py` → `skills/road_database.py` (local lookup)
2. **Video Upload** → `app.py` → `video/video_pipeline.py` → Vision API → condition GeoJSON
3. **Traffic Input** → User enters ADT/growth rate
4. **Cost Input** → User enters construction cost/period
5. **Analysis Run** → `app.py` calls `agent/orchestrator.py` → tool loop begins
6. **Tool Sequence** (orchestrated by Opus 4.6):
   - `search_road()` → `skills/osm_lookup.py`
   - `find_facilities()` → `skills/osm_facilities.py`
   - `get_population()` → `skills/worldpop.py`
   - `create_map()` → `output/maps.py`
   - `forecast_traffic()` → `engine/traffic.py`
   - `run_cba()` → `engine/cba.py` (internally calls traffic forecasting)
   - `run_sensitivity()` → `engine/sensitivity.py`
   - `calculate_equity()` → `engine/equity.py`
   - `analyze_dashcam()` → `video/vision_assess.py` (if video provided)
   - `generate_report()` → `output/report.py`
7. **Results Display** → Maps, charts, tables rendered in Dash
8. **Report Download** → PDF from `output/report.py`

**Internal Agent Loop (Orchestrator):**

```
1. User message → agent_state["messages"]
2. Client calls API with messages + tool definitions
3. If stop_reason == "tool_use":
   a. Extract tool_use blocks from response
   b. For each tool_use block:
      - Call execute_tool() → routes to skill/engine module
      - Get result with summary + data
      - Append tool_result to messages
   c. Append results to agent_state["messages"]
   d. Loop back to step 2
4. If stop_reason == "end_turn":
   a. Extract text from response
   b. Return response_text, agent_state, maps_collected
   c. UI renders results and updates step indicator
```

**State Management:**

Agent state persists across message calls:
```python
{
    "messages": [...],           # Conversation history
    "tools": [tool_definitions], # 11 tool schemas
    "system_prompt": SYSTEM_PROMPT,
    "model": "claude-opus-4-6",
    "road_data": {...},          # From search_road
    "facilities_data": {...},    # From find_facilities
    "population_data": {...},    # From get_population
    "cba_results": {...},        # From run_cba
    "sensitivity_results": {...},# From run_sensitivity
    "equity_results": {...},     # From calculate_equity
    "condition_data": {...},     # From analyze_dashcam or video pipeline
    "report_pdf": ...,           # From generate_report
    "maps": [...]                # Collected maps
}
```

## Key Abstractions

**Road:**
- Purpose: Logical road with geometry and attributes
- Examples: `skills/road_database.py` (merged segments), `skills/osm_lookup.py` (search results)
- Pattern: GeoJSON-based, with properties (name, length_km, surface, lanes, bbox, segments)

**Facilities:**
- Purpose: Health, education, market, water, transport, worship amenities
- Examples: `skills/osm_facilities.py` (queries), `output/maps.py` (renders)
- Pattern: List of feature dicts with category, name, location, distance to road

**Traffic Forecast:**
- Purpose: Year-by-year ADT with vehicle split, generated traffic, capacity warnings
- Examples: `engine/traffic.py`
- Pattern: Dict with yearly_forecasts (list of year dicts), vehicle_km, warnings

**CBA Results:**
- Purpose: Complete economic analysis of road investment
- Examples: `engine/cba.py`
- Pattern: Dict with NPV, EIRR, BCR, FYRR, cashflows (list), year-by-year breakdown, summary

**Condition Assessment:**
- Purpose: Road surface condition from video or manual entry
- Examples: `video/vision_assess.py` (frame assessment), `video/video_map.py` (GeoJSON)
- Pattern: Dict per frame with surface_type, condition_class, iri_estimate, distress_types, activity_profile

**Equity Score:**
- Purpose: Multi-dimensional assessment of project benefits to population
- Examples: `engine/equity.py`
- Pattern: Dict with overall score (0-100), subscores (accessibility, population, poverty, facility access), narrative

## Entry Points

**Web UI:**
- Location: `app.py`
- Triggers: Browser request to localhost:8050
- Responsibilities:
  - Render 7-step wizard
  - Manage form inputs (road, traffic, costs)
  - Call agent orchestrator on analysis run
  - Display maps, charts, results
  - Trigger PDF download

**CLI/Script Entry:**
- Location: `scripts/build_road_database.py`, `scripts/enrich_road_database.py`
- Triggers: `python scripts/build_road_database.py`
- Responsibilities: Pre-process GeoJSON road network, merge segments, cache

**Video Pipeline:**
- Location: `video/video_pipeline.py`, `video/run_all.py`
- Triggers: `python video/run_all.py` or programmatic call from UI
- Responsibilities: Process dashcam footage, extract frames, assess condition, generate GeoJSON

## Error Handling

**Strategy:** Graceful degradation — missing data returns defaults, API failures emit progress events, exceptions caught and logged.

**Patterns:**

1. **API Retries:**
   - Overpass (OSM): Retries with backoff (10 attempts)
   - WorldPop: Handles 404 with fallback
   - Claude Vision: 2 attempts per frame with JSON fallback

2. **Missing Data:**
   - Road not found: Return empty result, UI prompts user
   - Facilities empty: Continue analysis without facilities
   - Population unavailable: Use default density estimates

3. **Input Validation:**
   - UI form validation (min/max constraints)
   - Agent validates inputs before analysis
   - CBA checks for reasonable cost/km against benchmarks

4. **Exceptions:**
   - Video frame extraction: Catches MemoryError, OverflowError (size guards)
   - GeoJSON parsing: Skips malformed features
   - CBA EIRR calculation: Returns None if non-convergent

## Cross-Cutting Concerns

**Logging:**
- Strategy: Python logging module (configured in modules)
- Levels: DEBUG (frame details), INFO (tool execution), ERROR (API failures)
- No log persistence (console/stdout only)

**Validation:**
- Input validation: Form constraints in UI, agent pre-checks
- Output validation: CBA verifies NPV calculation, traffic checks capacity limits
- Data validation: Road GeoJSON validated on load, facilities bbox checks

**Authentication:**
- Anthropic API: ANTHROPIC_API_KEY env var required
- No user authentication (single-user web app)
- External APIs (OSM, WorldPop) are public

**Configuration:**
- Centralized in `config/parameters.py` (no hardcoded values)
- Uganda-specific defaults (EOCK 12%, 3.5% traffic growth, vehicle classes)
- Can be overridden by user input in UI or tool parameters

---

*Architecture analysis: 2026-03-29*
