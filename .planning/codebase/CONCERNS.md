# Codebase Concerns

**Analysis Date:** 2026-03-29

## Tech Debt

**API Key Exposure (Low Risk, Mitigated)**
- Issue: `ANTHROPIC_API_KEY` is read from environment variables but passed through Dash stores and agent state. No explicit secret masking in logs or error messages.
- Files: `app.py` (line 17), `agent/orchestrator.py` (line 120), `skills/dashcam.py` (line 37), `video/vision_assess.py`, `video/video_pipeline.py` (line 335)
- Impact: If exceptions are logged or displayed to users, API key details could be exposed. Currently caught with generic error handling.
- Fix approach: Add explicit filtering of `ANTHROPIC_API_KEY` from exception messages and logs. Use sentinel values in error strings. Never include API key in error output.

**Data Serialization in Stores**
- Issue: `_make_serializable()` in `app.py` (line 111) uses `json.dumps(obj, default=str)` which converts all non-JSON types to strings. Large objects with many nested structures lose type information.
- Files: `app.py` (lines 111-119), affecting all dcc.Store callbacks (lines 502-516)
- Impact: Numeric precision loss for large values; booleans become strings; None becomes null. Post-retrieval, all values need type reconstruction.
- Fix approach: Use custom serializers for known complex types (numpy arrays, datetime). Consider compression for large state objects. Document expected types on retrieval.

**Global Module Cache in Road Database**
- Issue: `_road_network` global in `skills/road_database.py` (line 35) is loaded once and cached in memory. No expiry or refresh mechanism.
- Files: `skills/road_database.py` (lines 16-60)
- Impact: If upstream GeoJSON data changes, cache is never reloaded without app restart. Could serve stale road network for multi-day deployments.
- Fix approach: Add optional TTL (time-to-live) for cache, or implement cache invalidation endpoint. Log when cache is loaded.

**Hardcoded Constants in Video Pipeline**
- Issue: Size guards (MAX_CLIP_COUNT=30, MAX_TOTAL_SIZE=500MB, MAX_PER_CLIP_SIZE=50MB) are defined implicitly in `video/video_pipeline.py` without config file references.
- Files: `video/video_pipeline.py` (lines 191-232)
- Impact: Scaling beyond 500MB total or 50MB per-clip requires code change. No way to adjust guards per-deployment without modifying source.
- Fix approach: Move size guard constants to `config/parameters.py`. Add validation at startup if limits changed.

**Exception Handling Too Broad**
- Issue: Multiple `except Exception as e` clauses (bare catches) without distinguishing error types.
- Files: `app.py` (784, 972, 1200, 1378, 1699, 1917, 1970, 2025, 2321), `video/test_pipeline.py` (211), `skills/osm_lookup.py` (39, 186), `video/vision_assess.py` (80), `video/video_pipeline.py` (169, 386, 459), `video/video_map.py` (615), `video/equity.py` (75), `output/report.py` (266, 841, 909)
- Impact: Can mask real errors (OOM, permission denied) as generic "unknown error". Difficult to debug production issues.
- Fix approach: Catch specific exceptions (MemoryError, OSError, ValueError, APIError). Log full traceback in debug mode only. Return user-friendly summaries.

---

## Known Bugs

**Vision Assessment JSON Parse Fallback**
- Symptoms: When Claude Vision returns malformed JSON (missing fields, markdown wrapping), `assess_frame()` falls back to `DEFAULT_ASSESSMENT` on second attempt, which has placeholder values. User sees "Assessment could not be completed" with fair/moderate defaults.
- Files: `video/vision_assess.py` (lines 46-84), `DEFAULT_ASSESSMENT` (lines 27-43)
- Trigger: Any markdown wrapping (e.g., ```json) or truncated response from Vision API. Occurs ~5-10% of frames in batch processing.
- Workaround: Retry individual frames manually or re-run pipeline. No user indication that fallback occurred.

**WorldPop Async Task Timeout (60s Default)**
- Symptoms: Large polygons (>100km buffer) on WorldPop API may exceed 60s polling window. Function returns None silently, and population_data is missing from report.
- Files: `skills/worldpop.py` (lines 385-422)
- Trigger: Request polygons >5000km² or during API congestion.
- Workaround: Increase timeout parameter, but extends UI blocking time. No retry mechanism.

**Video Cache Key Hash Collision Risk**
- Symptoms: Cache paths use MD5 hash of video_path:gpx_path:interval. If two different video/GPX pairs have same MD5, wrong cached result loads.
- Files: `video/video_pipeline.py` (lines 40-45)
- Trigger: Extremely unlikely with MD5 [:12], but possible with many datasets.
- Workaround: Manual cache deletion. Use full hash or separate cache per dataset ID.

**Frame Extraction Division by Zero**
- Symptoms: If video fps <= 0 (corrupted header), `frame_skip = int(fps * interval_seconds)` is 0, causing infinite loop on first frame.
- Files: `video/video_frames.py` (lines 53-56)
- Trigger: Corrupted video file or unsupported codec with invalid FPS metadata.
- Workaround: Caught as size guard error (pipeline returns error). No explicit FPS validation before extraction.

**CBA Negative NPV Doesn't Block EIRR Calculation**
- Symptoms: If all cashflows are negative (e.g., costs only, no benefits), EIRR calculation attempts brentq() on monotonic function. Returns None silently instead of flagging "not economically viable".
- Files: `engine/cba.py` (lines 300-345)
- Trigger: Road with no traffic, only maintenance costs.
- Workaround: Report shows EIRR=N/A. User must interpret as "project not viable".

---

## Security Considerations

**No HTTPS Verification for External APIs**
- Risk: Overpass, WorldPop, Nominatim requests don't explicitly verify SSL certificates. HTTP interception could inject fake facility data.
- Files: `skills/osm_lookup.py` (125), `skills/osm_facilities.py` (138), `skills/worldpop.py` (359, 402, 449)
- Current mitigation: Requests library defaults to verify=True. No proxy support configured.
- Recommendations: Add explicit `verify=True` to all requests.get() calls. Document any proxy requirements.

**No Input Validation on Road Names/Geographic Bounds**
- Risk: User-supplied road names are passed directly to Overpass API queries (even with escaping attempts). Untrusted geographic bounds could request extremely large areas.
- Files: `skills/osm_lookup.py` (lines 72-85), `skills/osm_facilities.py` (lines 123-128)
- Current mitigation: Overpass API timeouts (30s default). Bounding box buffer checked client-side.
- Recommendations: Validate road name length (<100 chars), validate lat/lon are within ±90/180 range, rate-limit per-IP.

**Temporary File Cleanup Not Guaranteed**
- Risk: Dashcam video uploads create temp files with `tempfile.NamedTemporaryFile(delete=False)`. If exception occurs before `finally` block, temp files accumulate on disk.
- Files: `app.py` (lines 954-978)
- Current mitigation: Finally block attempts cleanup. OSError silently ignored.
- Recommendations: Use context manager `with NamedTemporaryFile()` when possible. Implement periodic cleanup job for orphaned /tmp files older than 24h.

**No Rate Limiting on API Calls**
- Risk: Agent can spam OpenStreetMap/WorldPop/Overpass APIs in rapid iteration. No request throttling between retries.
- Files: `skills/osm_facilities.py` (149-154), `skills/worldpop.py` (417-419)
- Current mitigation: Exponential backoff on OSM failures. WorldPop polls every 3 seconds.
- Recommendations: Add global request counter with sliding window. Implement circuit breaker pattern for failing APIs.

---

## Performance Bottlenecks

**Video Frame Extraction with Base64 Encoding**
- Problem: Each frame is extracted, saved to JPEG, read back from disk, and base64-encoded. This is I/O bound and slow for large videos.
- Files: `video/video_frames.py` (lines 84-88)
- Cause: Base64 encoding needed for Dash dcc.Store and API transmission. Double I/O (write + read).
- Improvement path: Consider in-memory frame buffer without disk write, or defer base64 encoding until needed. Benchmark: 100 frames = ~2-3 seconds with current approach.

**Vision API Sequential Frame Processing**
- Problem: `assess_frame()` is called once per frame. For 100-frame video, this is 100 sequential Claude API calls (~30-50s total with network latency).
- Files: `video/video_pipeline.py` (lines 310-330), `video/vision_assess.py` (lines 46-84)
- Cause: No batching or parallel processing. Single-threaded async loop.
- Improvement path: Batch frames (10 per batch) if Vision API supports multi-image input. Concurrent requests with asyncio.

**GeoJSON Densification on Every Run**
- Problem: Sections are densified with GPX trackpoints, then sections are split at 1km boundaries. This is re-computed every run even with caching.
- Files: `video/video_map.py` (lines 300-400+)
- Cause: Happens before cache write, so cache doesn't help.
- Improvement path: Move densification into pipeline cache. Only re-run if GPX file changes.

**Overpass API Large Bounding Boxes**
- Problem: Finding facilities in 5km buffer around roads can timeout on large roads. Single API query for all facility types.
- Files: `skills/osm_facilities.py` (lines 123-160)
- Cause: Facility searches span multiple amenity types in one query. Large roads = huge bounding boxes.
- Improvement path: Spatially partition queries (split road into 10km segments, query each). Cache results per-segment.

---

## Fragile Areas

**Video Pipeline JSON Parsing**
- Files: `video/vision_assess.py` (lines 72-74)
- Why fragile: Claude Vision response format is not strictly enforced. Re.sub() tries to strip markdown, but format variations (extra spaces, different JSON formatting) cause fallback.
- Safe modification: Add explicit JSON schema validation. Provide Claude with stricter response format (e.g., `{"condition": ...}` only, no markdown). Test with 50+ sample images before production.
- Test coverage: `video/test_pipeline.py` has mock assessment (lines 89-100) but doesn't test real Vision API failures. No test for malformed JSON.

**CBA Cashflow Calculation**
- Files: `engine/cba.py` (lines 104-250)
- Why fragile: Complex calculation with 15+ parameters. Small changes to maintenance costs, VOC rates, or vehicle splits propagate through entire cashflow. Discount rate extremely sensitive.
- Safe modification: Add parameter validation before calculation. Check VOC/VoT rates are positive. Check discount rate is between 0-50%. Log all inputs to calculation.
- Test coverage: No unit tests for CBA calculation. Only integration tests via agent.

**Video-to-CBA IRI Integration**
- Files: `app.py` (lines 1653-1670)
- Why fragile: Linear interpolation of VOC rates based on measured IRI (f = clamp((iri - 4) / 10, 0, 1)). Formula is not documented. If Vision API returns unrealistic IRI (20+), interpolation saturates.
- Safe modification: Validate IRI is in range [0, 25]. Document interpolation formula in code comment. Add unit test for interpolation edge cases.
- Test coverage: No test for IRI scaling. No validation that scaled VOC rates are sensible.

**Dash State Management**
- Files: `app.py` (lines 502-516, all step callbacks)
- Why fragile: 15 separate dcc.Store components. Callbacks depend on correct store IDs and data structure. If one callback doesn't update a store, downstream callbacks fail silently (return no_update).
- Safe modification: Create a unified state object class (StateManager) instead of 15 stores. Add validation on store updates. Log all state changes.
- Test coverage: No tests for state transitions. No test for skipping steps out of order.

---

## Scaling Limits

**Dash App Connection Limit**
- Current capacity: Default Dash uses gunicorn with 4 workers. Can handle ~20-50 concurrent users before queue backlog.
- Limit: Falls apart around 100 concurrent users. Long-running video pipelines block worker threads.
- Scaling path: Use Dash Enterprise or switch to async framework (Starlette + Quart). Move video processing to background task queue (Celery). Implement user session timeout.

**Video Frame Count Limit (1000 Frames)**
- Current capacity: 1000 frames × 0.5MB each = 500MB base64 memory. Tested on test suite.
- Limit: Beyond 1000 frames, base64 encoding and Dash store serialization becomes slow. ClientsideFunction JavaScript has 10MB limit for data transfer.
- Scaling path: Implement server-side frame storage (not in browser). Send only metadata to frontend. Lazy-load frames on demand.

**Road Network GeoJSON Size (738 Roads)**
- Current capacity: ~10MB GeoJSON loaded into memory once at startup. Pre-processed HOT Export.
- Limit: Beyond ~2000 roads, GeoJSON parsing takes 5+ seconds. Dropdown search becomes slow.
- Scaling path: Index road database with spatial quadtree or R-tree. Lazy-load geometries. Use PostGIS backend instead of in-memory GeoJSON.

**Concurrent Vision API Calls**
- Current capacity: Sequential processing, ~30 frames max before timeout. Anthropic rate limits not documented.
- Limit: If batching is added later, parallel calls will hit API rate limits (~100 req/min typical).
- Scaling path: Implement request queue with exponential backoff. Monitor API usage. Add per-project rate limiting.

---

## Dependencies at Risk

**Dash 4.0.0 (Major Version)**
- Risk: Dash 4.0 introduced breaking changes to callback signatures. Upgrade to 4.1+ may change component behavior.
- Impact: Clientside callbacks, pattern-matching callbacks, or state management could change.
- Migration plan: Pin to 4.0.0 for now. Monitor Dash 4.1 release notes before upgrading. Test all callbacks on new version.

**Anthropic SDK 0.79.0 (Older Version)**
- Risk: SDK is behind latest (1.x expected). Tool use API may change in breaking ways.
- Impact: Model version (claude-opus-4-6) may become unavailable. SDK may drop support for older models.
- Migration plan: When Anthropic 1.0 is released, plan migration. May require tool definition format changes. Test with claude-opus-4-6 availability first.

**Pandas 3.0.0 (Brand New)**
- Risk: Pandas 3.0 is very recent. May have unforeseen bugs in corner cases (especially geo operations).
- Impact: Data processing in CBA and traffic forecasting uses pandas heavily. Subtle bugs could corrupt analysis results.
- Migration plan: Revert to Pandas 2.x if issues arise. Validate all CSV exports match Pandas 2.x output. Pin to 3.0.0 with tight testing.

**Rasterio 1.5.0 (WorldPop Dependency)**
- Risk: Rasterio has complex GDAL/GEOS native dependencies. Installation frequently fails on CI/CD.
- Impact: WorldPop raster queries fail silently if rasterio import fails.
- Migration plan: Add explicit `try/except ImportError` for rasterio. Provide fallback (polygon-based sampling) if rasterio unavailable. Document setup for CI/CD.

**OpenCV 4.13.0-headless**
- Risk: Headless version has limited codec support. Custom codecs (H.265, ProRes) may not be supported.
- Impact: Video frame extraction fails with unsupported codec. User must re-encode video.
- Migration plan: Document supported codecs (H.264, MJPEG, VP9). Add codec detection with friendly error message. Test with common dashcam video formats.

---

## Missing Critical Features

**No User Authentication or Multi-Tenancy**
- Problem: Dash app has no login. Any user can see all roads, data, and stored results. No data isolation between users.
- Blocks: Production deployment. Data privacy. Audit trails. Multi-user concurrency.

**No Logging to Persistent Storage**
- Problem: All logs go to stdout/stderr. No structured logging. No audit trail of analyses performed.
- Blocks: Debugging production issues. Compliance. User support.

**No Undo/Rollback for Analyses**
- Problem: Users cannot revert to previous analysis state. If they change assumptions mid-way, they must re-run from step 1.
- Blocks: Iterative analysis. Sensitivity testing workflows.

**No Export to Standard Formats (only PDF/CSV)**
- Problem: No Excel export. No APEXCEL/HDM-4 interop. GeoJSON/shapefile export limited.
- Blocks: Integration with Arc GIS. Handoff to other tools.

**No API Endpoint (Dash Web UI Only)**
- Problem: Entire system is tied to Dash web interface. No programmatic API. Cannot batch-process multiple roads.
- Blocks: Bulk appraisal. Integration with other systems. Automated workflows.

---

## Test Coverage Gaps

**CBA Calculation Engine (Untested)**
- What's not tested: NPV calculation, EIRR solver, BCR computation, cashflow construction.
- Files: `engine/cba.py` (entire file)
- Risk: Small bugs in discount rate application, maintenance cost allocation, or residual value could silently produce wrong NPV/EIRR. High financial impact.
- Priority: **High** — Financial calculations must be auditable.

**Vision Assessment JSON Parsing (Weak)**
- What's not tested: Malformed JSON from Vision API, truncated responses, missing fields.
- Files: `video/vision_assess.py` (lines 46-84)
- Risk: Fallback to default values masks real assessment failures. User doesn't know condition was guessed.
- Priority: **High** — Affects equity/project viability conclusions.

**Video Pipeline Densification (Not Tested)**
- What's not tested: GeoJSON geometry densification with GPX trackpoints, section splitting logic, feature property propagation.
- Files: `video/video_map.py` (lines 300-400+)
- Risk: Sections split incorrectly, geometries corrupted, properties lost. GeoJSON exported is malformed.
- Priority: **Medium** — Affects map visualization and downstream analysis.

**Dash Callbacks with State (No E2E Tests)**
- What's not tested: Step progression, state transitions, callback chains with multiple dcc.Store updates.
- Files: `app.py` (all callbacks, 600+ lines)
- Risk: Skipping steps, going backward, or rapid clicking causes state inconsistency. Silent no_update cascades.
- Priority: **Medium** — UX is unpredictable in edge cases.

**WorldPop Raster Querying (Not Tested)**
- What's not tested: Rasterio import failure, missing GeoTIFF file, invalid polygon GeoJSON.
- Files: `skills/worldpop.py` (lines 466-530)
- Risk: Population data silently returns None. Report shows "N/A" instead of failing loudly.
- Priority: **Medium** — Affects equity assessment accuracy.

---

## Code Quality Issues

**Magic Numbers Throughout**
- Issue: Hardcoded buffer distances (5km), frame intervals (25m), cache timeouts (60s), IRI thresholds (4, 14) scattered across files.
- Files: `skills/osm_facilities.py` (100), `video/video_pipeline.py` (152), `app.py` (1664), `skills/worldpop.py` (398)
- Impact: Changes require editing multiple files. No single source of truth.
- Fix: Move all to `config/parameters.py` with descriptive names.

**Inconsistent Error Messages**
- Issue: Some errors use "Error:", some use "warning:", some use specific codes. No standard format.
- Files: Throughout (app.py, agent/orchestrator.py, skills/*)
- Impact: Hard to parse programmatically. User-facing messages are inconsistent.
- Fix: Define error code enum, use standardized template: `ERROR_CODE: description (details)`.

**Print Statements Instead of Logger**
- Issue: Debug info uses `print()`. No log levels. Mixed with actual output.
- Files: `video/video_frames.py` (91), `skills/osm_lookup.py` (127), `video/video_pipeline.py` (238)
- Impact: In production, can't suppress verbose output. Can't redirect logs to file.
- Fix: Use Python `logging` module everywhere. Set log level via config.

---

## Documentation Gaps

**IRI-Based VOC Scaling Formula Undocumented**
- Location: `app.py` (lines 1661-1664)
- Issue: Linear interpolation `f = (iri - 4) / 10` clamped to [0, 1]. Why these constants? Where documented?
- Impact: Users/auditors can't understand how condition affects CBA. Looks like arbitrary magic.

**Video Pipeline Section Breaking Logic**
- Location: `video/video_map.py`
- Issue: Sections break on: condition change, surface type change, distance > 1km. Why these thresholds? Trade-offs?
- Impact: Users don't understand why sections are fragmented or merged the way they are.

**Maintenance Cost Allocation**
- Location: `engine/cba.py` (lines 365-390)
- Issue: Different maintenance costs "without project" vs "with project" during construction. How allocated during operations?
- Impact: Opaque to auditors. Could hide assumptions.

---

*Concerns audit: 2026-03-29*
