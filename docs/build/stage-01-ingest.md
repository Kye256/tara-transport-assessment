# Stage 1. Ingest and manifest drafting

## Objective

Point the tool at a survey folder and get a clear inventory and a draft manifest, with bad or
unrelated clips set aside and nothing guessed on the person's behalf.

## Inputs

- Stage 0 merged (`tools/verify.py`, `make verify`).
- `condition/manifest.py` (`load_manifest`), `condition/sync.py` (`Clip`, `clip_start_utc`,
  `probe_clips`, `clips_for_pass`, `SyncError`), `condition/cli.py`.
- `acceptance/stage01/`, which defines done. Read it first, including `helpers.py`.
- What the first real run found (10 Dec 2026, Namungoona to Kakiri): the clips folder holds 240
  files; 96 belong to the two passes; one, `2026_12_10_160800_00.MP4`, is truncated and starts 4
  seconds after the return pass ends; the rest are from other dates or have no GPS. `probe_clips`
  aborted on the truncated file, so the run needed a folder of symlinks. Both passes share one
  folder. Clip names are local time (UTC+3).

## What to build

### 1. `condition/ingest.py`

- `pass_clips(clips_dir: Path, utc_offset_hours: float, trackpoints: list[dict]) -> list[Clip]`.
  The readable clips that overlap the trackpoints in time, in time order. An unreadable file is
  skipped when it lies outside the pass. It raises `SyncError` naming the file when it lies
  inside: its filename start time falls between the pass start minus the longest readable clip
  duration in the folder and the pass end. A video file with no time in its name is skipped.
- The inventory behind the command below, as functions with type hints and docstrings.

A clip is unreadable when OpenCV cannot open it or it reports no frames or no frame rate.

### 2. Command `python -m condition ingest <clips_dir> <gpx> [<gpx> ...] --utc-offset-hours H --out DIR`

Reached through `condition.cli.main`, alongside the existing stages. `--utc-offset-hours` is
required: it is the zone of the time in the clip filenames, and it is not guessed.

It writes `DIR/ingest.json`:

```json
{
  "utc_offset_hours": 3,
  "passes": [
    {"id": "pass_1", "gpx": "/abs/path.gpx", "start_utc": 0.0, "end_utc": 0.0,
     "length_km": 26.1, "primary": false, "clips": ["name.MP4"],
     "gaps": [{"after": "name.MP4", "start_utc": 0.0, "seconds": 30.0}]}
  ],
  "files": [
    {"name": "name.MP4", "readable": true, "start_utc": 0.0, "duration_s": 60.0,
     "pass": "pass_1", "reason": ""}
  ]
}
```

- One pass per GPX file, numbered `pass_1`, `pass_2` in time order. `length_km` is the track
  length. The longest pass is `primary`. `clips` are file names in time order.
- `gaps`: every place inside a pass where the next clip starts more than 2 seconds after the
  previous one ends. A gap is reported and is not an error.
- `files`: every video file in the folder, once. `pass` is null for a file in no pass, and
  `reason` then says why, containing one of: `unreadable`, `outside` (readable, overlaps no
  pass), `no time in filename`. `start_utc` and `duration_s` are null when unknown.
- Times are epoch seconds in UTC.

It writes `DIR/survey.draft.yaml`: a manifest with `camera.utc_offset_hours`, the passes (ids as
above, `clips_dir` and `gpx` as absolute paths, the primary flag), `out_dir`, and the defaults for
section length, frame spacing and image format. The four fields only a person can supply,
`survey_id`, `road_name`, `surface_type` and `chainage_origin`, are present and empty, with a
comment at the top listing them. `load_manifest` must reject the draft until they are filled.

Exit status: 0 on success. Non-zero, with a message on standard error and no draft manifest
written, when an unreadable clip lies inside a pass (the message names the file) or when no clip
overlaps any GPX file (the message mentions `--utc-offset-hours`).

### 3. Use it in the existing stages

`run_sync` and `run_frames` in `condition/cli.py` call `ingest.pass_clips` in place of
`probe_clips` followed by `clips_for_pass`, so a truncated clip outside a pass no longer stops a
run and no symlink folder is needed.

### 4. Harness correction

`tools/verify.py::frozen_violations` must compare the working tree with the merge-base of `base`
and `HEAD`, not with `base` itself. Otherwise a build branch fails as soon as a later stage's
spec is merged to `main`. `acceptance/stage01/test_harness_merge_base.py` covers this.

### 5. Housekeeping

Raise the stage number in `.github/workflows/ci.yml` to 1. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md` with the new command. Remove the note about the symlink
workaround if one was added anywhere.

## Done when

`make verify STAGE=1` exits 0 and its last line is `STAGE 1 PASS`. That requires:

1. Every test in `acceptance/stage01/` passes (8 tests; the real-footage test is skipped with a
   printed reason when `TARA_SURVEY_DIR` is unset).
2. Stage 0's acceptance tests and the unit tests still pass.
3. The rule checks report nothing. In particular `condition/ingest.py` has no broad `except`
   without a `raise`.

On the Mac, with `TARA_SURVEY_DIR` set to a folder holding `clips/` (the clips folder, or a link
to it) and `gpx/` (the two survey GPX files only), the real-footage test must also pass: 96 clips
across two passes, the return pass primary at 32.5 km, the truncated clip listed as unreadable and
in no pass, no gaps on the return pass, and the two real recording gaps on the outbound pass
(18 s and 30 s; corrected on 10 Dec 2026 after the first real run, when the spec wrongly expected none). If that test fails, do not change it. Write what was found to
`docs/build/stage-01-BLOCKED.md` and stop.

## Constraints

- Work on branch `build/stage-01`, created from `main` after stage 0 is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- Nothing is guessed: no default clock offset, surface type, origin or road name.
- No frame is resized anywhere in this stage.

## Not in scope

Reading the on-screen overlay, map matching, clock sync (stage 2), any change to how frames are
chosen.

## Goal command

```text
/goal Implement stage 1 as specified in docs/build/stage-01-ingest.md. Done when `make verify STAGE=1` exits 0 and its output in this conversation ends with "STAGE 1 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made; work stays on branch build/stage-01. If TARA_SURVEY_DIR is set, the real-footage test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-01-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 1: ingest and manifest drafting".
