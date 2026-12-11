# Stage 3. Referencing: the road's limits and how each pass sits on the line

## Objective

Cut the road out of the GPS track at a start and an end that a person gives, so that chainage
0+000 is where the road starts, and report for every pass and every section whether the pass
covers it, which way it was driven and how far its track sits from the reference line.

## Why

Until now chainage 0 was simply the end of the primary track nearest `chainage_origin`. On the
Namungoona-Kakiri survey the return track runs on through the roundabout where the road starts
and onto another road, so every chainage came out about 210 m too high and the first two sections
were not on the road at all. The far end has the same problem. A track is a record of a drive,
not of a road: where the road starts and ends is a fact a person supplies.

The first run also showed the two passes disagreeing by 20 to 35 m near Kakiri. Stage 2 has since
confirmed both camera clocks to within half a second, which is 4 to 7 m at survey speed, so the
clock does not explain it. This stage measures what GPS alone can measure about the passes: where
each one ran, in which direction, and how far to the side. It cannot measure a disagreement along
the road between two passes; see "Not in scope".

## Inputs

- Stages 0, 1, 2 and 13 merged.
- `condition/reference.py` (`Centreline`, `build_centreline`, `sections_geojson`,
  `save_centreline`, `load_centreline`), `condition/manifest.py`, `condition/cli.py`
  (`run_reference`), `condition/frames.py` (`passing_times`).
- `acceptance/stage03/`, which defines done. Read it first, including `helpers.py`.

## What to build

### 1. The manifest

- `chainage_origin` keeps its name and is still required. Its meaning is now exact: chainage
  0+000 is the place on the primary pass's track nearest this point.
- `road_end: {lat, lon}` is new and optional. The road ends at the place on the primary track
  nearest this point. Without it the road runs to the end of the track, and the output says so.
  If `road_end` is present, both `lat` and `lon` are required.
- `Manifest` gains `end_lat` and `end_lon`, `None` when there is no `road_end`.
- `condition/survey.example.yaml` already shows `road_end`. The message printed with the manifest
  drafted by `python -m condition ingest` mentions it as an optional field to fill.

### 2. `condition/reference.py`

- `build_centreline(trackpoints, origin_lat, origin_lon, end_lat=None, end_lon=None)`.
  The line starts at the place on the track nearest the origin and ends at the place nearest the
  end. Chainage rises from start to end whichever way the track was driven. With no end, the road
  runs from the start to the end of the track that is further away along it. Track outside the
  limits is not part of the line.
  - A limit more than 50 m from the track raises `ValueError` naming the field
    (`chainage_origin` or `road_end`) and the distance.
  - A start and end at the same place raise `ValueError`.
- `Centreline.limits`, a dict saved and loaded with the line: `track_length_m`, `length_m`,
  `start_point_to_track_m`, `end_point_to_track_m` (`None` with no end), `end` (`"road_end"` or
  `"end of track"`), `trimmed_before_start_m`, `trimmed_after_end_m`.
- `pass_agreement(line, trackpoints, section_length_m) -> list[dict]`, one row per section:
  - `section_index`, `section_id`.
  - `coverage`: the share of the section, from 0 to 1, spanned by consecutive trackpoints no more
    than 3 s apart. A GPS dropout is not bridged.
  - `points`: trackpoints that fall in the section.
  - `lateral_m`: the median distance of those points from the line, signed: positive to the
    right when facing increasing chainage. `None` when not covered.
  - `direction`: `"increasing"` or `"decreasing"`. `None` when not covered.
  - `status`: `"not_covered"` when coverage is under 0.5; otherwise `"ok"` when `lateral_m` is
    within 15 m of the line and `"off_line"` when it is not.
  - Trackpoints beyond either end of the road, or more than 100 m from the line, are left out.
    They are not folded into the first or last section.
- The numbers above (50 m, 3 s, 0.5, 15 m, 100 m) are named constants in `config/parameters.py`.

### 3. The `reference` stage

`run_reference` builds the line with the manifest's limits and writes, besides `centreline.json`
and `sections.geojson`:

- `reference.json`: `primary_pass`, `sections`, `section_length_m`, the keys of
  `Centreline.limits`, and `passes`, giving for each pass the number of sections with each status.
- `pass_agreement.csv`: columns `pass_id` and the row keys above, one row for every pass and
  every section. A value that is `None` is written as an empty cell, never as zero.

It needs only GPS, so it runs without clips. An `off_line` or `not_covered` section does not stop
the run: it is reported. A limit too far from the track does stop it, before anything is written.

### 4. The `frames` stage

No change of method. Frames are cut for targets on the cut line only, so nothing outside the
limits is photographed, and a frame's chainage is measured from the road's start. Make sure
trackpoints beyond an end of the road do not give a passing time to a target inside it.

### 5. Unit tests in `condition/tests/test_phase1.py`

No change should be needed: the synthetic survey's origin is at the end of its track. If a test
there fails, find out why before touching it.

### 6. Housekeeping

Add `3` to `docs/build/built.txt` as the last step. Update `condition/README.md` and the
`condition/` section of `CLAUDE.md`.

## Done when

`make verify STAGE=3` exits 0 and its last line is `STAGE 3 PASS`. That requires:

1. Every test in `acceptance/stage03/` passes (21 tests; the real-survey test is skipped with a
   printed reason when there is no survey to read).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

The real-survey test must also pass before the build's pull request is opened. It reads GPS only
and takes seconds, but `make verify` also reruns stage 2's real-footage test, which takes about
27 minutes on four cores. Run it in a cloud session that has the store settings or with
`TARA_SURVEY_DIR` set. Put the line it prints about the outbound pass (sections covered, sections
off the line, lateral distances) in the pull request description: it is the first measurement of
how the two passes sit against each other. If the test fails, do not change the test or the
constants to make it pass. Write what was found to `docs/build/stage-03-BLOCKED.md` and stop.

## Constraints

- Work on branch `build/stage-03`, created from `main` after this spec and the stage 2 build are
  merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No new dependency.
- This repository is public. No coordinate from a real survey goes into code, tests, documents,
  commit messages or the pull request. The real-survey test finds its limits on the track by
  distance for that reason.
- Nothing is guessed: no limit is inferred from the shape of the track, and a section a pass did
  not cover has empty values.

## Not in scope

- Finding the road's limits automatically, or from a road database.
- Disagreement along the road between two passes. GPS cannot show it, because each pass is placed
  by its own GPS. It needs the same object to be found in both passes' pictures.
- The distance between the vehicle and the pavement a frame shows. A forward camera shows road
  that is ahead of the vehicle, so two passes driven in opposite directions show the same patch
  of road from positions some tens of metres apart. This may be the 20 to 35 m seen near Kakiri.
  That is a hypothesis, not a finding. `direction` is recorded here so that a later stage can
  correct for it once the distance has been measured.
- Stitching a road from several tracks, and roads driven as one out-and-back track.
- Stopping the run on `off_line` sections.

## Goal command

```text
/goal Implement stage 3 as specified in docs/build/stage-03-reference.md. Done when `make verify STAGE=3` exits 0 and its output in this conversation ends with "STAGE 3 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made; no real survey coordinate is written anywhere; work stays on branch build/stage-03. If TARA_SURVEY_DIR or the store settings are set, the real-survey test must run and pass, not be skipped. If a done-criterion cannot be met, write the reason to docs/build/stage-03-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 3: road limits and pass agreement".
