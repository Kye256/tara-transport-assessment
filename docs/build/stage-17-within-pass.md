# Stage 17. Agree within a drive, keep both sides

## Objective

Compare ratings only within one drive along the road, and let each direction keep its own value.

## Why

- **The rule of stage 9 treats two drives as repeats of each other, and they are not.** Driving out and back,
  the camera looks at opposite lanes. An edge break on one side is a disagreement by that rule.
- **On the pilot it settled almost nothing that was found.** Two runs of one model over 20 sections: all 21
  distresses that a rating found waited for a person. Within a single drive, the same two runs were
  within one step of each other in 13 of 23 cases.
- The person responsible for the project chose this on 25 December 2026.

This is reasoning from the pilot and from what the camera can see, not a published rule. It makes the queue
shorter. It does not show that any rating is right.

### What this changes, and what it costs

- **Ratings that confirm each other must be of the same drive.** Two runs are needed per drive.
- **A difference between drives is recorded (`passes_differ`), not queued.** Some of those differences will
  be errors, because both cameras see part of both lanes. Nobody is asked about them any more. They can
  be listed, and stage 7's calibration data can show how many are real.
- **A fault in one drive no longer empties the other.** A failed, missing, thin or off-line rating withholds
  only that drive's values. The section still counts as waiting until that drive is settled.
- **The section's value is its worse drive, whole**, as before for ratings one step apart. Lengths and counts
  of two drives are not added: both cameras can see the same pothole. So a section's metres are those of its
  worse side, and potholes per kilometre can be too low where both lanes have them.

## Inputs

- Stages 9 and 10 merged.
- `condition/consensus_rules.yaml` version 0.2 and `acceptance/stage17/`, which this specification supplies. The
  numbers in the rules file are unchanged. The tests of stages 9 and 10 stay as they are and must still pass.

A consensus made under version 0.1 keeps its name and is refused under 0.2; build it again under a new name.

## What to build

### 1. `condition/consensus.py`

- `combine` is unchanged and is applied to the ratings of one pass at a time.
- Each distress of a record gains `passes`: for every pass that has usable frames in the section, the result of
  `combine` (or no value, when that pass is withheld), with its `reasons`. A pass that is not covered is not there.
- The distress itself is worked out from `passes`. `queued` with no value when any pass waits. Otherwise the most
  severe judged pass, whole, with `taken_from`; `not_assessable` only when no pass could be judged. Its
  `confidence` is `person` if a person decided any pass, else the lowest. `reasons` holds every pass's reasons
  once, `ratings` all ratings, `differs_by` as before. `decision` is that of the pass taken.
  `passes_differ` is true when at least two passes are judged and not all have the same status, degree and
  extent.
- `queue.csv` gains `passes`, those that wait (`;` between them). It keeps one row per section and distress.
  A new `passes.csv` has one row per section, pass and distress. `summary.json` gains `passes_differ`, the
  number of section and distress pairs, and `describe` prints it with what it means.
- `record_decision(..., pass_id=None)`; `record_decisions` takes the decisions keyed by distress or by
  `(distress, pass_id)`. With a pass, the decision is for that pass. Without one it is for each pass of that
  distress that has no agreed value, and never replaces an agreed one; it is refused when nothing waits or was
  decided. Each line in `decisions.jsonl` has `pass_id` (`null` when none was named). The latest line that applies
  to a pass counts. The assessed length, when not given, is the longest that a rating of that pass had there.

### 2. `condition/review.py`

A form for each pass that waits, with fields named `<distress>.<field>.<pass>`, and only that pass's ratings
beside it. Fields without a pass are still accepted, for every pass that waits.

### 3. Exports

- `passes.csv` in the export: one row per section, pass and distress, with `direction` from
  `pass_agreement.csv`, the values, `confidence`, and the sources and `image_list_sha256` of that pass's pictures.
- `sections.csv` gains `<id>_from_pass` after the other columns of each distress.
- The report says that a section shows the worse of the drives, and names the other drive's result where they
  differ when a section is pointed at. The HDM-4 field list says that potholes are those of the worse drive.

### 4. Housekeeping

`condition/README.md` and `CLAUDE.md`. Add `17` to `docs/build/built.txt` as the last step.

## Constraints

- Work on branch `build/stage-17`. No change under `acceptance/`, to `docs/build/stage-*.md`,
  `condition/consensus_rules.yaml` or `condition/method/recap_flexible.yaml`.
- No API call, no new dependency, no change to `video/`, `engine/` or `app.py`. Nothing from a real survey is
  committed.

## Not in scope

Lane by lane condition, adding up the two sides, and any change to the numbers in the rules file.

## Done when

`make verify STAGE=17` prints `STAGE 17 PASS`.

## Goal command

```text
/goal Implement stage 17 as specified in docs/build/stage-17-within-pass.md. Done when `make verify STAGE=17` exits 0 and its output in this conversation ends with "STAGE 17 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md, condition/consensus_rules.yaml or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made and no dependency is added; nothing from a real survey is committed; work stays on branch build/stage-17. If a done-criterion cannot be met, write the reason to docs/build/stage-17-BLOCKED.md and stop. Or stop after 30 turns.
```
