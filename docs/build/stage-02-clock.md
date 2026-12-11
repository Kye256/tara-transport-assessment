# Stage 2. Clock check: confirm the camera clock against GPS

## Objective

Use the time in the clip filenames as it is, and before any frame is cut confirm, for each pass,
that it agrees with the GPS clock. Stop when the footage clearly says otherwise. Nothing measured
here is applied on its own.

## Why

Frames are placed on the road by time: the GPS says where the vehicle was at a moment, and the
clip filename says when the clip started. An error of one second moves a frame about 10 m at
survey speed.

On the Namungoona-Kakiri survey the camera takes its time from the phone, which is set by
satellite, so the filename clock is trusted. The check stays because this is open software:
other people will bring footage from cameras whose clocks were set by hand, or with the wrong
time zone in the manifest, and a wrong clock is otherwise silent.

The check was chosen by measuring on the real clips (11 December 2026). When the vehicle turns,
the whole picture slides sideways, and the GPS heading changes at the same moment. Matching those
two over a whole pass gave -0.25 s (correlation 0.64) and +0.35 s (0.42), each standing 0.30 or
more above the next best offset. Shorter pieces are not reliable: 10 to 45 % of two-minute
windows were wrong by up to 118 s, so the check is run once on the whole pass. Three other
methods failed on the same footage and are not to be tried again: stops, the amount of motion
against GPS speed (the first version of this brief), and pitch against acceleration.

The thresholds below rest on two passes of one survey. That is thin evidence. They are named
constants so that a second survey can show whether they hold.

## Inputs

- Stages 0, 1 and 13 merged.
- `condition/sync.py` (`Clip`, `gps_speed_series`, `video_motion_series`, `stop_check`),
  `condition/ingest.py` (`pass_clips`), `condition/cli.py` (`run_sync`, `run_frames`).
- `acceptance/stage02/`, which defines done. Read it first, including `helpers.py`.
- Draft pull request 13 (branch `build/stage-02`) holds the first, failed build. Its changes to
  `condition/cli.py`, `condition/sync.py` and the frames stage are still what this brief asks for
  and may be reused. Its `condition/clock.py` method is not.

## Sign convention

`measured_offset_s` is the number of seconds that would have to be added to a time taken from a
clip filename to get GPS time. A camera clock that is 7 s fast gives -7.
`camera.clock_correction_s` in the manifest uses the same sign.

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
- `check_clock(times, yaw, trackpoints) -> dict` with keys:
  - `status`: `"confirmed"`, `"disagrees"` or `"unconfirmed"`.
  - `measured_offset_s`: what the bends say, or `None` when unconfirmed. No candidate value is
    put here.
  - `correlation`: strength of the match at the best offset, or `None`.
  - `margin`: how far that correlation stands above the best one found more than 5 s away, or
    `None`.
  - `reason`: empty when confirmed, otherwise a sentence a person can act on. For a disagreement
    it gives the measured value and names `camera.clock_correction_s`.
- Method.
  1. GPS heading rate: positions put on a ten-a-second grid (not interpolated across a dropout
     longer than 3 s), averaged over 2 s, turned into a heading, and differenced. It is left out
     where the vehicle is slower than 2 m/s, because heading means nothing there.
  2. Yaw is put on the same grid and averaged over 2 s.
  3. The two are compared by ordinary (signed) correlation at every offset within plus or minus
     120 s, in steps of 0.1 s, and the best is refined with a parabola through the peak. Signed,
     so that left and right bends both count.
- The match is clear when at least 60 s of video overlaps GPS heading rate, the correlation is at
  least 0.3, the margin is at least 0.15, and the best offset is not at the edge of the search
  range.
  - Clear, and within 1.5 s of zero: `confirmed`.
  - Clear, and further from zero: `disagrees`.
  - Not clear: `unconfirmed`. A road with no bends, too little video, a clock that jumped, and
    clips that do not belong to the track all end here. That is reported, not worked round.
- Thresholds, including the 1.5 s tolerance, are named constants in `config/parameters.py`.

### 2. The manifest

`camera.clock_correction_s` is optional and defaults to 0. It is a number of seconds added to
every clip time, entered by a person who has found the camera clock to be wrong. The software
never writes it. `condition/survey.example.yaml` shows it, commented out.

### 3. The `sync` stage

`run_sync` checks every pass, with the manifest's correction already added to its clip times, and
writes `sync.json` with `clock_correction_s` and, per pass, `clock` (the dict above plus
`accepted_unconfirmed`, a boolean) and `clips`. The file is written even when the run then stops.

- All passes confirmed: the run goes on.
- Any pass disagrees: the command exits non-zero and its message gives the measured value and
  names `clock_correction_s`. No switch overrides this. The person finds out why, and either
  fixes the inputs or enters the correction and runs again, after which the check should confirm.
- Any pass unconfirmed: the command exits non-zero and its message names the switch
  `--accept-unconfirmed-clock`. With that switch the run continues on the camera clock as it is
  and `accepted_unconfirmed` is recorded as true. The switch is for a person who has checked the
  clock another way, for example by filming the phone's clock at the start of the drive.

`stop_check` and `--skip-stop-check` are removed. `video_motion_series` goes too if nothing uses
it.

### 4. The `frames` stage

`run_frames` uses the clip times with the manifest's correction added, and nothing else. It stops
with a message that mentions the sync stage when `sync.json` is missing, has no result for a
pass, was written with a different `clock_correction_s`, or holds a result that is neither
confirmed nor accepted.

### 5. Unit tests in `condition/tests/test_phase1.py`

The synthetic survey those tests use is a straight road, so its clock cannot be confirmed. These
changes, and only these, are allowed there:

- `test_stop_check_verifies_good_clock_and_catches_bad` is replaced by a test that the straight
  synthetic survey is reported unconfirmed with no measured value. Its check that a wrong time
  zone is an error stays.
- `test_cli_stops_on_failed_sync` is replaced by a test that the run stops on the unconfirmed
  clock and names `--accept-unconfirmed-clock`.
- The tests that run the whole pipeline pass `--accept-unconfirmed-clock`, and their assertions
  on `stop_check` in `sync.json` become assertions that `clock.accepted_unconfirmed` is true.

No distance tolerance changes.

### 6. Housekeeping

Add `2` to `docs/build/built.txt` as the last step. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md`. Add `docs/build/stage-02-BLOCKED.md` from pull request 13
unchanged, as the record of the method that failed, and close pull request 13.

## Done when

`make verify STAGE=2` exits 0 and its last line is `STAGE 2 PASS`. That requires:

1. Every test in `acceptance/stage02/` passes (23 tests; the real-footage test is skipped with a
   printed reason when there is no survey to read).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

The real-footage test must also pass before the build's pull request is opened: both passes
confirmed. Run it in a cloud session that has the store settings (the survey is pulled from the
bucket by `acceptance/conftest.py`) or with `TARA_SURVEY_DIR` set. It reads all 96 clips and
takes about twelve minutes on four cores. If it fails, do not change the test or the thresholds
to make it pass. Add the status, measured offset, correlation, margin and reason for each pass
to `docs/build/stage-02-BLOCKED.md`, and stop. That is a finding for a person.

## Constraints

- Work on a new branch `build/stage-02-yaw`, created from `main` after this spec is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- No rating image is resized. `condition/views.py` and `condition/frames.py` stay free of resizing.
- Nothing is guessed: an unconfirmed clock never yields a number, and a measured value is never
  applied by the software.

## Not in scope

Comparing the two passes (stage 3), reading the on-screen overlay, reading GPS recorded inside
the video file, per-clip offsets, drift within a pass (0.2 to 0.7 s an hour on the real survey),
a search for whole-hour time zone mistakes, and a second way to confirm a road with no bends.

## Goal command

```text
/goal Implement stage 2 as specified in docs/build/stage-02-clock.md. Done when `make verify STAGE=2` exits 0 and its output in this conversation ends with "STAGE 2 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened except the changes to condition/tests/test_phase1.py that the brief lists; no file under video/, engine/ or app.py is changed; no API call is made; work stays on branch build/stage-02-yaw. If TARA_SURVEY_DIR or the store settings are set, the real-footage test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-02-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 2: clock check against GPS".
