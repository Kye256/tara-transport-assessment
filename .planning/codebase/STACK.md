# Technology Stack

**Analysis Date:** 2026-03-29

## Languages

**Primary:**
- Python 3.11+ - All backend logic, analysis engines, and CLI tools

**Secondary:**
- JavaScript (Plotly/Dash) - Interactive charting in browser
- CSS - Styling via Dash Bootstrap Components
- HTML - Generated via Dash and fpdf2

## Runtime

**Environment:**
- Python 3.11+ (tested on 3.11+)
- Virtual environment: `venv/` (created with `python3 -m venv venv`)
- Package manager: pip (with requirements.txt)

**Execution:**
- `venv/bin/python app.py` - Start Dash server on port 8050
- `venv/bin/python -m video.test_pipeline` - Run video pipeline validation tests
- Lockfile: `requirements.txt` (pinned versions)

## Frameworks

**Web UI:**
- Dash 4.0.0 - Full Python web framework for interactive UI (7-step wizard + persistent map)
- Dash Bootstrap Components 2.0.4 - Bootstrap theming
- Dash Extensions 2.0.4 - Advanced Dash components
- Dash Leaflet 1.1.3 - Leaflet.js integration for interactive maps (CartoDB Voyager tiles)

**AI & LLM:**
- Anthropic 0.79.0 - Claude API client (uses claude-opus-4-6 model with tool_use)

**Analysis & Data Science:**
- NumPy 2.4.2 - Numerical computations for CBA and traffic modeling
- Pandas 3.0.0 - Data manipulation for traffic/economic analysis
- SciPy 1.17.0 - Statistical functions for sensitivity analysis

**Geospatial:**
- Rasterio 1.5.0 - Read/query GeoTIFF rasters (WorldPop fallback)
- Geopy 2.4.1 - Geocoding and distance calculations (Nominatim, Google Maps fallback)

**Visualization & Reporting:**
- Plotly 6.5.2 - Interactive charts (tornado, waterfall, cashflow, traffic, scenarios)
- Matplotlib 3.10.8 - Static chart support
- Kaleido 1.2.0 - Chart export to PNG/SVG (embedded in PDF reports)
- fpdf2 2.8.5 - PDF report generation with charts and text
- python-docx 1.2.0 - DOCX report generation (optional alternative to PDF)
- Pillow 12.1.1 - Image processing for dashcam frames

**Video Processing:**
- OpenCV (opencv-python-headless) 4.13.0.92 - Extract frames from dashcam video

**HTTP & REST:**
- Requests 2.32.5 - HTTP requests for Overpass API, WorldPop API, tile downloads
- HTTPX 0.28.1 - Async HTTP client (fallback/advanced use)

**Configuration & Environment:**
- python-dotenv 1.2.1 - Load .env files (ANTHROPIC_API_KEY configuration)

## Key Dependencies

**Critical:**
- anthropic 0.79.0 - Enables Claude Vision API (road condition assessment from dashcam) and Opus orchestrator
- dash 4.0.0 - Entire UI framework (wizard, map, results, report tabs)
- numpy, pandas - Economic analysis engine (CBA, traffic forecasting, sensitivity)

**Infrastructure:**
- rasterio 1.5.0 - Local GeoTIFF fallback for WorldPop (when API unavailable)
- geopy 2.4.1 - Geocoding and distance calculations (corridor context)
- plotly 6.5.2 - Professional report charts (tornado, waterfall)
- fpdf2 2.8.5 - PDF export of reports with embedded charts
- opencv-python-headless 4.13.0.92 - Video frame extraction for dashcam analysis

## Configuration

**Environment:**
- `.env` file (checked into repo for hackathon) - Contains ANTHROPIC_API_KEY
- `config/parameters.py` - Uganda-calibrated economic parameters:
  - EOCK (discount rate): 12%
  - Analysis period: 20 years
  - Vehicle classes: Cars, Buses_LGV, HGV, Semi_Trailers
  - VOC rates, VOT rates, accident costs (per vehicle-km by class)
  - Maintenance costs (routine and periodic)
  - Construction cost benchmarks (gravel→paved, rural/urban)
  - Road capacity by type (single-lane gravel to dual carriageway)
  - Sensitivity ranges (construction cost ±20-30%, traffic ±30%, growth ±2%)
  - WorldPop API URL and dataset parameters
  - Density/poverty thresholds for equity analysis

**Build:**
- No build system required (Python is interpreted)
- Requirements file: `requirements.txt` (21 dependencies, pinned to tested versions)

## Platform Requirements

**Development:**
- Python 3.11+ interpreter
- 4+ GB RAM (video processing requires frame buffering)
- Anthropic API key (set in `.env` as ANTHROPIC_API_KEY)
- Disk space for data cache:
  - Uganda road GeoJSON: 3.1 MB
  - Kontur population GeoTIFF: 34 MB
  - HEIGIT road surface DB: 453 MB
  - WorldPop GeoTIFF cache: 12 MB (downloaded on demand)

**Production (Cloud):**
- Python 3.11+ runtime
- Anthropic API key via environment variable
- Network access to:
  - Overpass API (osm-facilities)
  - WorldPop API (population data)
  - OpenStreetMap Nominatim (geocoding)
  - CartoDB (tile server)
  - Google Fonts (CDN, for Dash UI)
- Disk space: 1+ GB (for geospatial data cache and video processing temp files)

**External API Availability:**
- Anthropic API (claude-opus-4-6) - Required for agent orchestrator and Vision analysis
- Overpass API (free, public) - Road geometry and facilities lookup
- WorldPop API (free, public) - Population data (with local GeoTIFF fallback)
- OpenStreetMap Nominatim (free, public) - Geocoding
- CartoDB (free tier) - Map tiles

## Database

**No traditional database:**
- Road data: Pre-processed GeoJSON files (`data/uganda_main_roads.geojson`)
- Population data: WorldPop API or local GeoTIFF raster
- Facilities: Overpass API queries (no persistence)
- Results: Stored in Dash session state (in-memory, not persistent)
- Reports: Generated on-the-fly as markdown/PDF files in `output/`

---

*Stack analysis: 2026-03-29*
