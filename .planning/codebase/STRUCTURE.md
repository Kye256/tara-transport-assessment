# Codebase Structure

**Analysis Date:** 2026-03-29

## Directory Layout

```
tara-transport-assessment/
├── app.py                          # Main Dash application (7-step wizard UI)
├── config/
│   └── parameters.py              # Uganda-calibrated parameters (EOCK, costs, benchmarks)
├── skills/
│   ├── road_database.py           # Local road network lookup (~738 Uganda roads)
│   ├── osm_lookup.py              # OpenStreetMap road search (Overpass API)
│   ├── osm_facilities.py          # Facility search (health, education, market, etc.)
│   ├── worldpop.py                # Population & poverty data (WorldPop rasters)
│   ├── dashcam.py                 # Dashcam media processing (upload, base64)
│   └── kontur_population.py       # Alternative population source (unused fallback)
├── engine/
│   ├── traffic.py                 # Traffic forecasting (ADT growth, vehicle split)
│   ├── cba.py                     # Cost-benefit analysis (NPV, EIRR, BCR, FYRR)
│   ├── sensitivity.py             # Sensitivity analysis (tornado, scenarios, switching)
│   ├── equity.py                  # Equity scoring (accessibility, poverty, facility access)
│   └── deterioration.py           # Road deterioration modeling (IRI prediction)
├── agent/
│   ├── orchestrator.py            # Agent loop (Opus 4.6, tool_use management)
│   ├── tools.py                   # Tool definitions & dispatcher
│   └── prompts.py                 # System prompt & validation templates
├── output/
│   ├── maps.py                    # Dash-leaflet map rendering
│   ├── charts.py                  # Plotly chart generation (tornado, waterfall, etc.)
│   └── report.py                  # Markdown & PDF report generation
├── video/
│   ├── video_pipeline.py          # Main orchestrator (frames → GPS → assessment)
│   ├── video_frames.py            # Extract frames from video clips
│   ├── gps_utils.py               # Parse GPX, match frames to GPS locations
│   ├── vision_assess.py           # Claude Vision API road condition assessment
│   ├── video_map.py               # GeoJSON generation from assessments
│   ├── intervention.py            # Intervention recommendations per section
│   ├── equity.py                  # Equity narrative from video data
│   ├── datasets.py                # Scan available video datasets
│   ├── run_all.py                 # CLI entry for video pipeline
│   └── test_pipeline.py           # Pipeline validation (12 checks)
├── data/
│   ├── uganda_main_roads.geojson  # Base road network (738 roads)
│   ├── uganda_main_roads_enriched.geojson # With population/surface data
│   ├── videos/                    # Demo video datasets
│   │   ├── demo1_kira_kasangati/
│   │   ├── 13-Feb-2026/
│   │   └── Screenshots/
│   └── travel_times/              # Precomputed travel times (unused in this build)
├── scripts/
│   ├── build_road_database.py     # Create road network from raw GeoJSON
│   └── enrich_road_database.py    # Add population/surface attributes
├── assets/
│   ├── tara.css                   # Dash styling (fonts, colors, layout)
│   └── icons/                     # UI icons (optional)
├── .planning/
│   └── codebase/                  # This analysis (ARCHITECTURE.md, STRUCTURE.md, etc.)
└── tests/                         # Unit tests (minimal coverage)
```

## Directory Purposes

**app.py:**
- Purpose: Main Dash web application
- Contains: 7-step wizard layout, callbacks for form inputs/analysis, step indicator, result rendering
- Key files: Imports from `config/`, `skills/`, `agent/`, `output/`, `video/`

**config/**
- Purpose: Centralize all Uganda-specific economic and engineering parameters
- Contains: EOCK (12%), vehicle classes (Cars, Buses_LGV, HGV, Semi_Trailers), VOC/VoT/accident rates by class, construction cost benchmarks, maintenance costs, road capacity, IRI benchmarks, sensitivity defaults
- Key files: `config/parameters.py` (imported by all analysis modules)

**skills/**
- Purpose: Data gathering from external and local sources
- Contains: Road lookup (local + OSM), facility search, population data, dashcam processing
- Pattern: Each module exports 2-3 public functions (search_X, find_X, get_X) and 1-2 summary functions
- Key files:
  - `road_database.py` - Loads merged road segments from GeoJSON cache
  - `osm_lookup.py` - Queries Overpass API with fallback to Nominatim
  - `osm_facilities.py` - Searches 6 facility categories with retry logic
  - `worldpop.py` - Fetches population density GeoTIFFs via rasterio

**engine/**
- Purpose: Pure analysis functions with no side effects
- Contains: Traffic forecasting, CBA cashflow calculation, sensitivity scenarios, equity scoring, deterioration modeling
- Pattern: Each module has 1-2 main functions (forecast_traffic, run_cba, etc.) + helper functions for sub-calculations
- Key files:
  - `cba.py` - Most complex: handles construction phasing, vehicle-class breakdown, maintenance accrual
  - `traffic.py` - Base for CBA, includes generated traffic calculation
  - `sensitivity.py` - Tests multiple variables, builds scenario dicts, finds switching values

**agent/**
- Purpose: Claude Opus 4.6 orchestration
- Contains: Agent state machine, 11 tool definitions, tool dispatcher, system prompt
- Pattern: Synchronous Anthropic client (compatible with Dash callbacks)
- Key files:
  - `orchestrator.py` - Main agent loop (MAX_ITERATIONS=10)
  - `tools.py` - Tool definitions + execute_tool dispatcher
  - `prompts.py` - System prompt (9 capabilities, 7-step process), validation templates

**output/**
- Purpose: Visualization and report generation
- Contains: Map rendering (dash-leaflet), chart generation (Plotly), report markdown & PDF
- Key files:
  - `maps.py` - Road polylines, facility markers, condition overlays
  - `charts.py` - Tornado (sensitivity), waterfall (NPV), cashflow, traffic growth, scenario comparison
  - `report.py` - Markdown generation + HTML-to-PDF conversion (reportlab)

**video/**
- Purpose: Dashcam footage processing
- Contains: Frame extraction, GPS matching, Vision API assessment, GeoJSON generation, intervention recommendations
- Pattern: Pipeline orchestrator calls submodules in sequence
- Key files:
  - `video_pipeline.py` - Main flow: extract frames → match GPS → assess each → generate GeoJSON
  - `vision_assess.py` - Sends frame + prompt to Claude Vision, parses JSON response
  - `video_map.py` - Converts assessments to GeoJSON features with section breakpoints
  - `intervention.py` - Recommends surface treatment per section based on condition

**data/**
- Purpose: Static data assets
- Contains: Road network GeoJSON, demo video clips with GPX tracks, travel time matrices
- Key files:
  - `uganda_main_roads.geojson` - 738 merged road segments from HOT Export
  - `uganda_main_roads_enriched.geojson` - With population_5km, surface_predicted, urban_pct fields
  - `videos/demo1_kira_kasangati/` - Demo footage + GPX for Kira-Kasangati-Matugga project

**scripts/**
- Purpose: Data preparation and preprocessing
- Contains: Road database builder (merge segments, calculate stats), enricher (add population/surface)
- Key files:
  - `build_road_database.py` - Loads raw GeoJSON, groups by (name, highway class), generates IDs
  - `enrich_road_database.py` - Adds WorldPop population_5km, surface prediction, urban pct

**assets/**
- Purpose: Static web assets
- Contains: CSS styling (fonts, colors, layout), optional icons
- Key files:
  - `tara.css` - Defines .tara-* classes (metric, card, button, step-bar, etc.)

## Key File Locations

**Entry Points:**
- `app.py`: Dash application entry (run with `venv/bin/python app.py`)
- `video/run_all.py`: Video pipeline CLI
- `scripts/build_road_database.py`: Data prep script

**Configuration:**
- `config/parameters.py`: All default values, constants, benchmarks

**Core Logic by Domain:**
- Road data: `skills/road_database.py`, `skills/osm_lookup.py`
- Traffic: `engine/traffic.py`
- Economics: `engine/cba.py`
- Equity: `engine/equity.py`
- Video: `video/video_pipeline.py`
- Maps: `output/maps.py`
- Reports: `output/report.py`

**Agent System:**
- `agent/orchestrator.py`: Agent loop
- `agent/tools.py`: Tool dispatcher
- `agent/prompts.py`: System prompt

**Testing:**
- `video/test_pipeline.py`: 12-check validation suite

## Naming Conventions

**Files:**
- `snake_case.py` for all modules
- `*_pipeline.py` for orchestrators
- `*_assess.py` for assessment functions
- `*_utils.py` for helpers
- `test_*.py` for test files

**Directories:**
- `engine/` for analysis algorithms
- `skills/` for data-gathering modules
- `output/` for rendering/reporting
- `config/` for parameters
- `agent/` for orchestration
- `video/` for video processing
- `data/` for static assets

**Functions:**
- `search_*()` for road/data searches
- `find_*()` for facility/location searches
- `get_*()` for data retrieval
- `run_*()` for analysis execution
- `forecast_*()` for predictions
- `calculate_*()` for computations
- `create_*()` for generation
- `_*()` prefix for private/internal functions

**Variables:**
- `road_data`, `facilities_data`, `population_data` for module outputs
- `cba_results`, `sensitivity_results`, `equity_results` for analysis outputs
- `agent_state` for orchestrator state dict
- `tool_use_id` for tool use blocks
- `bbox` for bounding boxes (south, north, west, east)

**Classes:**
- No classes defined (functional architecture)
- Exceptions: Custom error classes not used (simple string errors)

## Where to Add New Code

**New Feature (Analysis):**
- Create module in `engine/` (e.g., `engine/new_analysis.py`)
- Export function `run_new_analysis(params...) → dict`
- Import and call from `agent/tools.py`
- Add tool definition to `TOOL_DEFINITIONS` in `agent/tools.py`
- Add execution logic to `execute_tool()` dispatcher in `agent/tools.py`

**New Data Source (Skill):**
- Create module in `skills/` (e.g., `skills/new_source.py`)
- Export 2-3 functions: `search_*()` or `get_*()`, plus `*_summary()` for text output
- Import from `agent/tools.py`
- Add tool definition and dispatcher logic

**New Visualization:**
- Add function to `output/charts.py` (if Plotly) or `output/maps.py` (if Leaflet)
- Call from `output/report.py` when generating reports
- Or render directly in `app.py` callback

**New UI Step:**
- Add `build_stepN()` function in `app.py`
- Add step label to `STEP_LABELS` and `STEP_TOOLTIPS`
- Update step indicator in layout
- Add callback for step navigation

**New Video Assessment:**
- Add logic to `video/vision_assess.py` (if using Vision API)
- Or add function to `video/video_map.py` (if post-processing assessments)
- Integration handled automatically by `video/video_pipeline.py`

**New Configuration Parameter:**
- Add to `config/parameters.py`
- Import in modules that use it
- Document in comments with source (UNRA, HDM-4, MoFPED, etc.)

## Special Directories

**data/uganda_main_roads.geojson:**
- Purpose: Pre-processed road network
- Generated: By `scripts/build_road_database.py` (not committed; built from HOT Export)
- Committed: Yes (but regenerated after enrich script)
- Format: GeoJSON with 738 features (merged segments)
- Properties: name, highway, osm_id, surface, lanes, width, smoothness, bridge

**data/uganda_main_roads_enriched.geojson:**
- Purpose: Road network with population and surface prediction
- Generated: By `scripts/enrich_road_database.py`
- Committed: Yes
- Format: GeoJSON (extends base)
- New Properties: pop_5km, surface_predicted, pct_paved, urban_pct, feeder_road_km

**data/videos/:**
- Purpose: Demo dashcam footage
- Generated: Recorded by field teams
- Committed: Yes (compressed clips + GPX tracks)
- Structure: Named folders (e.g., `demo1_kira_kasangati/`) with:
  - `clips/` (video files)
  - `track.gpx` (GPS trackpoints)
  - Cumulative timestamps for multi-clip handling

**output/ (generated at runtime):**
- `condition.geojson` - Output from last video pipeline run
- `narrative.md` - Condition narrative
- `summary.json` - Condition summary
- `test_condition.geojson` - Test fixture
- Not committed; runtime outputs

**.planning/codebase/ (this analysis):**
- Purpose: Architecture and structure documentation
- Files: ARCHITECTURE.md, STRUCTURE.md, CONVENTIONS.md, TESTING.md, CONCERNS.md
- Committed: Yes
- Used by: GSD planning and execution agents

---

*Structure analysis: 2026-03-29*
