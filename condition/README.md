# condition: section-based condition engine (v2)

Phases 0 and 1 only. No API calls happen here yet.

## Start with ingest

```
venv/bin/python -m condition ingest <clips_dir> <gpx> [<gpx> ...] --utc-offset-hours 3 --out <dir>
```

Give it the clips folder and one GPX file per pass. `--utc-offset-hours` is the zone of the time in
the clip filenames (3 for East Africa Time); it is required and never guessed. It writes:

- `ingest.json`: each pass (time range, length, its clips, any gaps between clips) and every video
  file in the folder with the pass it belongs to or the reason it belongs to none (`unreadable`,
  `outside every pass`, `no time in filename`).
- `survey.draft.yaml`: a manifest with the passes filled in. Fill in `survey_id`, `road_name`,
  `surface_type` and `chainage_origin` yourself, then save it as `survey.yaml`. The longest pass is
  marked primary.

Passes can share one clips folder, and unrelated or damaged clips can stay in it. The run stops only
when an unreadable clip lies inside a pass, or when no clip overlaps any GPX file (usually a wrong
clock offset).

## Keep a verified copy in the store

A survey's clips and GPX files can be kept in a private Cloudflare R2 bucket, so a cloud session can
work on real footage without the machine the clips came from.

```
venv/bin/python -m condition store push <dir>/ingest.json --clips-dir <clips_dir> --survey-id <id>            # dry run
venv/bin/python -m condition store push <dir>/ingest.json --clips-dir <clips_dir> --survey-id <id> --execute  # send
venv/bin/python -m condition store pull <id> --to <folder>
```

- Settings come from four environment variables and nowhere else: `TARA_STORE_ENDPOINT`
  (`https://<account id>.r2.cloudflarestorage.com`), `TARA_STORE_BUCKET`, `TARA_STORE_ACCESS_KEY_ID`,
  `TARA_STORE_SECRET_ACCESS_KEY`. Use a read and write key to push and a read-only key to pull. Keys
  are never written to a file in this repository; `tools/rule_checks.py` fails the build if one is.
- `push` sends only the clips that `ingest.json` assigns to a pass, and the GPX files. `--also NAME`
  adds one more file that `ingest.json` lists. Nothing else in the folder can be sent.
- Each upload carries a checksum the server verifies. The manifest (`store-manifest.json`: name,
  size and SHA-256 of every file) is written last, so an interrupted push leaves no manifest and a
  rerun sends only what is missing. A survey id is never overwritten with different files.
- `pull` checks every file's size and SHA-256 against the manifest before putting it in place, skips
  files already present and correct, and fails naming the file on any mismatch.
- With the four variables and `TARA_STORE_SURVEY_ID` set, and `TARA_SURVEY_DIR` unset, the
  real-footage tests pull the survey themselves into `TARA_STORE_CACHE` (default
  `~/.cache/tara-surveys`).
- Not yet confirmed against a real bucket: this was built and tested against a stand-in. If R2
  refuses an upload, the fix belongs in `client_from_env` and is recorded here.

### Copy a survey from Google Drive into the store

When the clips are already in a Google Drive folder, a cloud session can copy them to the store so
they are not uploaded from the original machine a second time.

```
venv/bin/python -m condition.drive_copy <drive folder id> --survey-id <id>            # dry run
venv/bin/python -m condition.drive_copy <drive folder id> --survey-id <id> --execute  # copy
```

- The Drive folder must also hold `ingest.json` and `checksums.sha256`, both made on the machine
  the clips came from (`shasum -a 256 *.MP4 *.gpx > checksums.sha256`). Without the checksum list
  nothing is copied: it is the only proof that a file reached Drive unchanged.
- Only files that `ingest.json` lists are read. Each download is checked against the checksum list
  before it is accepted, and the verified copies go through the same `store push` as any other.
- The dry run downloads only the two small text files, compares Drive's own checksums with the
  list, and prints what would be copied.
- Drive access comes from the environment: `TARA_DRIVE_SERVICE_ACCOUNT_JSON` (the JSON key, or base64 of it, of a service account
  the folder is shared with as Viewer, which can read that folder only) or
  `TARA_DRIVE_ACCESS_TOKEN` (a short-lived token with the `drive.readonly` scope). The store
  variables must hold a key that can write.
- Not yet confirmed against real Drive or a real bucket: built and tested against stand-ins.

## Then run the stages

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
