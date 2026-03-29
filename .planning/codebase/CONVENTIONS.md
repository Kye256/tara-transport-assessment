# Coding Conventions

**Analysis Date:** 2026-03-29

## Naming Patterns

**Files:**
- All lowercase with underscores: `skills/osm_facilities.py`, `engine/cba.py`, `video/vision_assess.py`
- Functional modules named by purpose: `traffic.py`, `equity.py`, `sensitivity.py`, `intervention.py`
- Test/validator files named with suffix: `test_pipeline.py`

**Functions:**
- snake_case, descriptive and action-oriented
- Public functions: `search_road()`, `find_facilities()`, `forecast_traffic()`, `run_cba()`, `calculate_equity_score()`
- Helper/internal functions: prefixed with underscore: `_build_search_terms()`, `_execute_overpass_query()`, `_extract_coords()`, `_metric_card()`
- Boolean predicates: `_gaps_ok`, `all_ok`, `size_pass` (return boolean values)

**Variables:**
- snake_case universally: `road_length_km`, `base_adt`, `total_cost_usd`, `vehicle_split`, `cached`
- Constants: UPPERCASE with underscores: `EOCK`, `ANALYSIS_PERIOD`, `MAX_ITERATIONS`, `OVERPASS_URL`, `DEFAULT_TRAFFIC_GROWTH_RATE`
- Accumulator/counter variables: plural form: `yearly_cashflows`, `capacity_warnings`, `sparse_sections`, `all_coords`
- Module-level cache variables: prefixed with underscore: `_road_network`, `_GEOJSON_PATH`, `_MOCK_COUNTER`, `_DATASETS`
- Abbreviated forms used in domain: `adt` (Average Daily Traffic), `eirr` (Economic Internal Rate of Return), `bcr` (Benefit-Cost Ratio), `npv` (Net Present Value), `voc` (Vehicle Operating Cost), `vot` (Value of Time)

**Types:**
- Type hints on all function signatures: `def search_road(road_name: str, country: str = "Uganda", timeout: int = 30) -> dict:`
- Optional types explicitly marked: `Optional[dict]`, `Optional[float]`, `Optional[str]`
- Union types with pipe syntax: `str | None` (Python 3.10+)
- Dict comprehension types: `dict[tuple[str, str], list[dict]]`, `dict[str, float]`

## Code Style

**Formatting:**
- No external formatter configured (black, autopep8, etc.)
- Manual formatting observed: 4-space indentation, max ~100 character lines, blank lines between function definitions
- Docstrings: triple-quoted, Google/NumPy style description for Args/Returns

**Linting:**
- No .eslintrc, .pylintrc, or similar configuration files present
- Not enforced at commit time
- Type hints present but mypy/pyright not configured

## Import Organization

**Order:**
1. Standard library: `json`, `os`, `time`, `math`, `re`, `copy`, `tempfile`, `hashlib`, etc.
2. Third-party: `requests`, `numpy`, `pandas`, `cv2`, `anthropic`, `dash`, etc.
3. Local modules: `from config.parameters import ...`, `from skills.osm_lookup import ...`, `from engine.cba import ...`

**Path Aliases:**
- No path aliases configured (no `jsconfig.json` or `pyproject.toml` path mappings)
- All imports use absolute paths from project root: `from config.parameters import EOCK`

**Module structure:**
- All major feature areas have `__init__.py` (empty or re-exporting key functions)
- Minimal use of star imports; explicit selective imports preferred
- Modules self-contained with minimal circular dependencies

## Error Handling

**Patterns:**
- Try-except with continue/retry: `for attempt in range(2): try: ... except: continue` (vision_assess.py line 48)
- Silent fallback on error: catch Exception, log with print(), return safe default
  ```python
  except json.JSONDecodeError:
      return dict(DEFAULT_ASSESSMENT)
  except Exception as e:
      print(f"  Vision API error: {e}")
      return dict(DEFAULT_ASSESSMENT)
  ```
- Graceful degradation: mock/deterministic fallbacks when real API fails
- ValueError raised for missing required inputs: `raise ValueError("Either traffic_forecast or base_adt must be provided")`
- No custom exception classes; uses built-in exceptions

**Safe defaults:**
- DEFAULT_ASSESSMENT dict provided in vision_assess.py (line 27-43)
- DEFAULT_SPLIT, DEFAULT_ADT in app.py (lines 84-85)
- ALL constants in config/parameters.py serve as defaults

## Logging

**Framework:** Python's built-in `print()` function only
- Logging module (`import logging`) used in `skills/osm_facilities.py` line 10 (`logger = logging.getLogger(__name__)`) but not actively used for print statements
- Progress callbacks used in agent: `_emit(on_progress, event_type, data)` for UI updates (orchestrator.py line 34)
- Print statements for validation/testing: `print(f"[PASS] 1. Continuity: ...")` in test_pipeline.py

**Patterns:**
- Print for informational messages and validation checks
- Exception messages printed inline: `print(f"  Vision API error: {e}")`
- Progress events passed via callback for Dash UI integration: `_emit(on_progress, "thinking", {"iteration": iteration})`

## Comments

**When to Comment:**
- Docstrings on ALL public functions with Args/Returns
- Minimal inline comments
- Section markers for logical grouping: `# ── Cache helpers ──────────────────────────────────────────────────` (video_pipeline.py line 24)
- Comments on complex algorithms: haversine distance calculation (test_pipeline.py line 23-30)

**JSDoc/TSDoc:**
- No JSDoc/Docstring generation tools configured
- Manual docstrings follow Google style:
  ```python
  def run_cba(
      traffic_forecast: Optional[dict] = None,
      ...
  ) -> dict:
      """
      Run a full cost-benefit analysis for a road project.

      Args:
          traffic_forecast: Pre-computed forecast from engine.traffic.forecast_traffic().
          road_length_km: Road length in km
          ...

      Returns:
          Dict with NPV, EIRR, BCR, FYRR, year-by-year cashflows, summary.
      """
  ```

## Function Design

**Size:** Generally kept under 100 lines; larger complex functions (e.g., run_cba) break logic into sub-phases with comments
- Helper functions extracted for repeated patterns: `_build_search_terms()`, `_polyline_length_km()`, `linestring_length_km()`

**Parameters:**
- Prefer explicit named parameters over positional: all major functions use keyword args
- Default parameters pulled from `config/parameters.py`: `discount_rate: float = EOCK`
- Optional parameters marked with `Optional[]` type hint

**Return Values:**
- Functions return dicts with multiple related outputs: `{"roads": [...], "by_id": {...}}`
- Tuple returns for multiple distinct values: `(frames_list, clip_duration_seconds)` (video_frames.py line 32)
- None on failure (graceful degradation) or dict with "error" key for pipeline results

## Module Design

**Exports:**
- No `__all__` declarations; modules export all public functions (non-underscore)
- Skill modules `skills/*.py` export domain-specific functions: `search_road()`, `find_facilities()`, etc.
- Engine modules `engine/*.py` export analysis functions: `run_cba()`, `forecast_traffic()`, etc.

**Barrel Files:**
- `agent/__init__.py` empty (not re-exporting)
- `skills/__init__.py` empty (not re-exporting)
- `engine/__init__.py` empty (not re-exporting)
- Caller imports directly from module: `from engine.cba import run_cba` not `from engine import run_cba`

## Constants Location

**Centralized in `config/parameters.py`:**
- All economic parameters: EOCK (discount rate), FEP (foreign exchange premium), NTP
- All vehicle data: VEHICLE_CLASSES, VOC_RATES, VOT_RATES, ACCIDENT_RATES
- All Uganda-calibrated defaults: construction costs, maintenance costs, capacity thresholds
- All analysis defaults: ANALYSIS_PERIOD, BASE_YEAR, RESIDUAL_VALUE_FACTOR
- Configuration values NEVER hardcoded in skill/engine modules

**API URLs/Config:**
- OVERPASS_URL in `skills/osm_lookup.py` and `skills/osm_facilities.py`
- WORLDPOP_API_URL in `config/parameters.py`
- Anthropic API key from env var `ANTHROPIC_API_KEY` (orchestrator.py line 120)

---

*Convention analysis: 2026-03-29*
