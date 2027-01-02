# TARA — Transport Appraisal & Risk Analysis

🏆 **Winner — "Keep Thinking" Prize, Anthropic Claude Code Hackathon 2026**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)
[![Built with Claude](https://img.shields.io/badge/Built%20with-Claude-blueviolet)](https://www.anthropic.com)
[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://python.org)
[![Dash](https://img.shields.io/badge/Framework-Dash-00cc96.svg)](https://dash.plotly.com)

> From dashcam footage to investment decision — in hours, not weeks.

TARA is an AI-powered road appraisal tool that transforms dashcam footage into complete economic appraisals with equity assessment. A $56 dashcam doing the job of an $800,000 survey van.

## Demo

[![TARA Demo](https://img.youtube.com/vi/GFCrXehS1DE/maxresdefault.jpg)](https://www.youtube.com/watch?v=GFCrXehS1DE)

*3-minute demo: dashcam footage → condition assessment → economic analysis → schools, clinics and markets near the road → PDF report*

## Screenshots

| Condition Assessment | Economic Analysis |
|---|---|
| ![Condition Map](docs/screenshots/Condition.png) | ![CBA Results](docs/screenshots/CBA.png) |

| Equity Assessment | Sensitivity Analysis |
|---|---|
| ![Equity](docs/screenshots/Equity.png) | ![Sensitivity](docs/screenshots/Sensitivity.png) |

## What It Does

Upload dashcam footage and a GPS track from any road. TARA:

- 📹 Analyses every frame using Claude Vision (TMH12/ASTM D6433 standards)
- 🗺️ Segments the road into homogeneous sections by surface and condition
- 🔧 Selects appropriate interventions with Uganda-calibrated costs
- 📊 Runs full cost-benefit analysis (NPV, EIRR, BCR, FYRR)
- 🤖 Performs context-aware sensitivity analysis with AI interpretation
- 📉 Models road deterioration with and without intervention
- 👥 Assesses equity impact — who benefits from this road
- 📄 Generates a complete PDF report

## The Problem

Africa needs $181 billion annually in transport infrastructure. 80% of projects fail at feasibility — not because of money, but because project preparation takes weeks of specialist work most agencies can't afford. Road appraisal requires expensive software, trained specialists, and months of data gathering. TARA reduces this to hours using AI and a phone dashcam.

## How Claude Is Used

- **Vision API** — Frame-by-frame road condition assessment from dashcam footage
- **Condition narratives** — AI-written assessment grounded in what the camera observed
- **Sensitivity interpretation** — Context-aware analysis of which variables matter for this specific road
- **Equity assessment** — Identifying who depends on the road from camera observations
- **Report generation** — Professional narrative for each section of the appraisal
- **Built with Claude Code** — Multi-agent development with hooks for autonomous operation

## Quick Start

### Prerequisites
- Python 3.11+
- Anthropic API key, for the chat and video analysis
- ffmpeg (for video processing): `brew install ffmpeg` (Mac) or `sudo apt install ffmpeg` (Ubuntu)

### Installation
```bash
git clone https://github.com/Kye256/tara-transport-assessment.git
cd tara-transport-assessment
pip install -r requirements.txt
```

### Local data files
Road search and the equity facilities read files under `data/` that are not in this
repository (UNRA road network, OSM and UBOS facility data; their licences do not allow
them to be published here). The app stops with `data file missing: <path>` until they
are in place. See [docs/DATA_FILES.md](docs/DATA_FILES.md) for the list, where each
file goes, how to build the facility files and the licence status of each source.

### Run
```bash
export ANTHROPIC_API_KEY=your_key_here  # for the chat and video analysis
export TARA_CARTO_KEY=your_carto_key     # optional: CARTO Voyager basemap; without it the map uses OpenStreetMap tiles
python app.py
```
Open http://localhost:8050. To host it for other people, with a login, see [docs/HOSTING.md](docs/HOSTING.md).

### Saved video results
Video results are saved in `data/videos/<dataset>/cache/` on your own machine and reused on the next run. They hold
GPS positions of real surveys, so they are not in this repository.

## Tech Stack

| Component | Technology |
|-----------|-----------|
| **Framework** | Dash (Python) |
| **AI** | Claude (Vision + Text) via Anthropic API; model names are in `config/parameters.py` |
| **Map** | dash-leaflet with CartoDB Positron tiles |
| **Data** | OpenStreetMap, UBOS Uganda census, WorldPop |
| **Analysis** | Custom CBA engine with 2024 UNRA HDM-4 calibration |
| **Charts** | Plotly |
| **Reports** | FPDF2 |

## Project Structure

```
tara-transport-assessment/
├── app.py                  # Main Dash application (7-step wizard + map)
├── access/                 # Login: accounts, sessions, guard before every page
├── agent/                  # Claude orchestrator
│   ├── orchestrator.py     # Agent loop with tool_use
│   ├── tools.py            # Tool definitions for the agent
│   └── prompts.py          # System prompts
├── skills/                 # Data gathering modules
│   ├── road_database.py    # Local road database (738 Uganda roads)
│   ├── osm_lookup.py       # OpenStreetMap road search
│   ├── osm_facilities.py   # Nearby facilities (health, education, markets)
│   ├── worldpop.py         # Population data from WorldPop
│   └── kontur_population.py# Kontur population grid
├── engine/                 # Analysis modules
│   ├── cba.py              # Cost-benefit analysis (NPV, EIRR, BCR, FYRR)
│   ├── traffic.py          # Traffic forecasting (per-vehicle-class)
│   ├── sensitivity.py      # Sensitivity & scenario analysis
│   ├── equity.py           # Hospitals, clinics, schools and markets within 2 km
│   └── deterioration.py    # Road deterioration modelling
├── video/                  # Video processing pipeline
│   ├── video_pipeline.py   # End-to-end dashcam → condition pipeline
│   ├── video_frames.py     # Frame extraction from video clips
│   ├── vision_assess.py    # Claude Vision frame assessment
│   ├── gps_utils.py        # GPX parsing and geo-matching
│   ├── video_map.py        # Condition map generation
│   ├── intervention.py     # Per-section intervention recommendations
│   ├── equity.py           # Equity narrative from video observations
│   ├── datasets.py         # Dataset discovery and cache management
│   └── test_pipeline.py    # Pipeline validation (12 checks)
├── output/                 # Report & chart generation
│   ├── report.py           # PDF report generator
│   ├── charts.py           # Plotly charts (tornado, waterfall, etc.)
│   └── maps.py             # dash-leaflet map components
├── config/
│   └── parameters.py       # Uganda-calibrated default parameters
├── data/
│   ├── uganda_main_roads.geojson          # 738 named roads
│   ├── uganda_main_roads_enriched.geojson # Roads with population data
│   └── videos/*/cache/     # Saved video results (local only, never committed)
├── assets/
│   ├── style.css           # Custom styles
│   └── typing.js           # Typing animation
├── scripts/                # Data preprocessing scripts
│   ├── build_road_database.py
│   └── enrich_road_database.py
└── docs/                   # Specifications and planning documents
```

## Author

**Kyeyune Kazibwe** — Transport Engineer, Kampala, Uganda

- Built with claude code in 6 days during the Anthropic Claude Code Hackathon (Feb 10-16, 2026)
- Winner of the "Keep Thinking" Prize

## License

MIT — see [LICENSE](LICENSE)
