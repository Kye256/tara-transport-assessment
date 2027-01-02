# TARA: Transport Assessment & Road Appraisal

## Project Overview
TARA is an AI agent for road project appraisal, built for the Anthropic Claude Code Hackathon (Feb 10-16, 2026). It autonomously gathers data, assesses road condition, runs economic analysis, and produces professional reports.

**Tagline:** "From road data to investment decision — in minutes, not months."

## Architecture
- **Frontend:** Dash (Plotly) with 7-step wizard + persistent map
- **Agent:** Claude (`AGENT_MODEL`) via Anthropic API with tool_use
- **Analysis Engine:** Python (NumPy/Pandas) — CBA, sensitivity, equity
- **Vision:** Claude Vision API for dashcam road condition analysis
- **Maps:** dash-leaflet (Leaflet.js via Dash)
- **Charts:** Plotly (native in Dash)

## Key Files
- `app.py` — Main Dash application (wizard + map layout)
- `access/` — Login in front of every page, file and callback (`TARA_ACCOUNTS_DB`, `python -m access add NAME`; no accounts means closed, except `python app.py` on the same machine); see `docs/HOSTING.md`
- `skills/road_database.py` — Local road database (pre-processed Uganda GeoJSON)
- `skills/` — Data gathering modules (OSM facilities, WorldPop, etc.)
- `engine/` — Analysis modules (CBA, traffic, sensitivity)
- `agent/` — Claude orchestrator with tool definitions
- `output/` — Maps (dash-leaflet), charts (Plotly), report generation
- `config/parameters.py` — Uganda-calibrated default parameters
- `data/uganda_main_roads.geojson` — Processed road network (738 named roads)
- `docs/` — Specifications and planning documents

## Demo Road
Kasangati-Matugga road, Wakiso District, Uganda (part of Kira-Kasangati-Matugga UNRA project, ~10-20km, currently under construction by CICO)

## Current Build Status
- [x] Project scaffolding
- [x] Local road database (738 Uganda main roads from HOT Export)
- [x] Road search dropdown (searchable, local database)
- [x] OSM facilities skill (with retry/backoff)
- [x] Map display (dash-leaflet)
- [x] Dash wizard interface (7-step)
- [x] Uganda default parameters
- [x] Agent orchestrator (Claude tool_use)
- [x] CBA calculation engine (per-vehicle-class VOC/VoT)
- [x] Traffic forecasting (per-class breakdown)
- [x] Sensitivity analysis
- [x] Dashcam video analysis
- [x] Manual condition entry (stored in condition-store)
- [x] Equity: hospitals, clinics, schools and markets within 2 km of the road, counted one by one; no score until a method is agreed
- [x] Report generation
- [x] Plotly charts (tornado, waterfall, cashflow, traffic, scenarios)
- [x] Input validation warnings (ADT, cost/km, discount rate, analysis period)
- [x] Video pipeline validator: 12/12 passing (`python -m video.test_pipeline`)
- [x] Intervention recommendation per section (Uganda-calibrated costs)

## Video Pipeline API Changes
- `run_pipeline()` — added `progress_callback`, `skip_size_guards`, `all_frames` pass-through
- `frames_to_condition_geojson()` — added `trackpoints`, `video_start_time`, `all_frames` params; sections densified with GPX trackpoints, split at 1km, post-processed for max 1.5km
- `get_trackpoints_between()` — new function in `gps_utils.py` for retrieving GPX points in a time window
- `extract_frames()` — folder-aware (accepts directory of clips with cumulative timestamps)
- `parse_gpx_folder()` — new function in `gps_utils.py` for multi-GPX directory support
- `recommend_interventions_for_route()` — new function in `video/intervention.py`; returns per-section intervention recommendations with code, name, cost_per_km, design_life, reasoning
- `frames_to_condition_geojson()` — sections now break on surface_type change (in addition to condition_class change and distance > 1km); `length_km` added to feature properties
- Size guards: 500MB total, 50MB/clip, 30 clip max; catches MemoryError/OverflowError
- Test: `venv/bin/python -m video.test_pipeline` (runs mock pipeline on demo data, validates 12 checks)

## Condition engine v2 (`condition/`)
- Section-based replacement for the per-frame video pipeline. Phases 0 and 1 are built: manifest, camera clock checked per pass against GPS heading at bends (`condition/clock.py`, stage 2: confirmed / disagrees / unconfirmed; a disagreement stops the run until a person sets `camera.clock_correction_s`; unconfirmed stops unless `--accept-unconfirmed-clock`; nothing measured is applied), road limits (stage 3: chainage 0 at `chainage_origin`, optional `road_end`, track outside them left out; `reference` also writes `pass_agreement.csv`, how far each pass sits from the line per section, GPS only), 100 m sections, native-resolution frames every 10 m placed by the road they show (stage 4: optional `camera.view_ahead_m`, never assumed; `frames.csv` records `vehicle_chainage_m`, `brightness`, `bright_share` and `flags` for extremes only; `section_frames.csv` counts usable frames and marks thin sections; occlusion by vehicles is left to the rater), contact sheets with the passes side by side per section (`sheets/sections/<section>.html`; reduced copies under `sheets/` only). Only the stage 6 rater calls the API. See `condition/README.md`.
- Rating method (stage 5, `condition/method/`, `condition/rating.py`): the method file `condition/method/recap_flexible.yaml` (ReCAP/TMH9 degree and extent, VCI weights, MoWT Is table; never changed on a `build/` branch), the answer JSON schema and its checks, the versioned prompt (`condition/method/prompts/section_v1.md`), section quantities, segment merging (extent recomputed from summed lengths, never averaged codes), a partial VCI, Is reported `not_derived` and IRI `unavailable` until their rules exist, and export rows with `not_surveyed` for what a dashcam cannot show. No model is called.
- Rater (stage 6, `condition/rater.py`, `condition/ledger.py`, `condition/pilot.py`): `venv/bin/python -m condition rate survey.yaml --model M --run-id R [--sections a,b | --pilot N] [--cap-usd X] [--execute] [--collect]`. One request per pass and section with its frames sent byte for byte (`oversized_image: error`), batched at half price; a run too large for one batch is split into several under one reservation (stage 14). A dry run unless `--execute`, which needs `--cap-usd`; the ceiling is reserved in `ratings/ledger.jsonl` before sending. `--collect` writes `ratings/<run>/ratings.jsonl`: rated rows or failed rows with a named failure, never a default. Rating models and prices are `RATING_MODELS` in `config/parameters.py`; the key comes from `ANTHROPIC_API_KEY` in the environment. The model answers in a list form (`answer_schema`), turned into the stage 5 answer by `condition.method.answer_from_wire` before anything reads it; prompt `section_v2`. A paid run needs a passed `rate --check-schema --execute` for that model on the present schema (stage 16, `ratings/schema_checks.jsonl`).
- Consensus and review (stage 9, `condition/consensus.py`, `condition/review.py`): `venv/bin/python -m condition consensus survey.yaml --runs a,b --name N` combines collected runs per section, pass and distress (stage 17: ratings are compared within one drive, each drive keeps its value in `passes.csv`, the section takes the worse one; stage 18: what too few could judge and nobody found is a `not_assessable` gap in `gaps.csv`, not a question) by `condition/consensus_rules.yaml` (never changed on a `build/` branch) into `consensus/<N>/`: a value with `high` or `medium` confidence, or `queued` with no value and the reason. `venv/bin/python -m condition review survey.yaml --name N --by "Name"` serves a local page to decide what waits; decisions go to `decisions.jsonl` and rating files are never written to. Agreement is not accuracy, and these decisions are never used to measure the models.
- Exports (stage 10, `condition/segments.py`, `condition/export.py`, `condition/hdm4.py`, `condition/appraisal.py`, `condition/report.py`): `venv/bin/python -m condition export survey.yaml --name N [--segments 500,1000]` writes `export/<N>/`: the 100 m table, fixed and homogeneous segments (quantities summed, extent recomputed, unknown road kept apart), an HDM-4 value table (roughness, rutting, texture, strength and areas empty with a reason), `not_surveyed.csv` and a report that needs no network. The appraisal adapter needs an IRI and its source from a person and raises on anything missing. Exports hold coordinates and are never committed.
- Draft a manifest from a survey folder: `venv/bin/python -m condition ingest <clips_dir> <gpx>... --utc-offset-hours H --out DIR` (writes `ingest.json` and `survey.draft.yaml`; damaged or unrelated clips outside a pass are set aside).
- Survey store (`condition/store.py`): `venv/bin/python -m condition store push|pull` keeps a verified copy of a survey in a private Cloudflare R2 bucket. Settings come only from `TARA_STORE_*` environment variables. Push is a dry run unless `--execute`.
- Prepared outputs (stage 15): `venv/bin/python -m condition store push-outputs|pull-outputs survey.yaml --survey-id ID --name NAME [--execute]` keeps the eight named outputs (`sync.json`, `centreline.json`, `sections.geojson`, `reference.json`, `pass_agreement.csv`, `frames.csv`, `section_frames.csv`, `coverage.json`) and the frames `frames.csv` lists in a separate outputs bucket (`TARA_OUTPUTS_BUCKET`, `TARA_OUTPUTS_ACCESS_KEY_ID`, `TARA_OUTPUTS_SECRET_ACCESS_KEY`; endpoint `TARA_STORE_ENDPOINT`). Not `ratings/` or `sheets/`. A name is never overwritten; a pull is refused when the survey settings differ.
- Run: `venv/bin/python -m condition all survey.yaml`. Tests: `venv/bin/python -m pytest condition/tests`.
- No silent fallbacks: a missing input or a failed call raises or is reported in the output (`Narrative unavailable: ...`, intervention code `NONE`). Never substitute a default condition, surface, IRI or narrative. The appraisal follows the same rule: `run_cba` refuses a missing or impossible input (`engine/checks.py`), the form asks for an empty field (`engine/inputs.py`), no big repair of the old road is assumed (a person enters it with its year, and the report states it), traffic growth and the finished surface (sealed or gravel) are asked for, facilities are not counted without a facility search, and the chat agent names every standard value it assumed.
- Model IDs live in `config/parameters.py` (`LEGACY_VISION_MODEL`, `AGENT_MODEL`, `NARRATIVE_MODEL`).

## Standing rules
These hold for all work in this repository. `tools/rule_checks.py` checks rules 1 to 3 and 9 by script.

1. Road condition is never assessed from a resized image. Rating images are written and sent at native resolution: a whole frame or a pixel slice of one.
2. No silent fallbacks. A missing input or a failed call raises an error or is reported as missing. Never substitute a default condition, surface, IRI or narrative.
3. The engineer's survey is sealed. Its location is read from `TARA_SEALED_SURVEY`, only by `condition/validation/sealed.py`, and only for the one-time scoring run. Do not read, request or tune against it.
4. Prompts, thresholds and formulas are tuned on calibration data only.
5. Every command that can call a paid API takes a US dollar cap and defaults to a dry run.
6. Every output row records the model, prompt version, method version and the hashes of the images it used.
7. A build stage is done when `make verify STAGE=N` prints `STAGE N PASS`. Stages already built are listed in `docs/build/built.txt`; a build adds its own number as its last step. Files under `acceptance/` and the stage briefs in `docs/build/` are never changed on a `build/` branch; see `docs/build/README.md`.
8. Surface type and other inventory facts come from the survey manifest, not from a model.
9. Access keys are never written to a file in this repository. They come from the environment. `tools/rule_checks.py` checks this.
10. The engineer's survey is never uploaded to the store. As footage, only files that `ingest.json` lists are sent. As prepared outputs, only the engine's own named output files and the frames that `frames.csv` lists are sent, to a separate outputs bucket.

## Conventions
- Python 3.11+
- Type hints on all functions
- Docstrings on all public functions
- Config values in config/parameters.py, not hardcoded
- Changing a Claude model follows `docs/MODEL_UPDATES.md`: never automatic, one use per pull request, compared with the old model first
- All costs in USD, distances in km
- Economic parameters: EOCK 11%, FEP 7.25%, NTP 1%
- Road condition must never be assessed from downscaled images. Send dashcam frames (or carriageway crops) at native resolution; current Claude models accept up to 2576 px long edge / 4784 visual tokens, so a full 1920x1080 frame fits as-is (~2,700 tokens). Surface type comes from the road inventory, not per-frame vision.
- Python venv: `venv/bin/python` (create with `python3 -m venv venv && venv/bin/pip install -r requirements.txt -r requirements-dev.txt`; the second file holds test tools)
- Run with: `venv/bin/python app.py` (port 8050)
