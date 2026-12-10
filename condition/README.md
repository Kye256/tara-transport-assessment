# condition: section-based condition engine (v2)

Phases 0 and 1 only. No API calls happen here yet.

```
venv/bin/python -m condition all survey.yaml      # or: sync | reference | frames | sheets
```

| Stage | What it does | Output in `out_dir` |
|---|---|---|
| `sync` | Places each clip on the GPS clock using `camera.utc_offset_hours`, then checks it by comparing when the picture is still with when the GPS says the vehicle stopped. Stops the run if they disagree by more than 2 s. | `sync.json` |
| `reference` | Builds the chainage line from the primary pass and cuts it into fixed sections. | `centreline.json`, `sections.geojson` |
| `frames` | For every 10 m of road and every pass, keeps the sharpest of three frames at native resolution, plus the crop that will be rated. Road with no GPS or no video is listed, not filled in. | `frames/`, `views/`, `frames.csv`, `coverage.json` |
| `sheets` | One overview image per section and pass for a person to check. Thumbnails are for viewing only. | `sheets/index.html` |

Rules the code enforces:

- A rating view is a pixel slice of the original frame. It is never resized. A view over 2576 px on the long edge or 4784 visual tokens raises an error, because the API would downscale it.
- A stop check of `unverified` means the clips contain under 20 s of standstill, so the clock could not be confirmed. Check `sheets/` against a known landmark before trusting chainage.
- Passes may share one clips folder. Each pass uses only the clips that overlap its GPX in time, so unrelated footage in the folder is ignored.
- Clip names must contain the start time as `YYYYMMDD_HHMMSS` (underscores optional).

Tests: `venv/bin/python -m pytest condition/tests` (synthetic GPX and video, about 3 s).
