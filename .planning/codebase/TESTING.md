# Testing Patterns

**Analysis Date:** 2026-03-29

## Test Framework

**Runner:**
- pytest (installed in requirements via venv)
- Configuration: No `pytest.ini` or `setup.cfg` present; using defaults
- No test discovery configuration

**Assertion Library:**
- Python built-in assertions and manual validation checks (not using pytest fixtures or unittest)

**Run Commands:**
```bash
python -m video.test_pipeline        # Run video pipeline validator (12 checks, all passing)
venv/bin/python -m video.test_pipeline  # With venv activation
```

No other test commands discovered. No `pytest.ini`, `tox.ini`, or test runner scripts.

## Test File Organization

**Location:**
- Single integration test file: `video/test_pipeline.py`
- Empty test directory exists: `tests/` (no files in it)
- Tests co-located with source modules for reference/validation, not separated

**Naming:**
- Test file: `test_pipeline.py` (follows pytest convention `test_*.py`)
- Test function: `run_checks()` (not prefixed with `test_` — manual validator, not pytest-discovered)
- Main entry: `if __name__ == "__main__": main()`

**Structure:**
```
video/
├── test_pipeline.py      # Integration test: 12 validation checks
├── video_pipeline.py     # Source: main pipeline orchestrator
├── video_frames.py       # Source: frame extraction
├── gps_utils.py          # Source: GPS utilities
├── vision_assess.py      # Source: Claude Vision assessment
└── ...
```

## Test Structure

**Suite Organization:**
```python
def main():
    """Run the pipeline and validate output."""
    print("=" * 50)
    print("TARA Video Pipeline Validator (12 checks)")
    print("=" * 50)

    # Check test data exists
    if not os.path.isdir(VIDEO_DIR):
        print(f"ERROR: Test video dir not found: {VIDEO_DIR}")
        sys.exit(1)

    # Reset mock counter for deterministic results
    from video import vision_assess
    vision_assess._MOCK_COUNTER = 0

    # Run pipeline
    from video.video_pipeline import run_pipeline
    result = run_pipeline(
        video_path=VIDEO_DIR,
        gpx_path=GPX_PATH,
        frame_interval=30,
        max_frames=40,
        use_mock=True,
        skip_size_guards=True,
    )

    # Run validation
    passed = run_checks(geojson, result)

    return passed
```

**Patterns:**
- Setup phase: Check test data exists, reset mocks, configure parameters
- Execution phase: Call main pipeline function with mock data
- Validation phase: Call `run_checks()` to verify 12 criteria
- Teardown: Save test output to file for inspection

## Test Structure Details

**Validation checks implemented as discrete functions:**
```python
def run_checks(geojson: dict, pipeline_result: dict = None) -> int:
    """Run 12 validation checks on GeoJSON. Returns number of passes."""
    features = geojson.get("features", [])
    passed = 0
    total = 12

    # Check 1: CONTINUITY
    # Check 2: SECTION LENGTH
    # Check 3: MINIMUM SECTIONS
    # ... (12 checks total)

    return passed
```

Each check follows pattern:
1. Compute or inspect data
2. Evaluate against criteria
3. Print [PASS] or [FAIL] with details
4. Increment `passed` counter if passing

## Mocking

**Framework:** Manual mock data generation (no mock/patch libraries)

**Patterns:**

1. Vision assessment mocking (vision_assess.py lines 87-100):
```python
_MOCK_COUNTER = 0

# Deterministic cycling sequences for reproducible testing
_MOCK_CONDITIONS = ["good", "good", "fair", "fair", "poor", "good", "good", "fair", "poor", "bad"]
_MOCK_IRI_RANGES = {"good": (3, 5), "fair": (6, 9), "poor": (10, 14), "bad": (15, 20)}
_MOCK_SURFACES = ["paved_asphalt", "paved_asphalt", "gravel", "earth"]
_MOCK_NOTES = [
    "Tarmac in fair condition with edge erosion",
    "Paved surface with patching and minor cracks",
    ...
]
```

2. Pipeline mock mode (video_pipeline.py):
```python
result = run_pipeline(
    video_path=VIDEO_DIR,
    gpx_path=GPX_PATH,
    use_mock=True,           # Enable deterministic mock
    skip_size_guards=True,   # For testing with dummy files
)
```

3. Agent narrative mocking (video/video_map.py):
- `generate_condition_narrative_mock()` provides test narratives
- `generate_equity_narrative_mock()` provides test equity scores

**What to Mock:**
- Claude Vision API calls (expensive, rate-limited)
- External API responses when deterministic output needed
- Frame extraction from video files (use mock flag)

**What NOT to Mock:**
- Core calculation logic (CBA, traffic forecasting, equity scoring)
- GeoJSON/GPS processing (need real validation)
- File I/O for test data

## Fixtures and Factories

**Test Data:**
```python
# test_pipeline.py constants
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIDEO_DIR = os.path.join(BASE, "data", "videos", "demo2_kasangati_loop", "clips_compressed")
GPX_PATH = os.path.join(BASE, "data", "videos", "12-Feb-2026-1537.gpx")

# Expected route parameters
EXPECTED_DISTANCE_KM = 8.35
LAT_BOUNDS = (0.35, 0.42)
LON_BOUNDS = (32.60, 32.67)
```

**Location:**
- Test data (video clips, GPX files): `data/videos/demo2_kasangati_loop/clips_compressed/`
- GPX reference file: `data/videos/12-Feb-2026-1537.gpx`
- Test output (generated GeoJSON): `output/test_condition.geojson`

**Factory pattern:**
- Constants used for expected values, not factories
- Mock data generated inline in conditional blocks (if `use_mock=True`)

## Coverage

**Requirements:** No enforcement configured
- No `.coveragerc` file
- No coverage minimum in CI/pre-commit

**View Coverage:**
```bash
# Not set up — would require:
# venv/bin/pip install pytest-cov
# venv/bin/pytest --cov=. tests/
```

Current state: Single test file validates video pipeline output (12 checks). No unit test suite or coverage metrics.

## Test Types

**Integration Tests:**
- `video/test_pipeline.py` — End-to-end video pipeline validation
- Scope: Full pipeline from video frames + GPX → condition GeoJSON with interventions
- Approach: Mock Vision API, validate GeoJSON structure and content
- 12 checks covering: continuity, section length, GPS density, property completeness, spatial bounds, temporal order, HTML generation, distance totals, size guards, intervention recommendations
- Run: `python -m video.test_pipeline` (12/12 checks pass)

**Unit Tests:**
- Not present
- Individual functions in `engine/`, `skills/`, `output/` lack unit tests
- Complex calculations (CBA, traffic forecasting, equity scoring) not tested in isolation

**E2E Tests:**
- Not formally automated
- Manual testing via Dash UI (7-step wizard)
- Demo run uses Uganda Kasangati-Matugga road

## Common Patterns

**Async Testing:**
- Not used; all code is synchronous Python

**Error Testing (Size Guards):**
```python
# Test 1: Too many clips (>30) — create temp dir with 31 tiny files
tmp = tempfile.mkdtemp(prefix="tara_size_test_")
for i in range(101):
    with open(os.path.join(tmp, f"clip_{i:03d}.mp4"), "wb") as f:
        f.write(b"\x00" * 100)
result_count = run_pipeline(video_path=tmp, gpx_path=GPX_PATH, use_mock=True)
if not result_count.get("error"):
    print(f"[FAIL] 11. Size guards: Pipeline did not reject 101 clips")
    size_pass = False
```

**Validation Patterns:**
- Haversine distance calculation for continuity checks (test_pipeline.py line 23-30)
- Linestring length calculation for section length validation (test_pipeline.py line 33-38)
- Property key validation using set intersection: `absent = required_props - set(props.keys())`
- Coordinate bounds checking with tolerance ranges

## Test Data Path Examples

**Test inputs:**
- `data/videos/demo2_kasangati_loop/clips_compressed/` — Demo video clips
- `data/videos/12-Feb-2026-1537.gpx` — GPX trackpoints

**Test outputs:**
- `output/test_condition.geojson` — Generated condition GeoJSON (saved by test_pipeline.py line 300-303)

## Test Assertion Patterns

All validations in test_pipeline.py follow this pattern:
```python
# Check N: DESCRIPTION
if condition_for_pass:
    print(f"[PASS] N. Description: detail {value}")
    passed += 1
else:
    print(f"[FAIL] N. Description: detail why it failed")
```

Final summary:
```python
if passed == total:
    print(f"{passed}/{total} checks passed ✓")
else:
    print(f"{passed}/{total} checks passed")
return passed
```

Exit code: `sys.exit(0 if passed == 12 else 1)`

---

*Testing analysis: 2026-03-29*
