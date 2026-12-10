# Stage 2. Clock sync by matching video motion to GPS speed

## Objective

Measure, for each pass, how far the camera's clock is from the GPS clock, apply that offset when
frames are cut, and refuse to go on when the measurement cannot be trusted. The offset is measured
from the footage, never assumed.

## Why

Frames are placed on the road by time: the GPS says where the vehicle was at a moment, and the
clip filename says when the clip started. An error of one second moves a frame about 10 m at
survey speed. The stop-based check from phase 1 failed on the real survey (it reported +80 s and
-50 s when a check by eye found the clocks within 3 s), because a dashcam picture is rarely still
when the vehicle is stopped in traffic. The two passes also disagree by 20 to 35 m near Kakiri,
which a clock error of 1 to 2 s would explain. That explanation is untested; stage 3 tests it.

## Inputs

- Stages 0 and 1 merged.
- `condition/sync.py` (`Clip`, `gps_speed_series`, `video_motion_series`, `stop_check`),
  `condition/ingest.py` (`pass_clips`), `condition/cli.py` (`run_sync`, `run_frames`).
- `acceptance/stage02/`, which defines done. Read it first, including `helpers.py`.

## Sign convention

`offset_s` is the number of seconds to add to a time taken from a clip filename to get GPS time.
A camera clock that is 7 s fast gives `offset_s = -7`.

## What to build

### 1. `condition/clock.py`

- `motion_series(clips: list[Clip]) -> tuple[np.ndarray, np.ndarray]`. Filename-clock epoch times
  and a motion strength that rises with vehicle speed, at least twice a second. Suggested
  measure: the median optical-flow magnitude between two consecutive frames in the lower middle
  of the picture, where the road is, on small grey copies of the frames
  (https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html). Shrinking frames here is
  allowed because this measures motion only; say so in a comment. It must not be done in
  `condition/views.py` or `condition/frames.py`.
- `estimate_offset(times, motion, trackpoints) -> dict` with keys:
  - `status`: `"verified"` or `"unverified"`.
  - `offset_s`: the measured offset, or `None` when unverified. No candidate value is put here.
  - `correlation`: strength of the match at the chosen offset, between 0 and 1, or `None`.
  - `windows`: the pass cut into pieces of about two minutes, each
    `{"start_utc", "offset_s", "correlation"}`, with `offset_s` `None` where a piece gives no
    answer.
  - `reason`: empty when verified, otherwise a sentence a person can act on.
- Method. Compare motion with GPS speed at every candidate offset within plus or minus 120 s and
  take the offset where they agree best. Use a rank correlation, because motion rises with speed
  but not in proportion. Refine the best offset to better than the sampling step. GPS speed is
  not interpolated across a dropout longer than 3 s.
- A result is `verified` only when all of these hold: at least 60 s of video overlaps GPS speed;
  the speed varies enough to tell; the correlation is strong; the best offset is not at the edge
  of the search range; and the pieces that give an answer agree with the whole to within 1.5 s.
  Otherwise it is `unverified` with the reason.
- Thresholds are named constants in `config/parameters.py`.

### 2. The `sync` stage

`run_sync` measures every pass and writes `sync.json` with, per pass, `clock` (the dict above plus
`accepted_unverified`, a boolean) and `clips`. The file is written even when the run then stops.

If any pass is unverified the command exits non-zero and its message names the passes and the
switch `--accept-unverified-sync`. With that switch the run continues, `accepted_unverified` is
recorded as true, and no offset is applied to that pass. The switch is for a person who has
checked the clock by eye.

`stop_check` and `--skip-stop-check` are removed. `video_motion_series` goes too if nothing uses
it.

### 3. The `frames` stage

`run_frames` reads `sync.json` and adds each pass's `offset_s` to its clip start times before
choosing frames. It stops with a message that mentions the sync stage when `sync.json` is
missing, has no result for a pass, or holds an unverified result that was not accepted. It never
assumes an offset of zero on its own.

### 4. Unit tests in `condition/tests/test_phase1.py`

These changes, and only these, are allowed there, because they test the check this stage removes:

- `test_stop_check_verifies_good_clock_and_catches_bad` is replaced by a test that the synthetic
  survey's clock is verified near zero, and that the clip written 10 s late is measured as
  `offset_s` near -10.
- `test_cli_stops_on_failed_sync` is replaced by a test that the 10 s late clip now runs to the
  end with frames in the right place.
- Assertions on `stop_check` in `sync.json` become assertions on `clock`.
- In `test_full_run_extracts_right_frames_and_reports_gaps` the allowed distance between a frame
  and its target may rise from 10 m to 15 m, because a measured offset carries a small error.

### 5. Housekeeping

Raise the stage number in `.github/workflows/ci.yml` to 2. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md`.

## Done when

`make verify STAGE=2` exits 0 and its last line is `STAGE 2 PASS`. That requires:

1. Every test in `acceptance/stage02/` passes (18 tests; the real-footage test is skipped with a
   printed reason when `TARA_SURVEY_DIR` is unset).
2. The acceptance tests of stages 0 and 1 and the unit tests pass.
3. The rule checks report nothing.

On the Mac, with `TARA_SURVEY_DIR` set as in stage 1, the real-footage test must also pass: both
passes verified, each within 3 s of zero. It reads all 96 clips and takes several minutes. If it
fails, do not change the test or the thresholds to make it pass. Write to
`docs/build/stage-02-BLOCKED.md` the status, offset, correlation, reason and window offsets for
each pass, and stop. A method that does not work on real footage is a finding for a person.

## Constraints

- Work on branch `build/stage-02`, created from `main` after this spec is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- No rating image is resized. `condition/views.py` and `condition/frames.py` stay free of resizing.
- Nothing is guessed: an unverified clock never yields a number.

## Not in scope

Comparing the two passes (stage 3), reading the on-screen overlay, per-clip offsets, clock drift
within a pass beyond reporting the windows.

## Goal command

```text
/goal Implement stage 2 as specified in docs/build/stage-02-clock.md. Done when `make verify STAGE=2` exits 0 and its output in this conversation ends with "STAGE 2 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened except the four changes to condition/tests/test_phase1.py that the brief lists; no file under video/, engine/ or app.py is changed; no API call is made; work stays on branch build/stage-02. If TARA_SURVEY_DIR is set, the real-footage test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-02-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 2: clock sync by speed matching".
