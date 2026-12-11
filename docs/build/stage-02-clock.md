# Stage 2. Clock sync by matching the picture's yaw to GPS heading

## Objective

Measure, for each pass, how far the camera's clock is from the GPS clock, apply that offset when
frames are cut, and refuse to go on when the measurement cannot be trusted. The offset is measured
from the footage, never assumed.

## Why

Frames are placed on the road by time: the GPS says where the vehicle was at a moment, and the
clip filename says when the clip started. An error of one second moves a frame about 10 m at
survey speed.

Two methods have already failed on the real Namungoona-Kakiri survey, and this brief replaces the
second of them:

- The stop check from phase 1 reported +80 s and -50 s when a check by eye found the clocks
  within 3 s. A dashcam picture is rarely still when the vehicle is stopped in traffic.
- Matching the amount of motion in the picture to GPS speed (the first version of this brief)
  gave correlations of 0.36 and 0.30 and two-minute answers scattered from -67 to +104 s. Asphalt
  has too little texture: the road moves about 0.3 px a frame in a 320 px wide copy.

What works was found by measuring on the real clips (11 December 2026), not by reasoning. When the
vehicle turns, the whole picture slides sideways, and the GPS heading changes at the same moment.
Matching those two over a whole pass gave -0.25 s (correlation 0.64) and +0.35 s (0.42), each
standing 0.30 or more above the next best offset. Free ten-minute windows all fell within 1 s of
the whole-pass answer. Two-minute windows did not: 10 to 45 % of them were wrong by up to 118 s,
because two minutes often hold too few bends. Stops and pitch were also tried and failed. This is
why the method below locks on the whole pass and uses long windows only to check for drift.

The thresholds below were set from those two passes of one survey. That is thin evidence. They
are named constants so that a second survey can show whether they hold.

## Inputs

- Stages 0, 1 and 13 merged.
- `condition/sync.py` (`Clip`, `gps_speed_series`, `video_motion_series`, `stop_check`),
  `condition/ingest.py` (`pass_clips`), `condition/cli.py` (`run_sync`, `run_frames`).
- `acceptance/stage02/`, which defines done. Read it first, including `helpers.py`.
- Draft pull request 13 (branch `build/stage-02`) holds the first, failed build. Its changes to
  `condition/cli.py`, `condition/sync.py` and the frames stage are still what this brief asks for
  and may be reused. Its `condition/clock.py` method is not.

## Sign convention

`offset_s` is the number of seconds to add to a time taken from a clip filename to get GPS time.
A camera clock that is 7 s fast gives `offset_s = -7`.

Yaw and heading rate are both positive when the vehicle turns to the right.

## What to build

### 1. `condition/clock.py`

- `yaw_series(clips: list[Clip]) -> tuple[np.ndarray, np.ndarray]`. Filename-clock epoch times
  and the sideways slide of the picture, positive when the vehicle turns right, about ten times a
  second. Measured as minus the median horizontal optical flow between two consecutive frames, in
  the band of rows from 30 % to 60 % of the picture height, on small grey copies of the frames
  (https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html). Shrinking frames here is
  allowed because this measures motion only; say so in a comment. It must not be done in
  `condition/views.py` or `condition/frames.py`.
- `estimate_offset(times, yaw, trackpoints) -> dict` with keys:
  - `status`: `"verified"` or `"unverified"`.
  - `offset_s`: the measured offset, or `None` when unverified. No candidate value is put here.
  - `correlation`: strength of the match at the chosen offset, or `None`.
  - `margin`: how far that correlation stands above the best one found more than 5 s away, or
    `None`.
  - `windows`: ten-minute pieces of the pass, each starting five minutes after the last, each
    `{"start_utc", "offset_s", "correlation"}`, with `offset_s` `None` where a piece gives no
    answer. A pass shorter than ten minutes has an empty list.
  - `reason`: empty when verified, otherwise a sentence a person can act on.
- Method.
  1. GPS heading rate: positions put on a ten-a-second grid (not interpolated across a dropout
     longer than 3 s), averaged over 2 s, turned into a heading, and differenced. It is left out
     where the vehicle is slower than 2 m/s, because heading means nothing there.
  2. Yaw is put on the same grid and averaged over 2 s.
  3. The two are compared by ordinary (signed) correlation at every offset within plus or minus
     120 s, in steps of 0.1 s, and the best is refined with a parabola through the peak. Signed,
     so that left and right bends both count.
  4. The same search is run freely on each window.
- A result is `verified` only when all of these hold: at least 60 s of video overlaps GPS heading
  rate; the correlation is at least 0.3; the margin is at least 0.15; the best offset is not at
  the edge of the search range; where there are windows, at least half of them give an answer
  (correlation at least 0.3, margin at least 0.1, not at the edge); and every window that answers
  agrees with the whole pass to within 1.5 s. Otherwise it is `unverified` with the reason.
- A road with no bends cannot be measured this way. That is reported as unverified, not worked
  round.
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

The synthetic survey those tests use is a straight road, so its clock cannot be measured. These
changes, and only these, are allowed there:

- `test_stop_check_verifies_good_clock_and_catches_bad` is replaced by a test that the straight
  synthetic survey is reported unverified with no offset. Its check that a wrong time zone is an
  error stays.
- `test_cli_stops_on_failed_sync` is replaced by a test that the run stops on the unverified
  clock and names `--accept-unverified-sync`.
- The tests that run the whole pipeline pass `--accept-unverified-sync`, and their assertions on
  `stop_check` in `sync.json` become assertions that `clock.accepted_unverified` is true.

No distance tolerance changes. A measured offset being applied is tested in `acceptance/stage02/`.

### 5. Housekeeping

Add `2` to `docs/build/built.txt` as the last step. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md`. Add `docs/build/stage-02-BLOCKED.md` from pull request 13
unchanged, as the record of the method that failed, and close pull request 13.

## Done when

`make verify STAGE=2` exits 0 and its last line is `STAGE 2 PASS`. That requires:

1. Every test in `acceptance/stage02/` passes (21 tests; the real-footage test is skipped with a
   printed reason when there is no survey to read).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

The real-footage test must also pass before the build's pull request is opened: both passes
verified, each within 3 s of zero, with at least three windows answering. Run it in a cloud
session that has the store settings (the survey is pulled from the bucket by
`acceptance/conftest.py`) or with `TARA_SURVEY_DIR` set. It reads all 96 clips and takes about
twelve minutes on four cores. If it fails, do not change the test or the thresholds to make it
pass. Add the status, offset, correlation, margin, reason and window offsets for each pass to
`docs/build/stage-02-BLOCKED.md`, and stop. A method that does not work on real footage is a
finding for a person.

## Constraints

- Work on a new branch `build/stage-02-yaw`, created from `main` after this spec is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- No rating image is resized. `condition/views.py` and `condition/frames.py` stay free of resizing.
- Nothing is guessed: an unverified clock never yields a number.

## Not in scope

Comparing the two passes (stage 3), reading the on-screen overlay, per-clip offsets, correcting
drift within a pass (it was 0.2 to 0.7 s an hour on the real survey and is only checked), and a
fallback for roads with no bends.

## Goal command

```text
/goal Implement stage 2 as specified in docs/build/stage-02-clock.md. Done when `make verify STAGE=2` exits 0 and its output in this conversation ends with "STAGE 2 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened except the changes to condition/tests/test_phase1.py that the brief lists; no file under video/, engine/ or app.py is changed; no API call is made; work stays on branch build/stage-02-yaw. If TARA_SURVEY_DIR or the store settings are set, the real-footage test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-02-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 2: clock sync by yaw matching".
