# External Integrations

**Analysis Date:** 2026-03-29

## APIs & External Services

**Anthropic Claude:**
- Claude Opus 4.6 LLM - Agent orchestrator with tool_use for multi-step road appraisals
  - SDK/Client: `anthropic` 0.79.0
  - Auth: `ANTHROPIC_API_KEY` environment variable
  - Used in: `agent/orchestrator.py`, `agent/tools.py`
  - Model: `claude-opus-4-6` (hardcoded in `agent/orchestrator.py`)
  - Max iterations: 10 (agentic loop limit)

- Claude Vision API - Road condition assessment from dashcam video/images
  - SDK/Client: `anthropic` (same client as above)
  - Auth: `ANTHROPIC_API_KEY` environment variable
  - Implementation: `skills/dashcam.py`, `video/vision_assess.py`
  - Model: `claude-opus-4-6` (default, configurable)
  - Frame sampling: 5.0 seconds between video frames (configurable)
  - Prompt: Structured JSON response for condition class, IRI estimate, distress types, activity profile

**OpenStreetMap (Overpass API):**
- Road geometry and facilities lookup (health, education, markets, water, transport, worship)
  - Endpoint: `https://overpass-api.de/api/interpreter`
  - Auth: None (free, public API)
  - Client: `requests` library (with retry/backoff)
  - Implementation: `skills/osm_lookup.py`, `skills/osm_facilities.py`
  - Query format: OverpassQL
  - Max retries: 3 (with exponential backoff)
  - Timeout: 30 seconds
  - Facility categories: 6 types (health, education, market, water, transport, worship) with color/icon mapping

**WorldPop Population Data:**
- Corridor population counts, density classification, and poverty estimates
  - Primary: REST API (free tier) — `https://api.worldpop.org/v1/services/stats`
  - Fallback: Local GeoTIFF raster (`data/worldpop/uga_ppp_2020.tif`)
  - Auth: None (free, public API)
  - Client: `requests` library for API, `rasterio` for local raster
  - Implementation: `skills/worldpop.py`
  - Dataset: `wpgppop` (WorldPop unconstrained global mosaics)
  - Year: 2020 (configurable in config/parameters.py)
  - Buffers: 2 km, 5 km, 10 km around corridor
  - Fallback trigger: API unavailable → query local GeoTIFF with mask
  - Polling: Async task polling with 15-second timeout per attempt

**OpenStreetMap Nominatim (Geocoding):**
- Road name geocoding and reverse geocoding for corridor context
  - Endpoint: `https://nominatim.openstreetmap.org/`
  - Auth: None (public API, rate-limited)
  - Client: `geopy` library (geopy.geocoders.Nominatim)
  - Implementation: `skills/osm_lookup.py` (fallback after Overpass)
  - Timeout: 10 seconds
  - Rate limit: Respectful (1-second delay between requests in code)

**CartoDB Basemaps (Map Tiles):**
- Interactive map tiles for Dash Leaflet component
  - Tile URL: `https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png`
  - Attribution: CARTO + OpenStreetMap contributors
  - Client: Dash Leaflet (Leaflet.js in browser)
  - Implementation: `app.py` (line 88)
  - Fallback: None (hardcoded in Dash app)

**Google Fonts (CDN):**
- Typography: Source Sans 3, DM Mono, Libre Franklin
  - Endpoint: `https://fonts.googleapis.com/css2?family=...`
  - Auth: None (public CDN)
  - Implementation: `app.py` (GOOGLE_FONTS_URL, external stylesheets)
  - Fallback: Browser defaults if CDN unavailable

## Data Storage

**Databases:**
- None (no SQL/NoSQL database required)

**File Storage:**
- Local filesystem only:
  - Road data: `data/uganda_main_roads.geojson` (3.1 MB, pre-processed)
  - Population raster: `data/worldpop/uga_ppp_2020.tif` (12 MB, downloaded on demand)
  - Geospatial datasets:
    - `data/UgandaTravelTimes.zip` (1.2 GB, travel time matrix)
    - `data/heigit_uga_roadsurface_lines.gpkg` (453 MB, road surface DB)
    - `data/kontur_uganda_population.gpkg` (34 MB, population grid)
    - `data/kontur_population_UG_20231101.gpkg.gz` (12 MB, compressed)
  - Video datasets: `data/videos/` (demo dashcam footage)
  - Condition output: `output/condition.geojson` (sections with condition scores)
  - Travel times: `data/travel_times/` (pre-computed matrices by district)

**Caching:**
- In-memory (Dash session state, not persistent)
- Disk cache for WorldPop GeoTIFF (downloaded once, reused)
- No distributed cache (single-server Dash app)

## Authentication & Identity

**Auth Provider:**
- Custom environment variable (no OAuth/identity provider)
  - ANTHROPIC_API_KEY - API key for Anthropic Claude
  - Location: `.env` file (checked in for hackathon; production should use secrets manager)
  - Scope: Full access to claude-opus-4-6 and Vision API

**No user authentication:**
- TARA is a single-user tool (Dash app with no login)
- API keys are global (shared for all requests in a session)

## Monitoring & Observability

**Error Tracking:**
- None (no external error tracking service)
- In-app logging: `logging` module, level: WARNING (see `skills/osm_facilities.py`, `skills/worldpop.py`)

**Logs:**
- Console output via `logging` module:
  - OSM facilities: "Overpass API error on attempt X/3"
  - WorldPop: "WorldPop API unavailable; attempting local raster fallback"
  - Dashcam: API key validation messages
  - Agent: Tool execution progress callbacks (in `agent/orchestrator.py`)

**Observability:**
- Progress callbacks: `on_progress` callback in `agent.orchestrator.run_agent()` (optional, used by Dash UI)
- Event types: `tool_call_start`, `tool_call_end`, `status_update`

## CI/CD & Deployment

**Hosting:**
- Local development (port 8050)
- No production deployment configured
- Container-ready (Python + requirements.txt, no Dockerfile in repo)

**CI Pipeline:**
- None (no GitHub Actions or CI service configured)
- Manual testing: `python -m video.test_pipeline` (12-test validation suite)

**Deployment Notes:**
- Stateless web app (Dash handles session management)
- Requires Anthropic API key at runtime
- Requires network access to Overpass, WorldPop, CartoDB, Google Fonts
- Data directory (1+ GB) should be pre-loaded in production

## Environment Configuration

**Required env vars:**
- `ANTHROPIC_API_KEY` - Anthropic API key (sk-ant-... format)
  - Set in: `.env` file (currently checked in)
  - Loaded via: `python-dotenv` in `app.py` (line 16)
  - Fallback: None (explicit error if missing)

**Optional env vars:**
- None documented (all other config is in `config/parameters.py`)

**Secrets location:**
- `.env` file (checked into git; should be .gitignored in production)
- Production should use AWS Secrets Manager, Azure Key Vault, or similar

## Webhooks & Callbacks

**Incoming:**
- None (TARA is a request-response tool, not event-driven)

**Outgoing:**
- None (no external webhooks triggered)

**Progress Callbacks:**
- `on_progress` callback in agent.orchestrator (optional)
- Used by Dash UI to display real-time status updates
- Event types:
  - `status_update` - Agent status (e.g., "Running CBA analysis")
  - `tool_call_start` - Tool starting (e.g., "Searching for road on OpenStreetMap: Kasangati-Matugga")
  - `tool_call_end` - Tool completed with result summary

## Video Processing Pipeline

**Endpoints:**
- `video/video_pipeline.py` - Main orchestrator
  - `run_pipeline(video_path, track_start, track_end, ...)` - Extract frames, get condition
  - `frames_to_condition_geojson(frames, gps_data, ...)` - Convert assessments to GeoJSON
  - `recommend_interventions_for_route(sections, ...)` - Per-section maintenance recommendations

**Vision Integration:**
- `video/vision_assess.py` - Claude Vision integration
  - `assess_frame(image_base64, anthropic_client)` - Single frame assessment
  - Model: `claude-opus-4-6` (default)
  - Response: JSON with condition class, IRI, distress types, activity profile

**Size Guards:**
- Total pipeline: 500 MB max
- Per-clip: 50 MB max
- Clips per session: 30 max
- Catches MemoryError/OverflowError

**GPS Integration:**
- GPX file parsing for frame-to-location mapping
- Trackpoint densification (linear interpolation between GPX points)
- Section breaks at 1 km or surface type change

---

*Integration audit: 2026-03-29*
