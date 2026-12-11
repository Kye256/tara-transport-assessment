# Stage 4. Frames placed by the road they show, extreme frames flagged, passes side by side

## Objective

Take each frame at the moment the camera shows its target, record what can be measured about a
frame's quality, count the usable frames in every section, and give a person pages on which the
passes of a section sit side by side.

## Why

This brief was written after measuring 420 native frames of the Namungoona-Kakiri survey
(11 December 2026). The plan for this stage changed because of what was found.

- **A forward camera shows road ahead of the vehicle.** On that survey the road in the picture
  lies 6 m ahead at the bottom edge and about 23 m ahead near the top of the road, 11 m in the
  middle. Two passes driven in opposite directions therefore show the same patch of road from
  vehicle positions 12 to 46 m apart. Until now a frame was taken when the vehicle was on its
  target, so the two passes of one target did not show the same road.
- **Blur and exposure are not the problem.** No frame was blurred and none was badly exposed.
  Sharpness ran from 365 to 4,140 and no threshold on sharpness or exposure separated good frames
  from bad. So this stage records the measurements and flags only extremes. The second attempt
  within half a second that the plan described is dropped: there was nothing for it to fix.
- **Vehicles are the problem, and numbers cannot see them.** In 40 % of frames a vehicle hid
  part of the road, usually one ahead in the same lane, and neither sharpness nor exposure shows
  it. This stage does not try to detect it. The rater in stage 6 reports how much road each frame
  hides. The sheets built here let a person see it.
- After the look-ahead is removed the two passes still disagree by 4 to 29 m along the road at
  the three places checked, from GPS alone. Passes are therefore compared per 100 m section, not
  frame against frame.

## Inputs

- Stages 0 to 3 and 13 merged.
- `condition/frames.py` (`passing_times`, `extract_pass`, `coverage_summary`, `FIELDS`),
  `condition/contact.py` (`build_sheets`), `condition/manifest.py` (`Camera`),
  `condition/cli.py` (`run_frames`, `run_sheets`), `Centreline.project_signed`.
- `acceptance/stage04/`, which defines done. Read it first.

## What to build

### 1. The manifest

`camera.view_ahead_m` is new and optional: how far ahead of the vehicle the road in the middle of
the rating view lies, in metres. A person measures it for the camera mounting. `Camera.view_ahead_m`
is `None` when it is absent, and nothing stands in for it: frames are then placed by where the
vehicle was, the `frames` stage prints a line naming `view_ahead_m`, and `coverage.json` records
`null`. `condition/survey.example.yaml` already shows the field.

### 2. Placing frames

`frames.passing_times(line, trackpoints, spacing_m, section_length_m, view_ahead_m=0.0)`. A target
is passed when the vehicle is `view_ahead_m` short of it in its direction of travel: at
`target - view_ahead_m` going up-chainage and at `target + view_ahead_m` going down. `Target` and
`frames.csv` gain `vehicle_chainage_m`. Targets near an end of the road are reached from track
beyond that end, which `project_signed` already gives a chainage.

### 3. Measurements and flags

- `frames.view_metrics(view) -> dict` with `sharpness` (variance of the Laplacian, as now),
  `brightness` (mean grey, 0 to 255) and `bright_share` (share of pixels at 240 or above). All
  are measured on the rating view at native resolution, not on the whole frame: on the real
  survey the bright pixels of the whole frame are sky.
- `frames.csv` gains `brightness`, `bright_share` and `flags`.
- `frames.flag_rows(rows)` fills `flags` for rows that have a frame: `blurred` when sharpness is
  under 0.2 of the median of that pass's frames, `dark` when brightness is under 30,
  `washed_out` when `bright_share` is over 0.5; joined by `;`, empty when none applies. Rows
  without a frame get an empty value.
- The three numbers are named constants in `config/parameters.py`, with a comment that they
  catch extremes and were not tuned to separate good frames from bad.

### 4. Usable frames per section

`frames.section_summary(rows) -> list[dict]`, one row per pass and section, keys in
`frames.SECTION_FIELDS`: `pass_id`, `section_index`, `section_id`, `targets`, `ok`, `flagged`,
`usable` (frames with no flag), `thin` (usable under 0.6 of targets) and `causes` (counts of what
was lost, such as `no_video:3;dark:2`). `run_frames` writes it as `section_frames.csv` and adds
`flagged`, `thin_sections` and `view_ahead_m` to each pass in `coverage.json`. The shape of
`coverage.json` is otherwise unchanged.

A section is not thin because vehicles hid the road. This stage cannot know that, and the README
must say so.

### 5. Contact sheets

`contact.build_sheets(rows, out_dir)` keeps its signature and return value and writes:

- `sheets/index.html`: per pass, the number of sections, targets, frames, flagged frames and thin
  sections; under the heading "Thin sections", each thin section with its pass, usable count and
  causes, linked to its page; under the heading "All sections", a link to every section page.
- `sheets/sections/<section>.html` (for example `0_200.html`): a table with one row per target
  chainage and one column per pass. A cell holds a reduced picture that links to the native file
  used for rating, the frame's flags if it has any, and its speed and direction; or the words
  `no frame:` and the status when there is none.
- Reduced pictures, at most 480 px wide, under `sheets/`. They are for people. Nothing under
  `frames/` or `views/` is resized or rewritten.

The old per-pass sheet images go.

### 6. Unit tests in `condition/tests/test_phase1.py`

One change is allowed there: the assertion that `sheets/return/0_200.jpg` exists becomes an
assertion that `sheets/sections/0_200.html` exists.

### 7. Housekeeping

Add `4` to `docs/build/built.txt` as the last step. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md`. Create `docs/build/gate-A.md` with the three questions a
person answers from the sheets before stage 5 goes on, each with an empty answer:

1. Are distresses visible at this resolution?
2. Does the rating view show the carriageway and both shoulders? (On the real survey the road
   fills only about the bottom quarter of the frame.)
3. Does one frame every 10 m leave gaps, given how far ahead the camera sees?

## Done when

`make verify STAGE=4` exits 0 and its last line is `STAGE 4 PASS`. That requires:

1. Every test in `acceptance/stage04/` passes (12 tests; the real-footage test is skipped with a
   printed reason when there is no survey to read).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

The real-footage test must also pass before the build's pull request is opened. It cuts about 60
frames and takes under a minute, but `make verify` also reruns stage 2's real-footage test, about
27 minutes on four cores. Put the line it prints in the pull request description. If it fails, do
not change the test or the constants to make it pass. Write what was found to
`docs/build/stage-04-BLOCKED.md` and stop.

## Constraints

- Work on branch `build/stage-04`, created from `main` after this spec and the stage 3 build are
  merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- No rating image is resized. Reduced pictures are written only under `sheets/`.
- This repository is public. No coordinate, frame or picture from a real survey is committed.
- Nothing is guessed: no look-ahead is assumed, and a frame is never called usable or unusable on
  the strength of something this stage cannot measure.

## Not in scope

- Detecting vehicles, wipers or glare. The rater reports hidden road in stage 6.
- Measuring the look-ahead from the footage, and a look-ahead that changes with gradient.
- Lining the two passes up along the road beyond the look-ahead.
- Choosing the crop for the rating view. That is `camera.crop`, set by a person after Gate A.
- Resuming an interrupted extraction. The whole road and both passes take about 30 minutes.

## Goal command

```text
/goal Implement stage 4 as specified in docs/build/stage-04-frames.md. Done when `make verify STAGE=4` exits 0 and its output in this conversation ends with "STAGE 4 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened except the one change to condition/tests/test_phase1.py that the brief lists; no file under video/, engine/ or app.py is changed; no API call is made; nothing from a real survey is committed; work stays on branch build/stage-04. If TARA_SURVEY_DIR or the store settings are set, the real-footage test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-04-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 4: frame placement, quality flags and contact sheets".
