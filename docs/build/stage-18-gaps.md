# Stage 18. What the pictures do not show is a gap, not a question

## Objective

Record "not assessable" as a gap in the survey, and stop asking a person about it.

## Why

- **It is most of the queue, and a person sees the same pictures.** On the pilot (two runs of one model, 20
  sections), 58 of the 64 judgements that waited for the strongest finder had a rating that could not tell, mostly
  because of a wet road or soil over the edge. Looking again does not dry the road.
- The person responsible for the project chose this on 31 December 2026.

This is a judgement, not a published rule. It makes the queue shorter and says more plainly what the survey does
not know. It does not show that any rating is right.

### The one exception

**A finding that nothing confirms still waits.** When one rating saw an edge break and the other could not tell,
recording a gap would hide what was seen. The pilot has 4, 2 and 0 of these for the three models.

### What this changes, and what it costs

- **Where one rating says "not found" and the other cannot tell, the answer is a gap, not "not found".** It is about
  a third to a half of the gaps in the pilot.
- **With more than two ratings, those that could judge must be more than half.** Otherwise two that saw
  nothing would speak for four that could not tell. The share is `min_judged_share` in the rules file, set by
  judgement.
- **Nobody is asked about a gap any more**, so a rater that gives up too easily makes gaps that no person sees. They
  are listed and counted for that reason. A person can still fill one by naming the drive.
- **A section with a gap can now count as rated.** Its worst degree speaks only for what could be judged, so every
  output must say where the gaps are.

## Inputs

- Stage 17 merged.
- `condition/consensus_rules.yaml` version 0.3 and `acceptance/stage18/`, which this specification supplies. It also
  changes the checks that held the old rule: in `acceptance/stage09/test_consensus.py` one case changes, one test is
  turned round, one made-up section gets a finding so that it still waits, and the case "none could tell" moves to stage 18; in `acceptance/stage17/test_passes.py` one assertion
  now says that there is no value, not which reason. They pass with the code before and after this stage.

A consensus made under an earlier version keeps its name and is refused; build it again under a new name.

## What to build

### 1. `condition/consensus.py`

- `load_rules` reads `min_judged_share`, a number of at least 0 and below 1.
- `combine`: enough ratings could judge when they are at least `min_ratings` and more than `min_judged_share` of
  the ratings given. When not enough could, none found the distress, at least one could not judge it and
  `not_assessable` is in `note`: `status` is `not_assessable`, `confidence` and every value `None`, `reasons` is
  `["not_assessable"]`, and `reason` holds what the raters gave, each once, joined by `; `. Otherwise not enough
  is `too_few_ratings`, which waits. A disagreement waits as before, and so does everything that a rules file lists
  under `withhold_distress`.
- A pass that is withheld (failed, missing, thin, off line) waits, whatever its ratings say.
- Each distress gains `gap_passes`: the passes whose status is `not_assessable`, by rule or by a person.
- The confidence of a section leaves gaps out. It is `None` when nothing in the section could be judged.
- `consensus.csv` gains `gap_passes` (`;` between them). A new `gaps.csv` has a row per section, pass and distress
  with `reason`, `decided_by` and `decided_at`. `summary.json` gains `gaps`: `judgements`, `sections`, `sections_all`
  (nothing could be judged) and `by_distress`; `describe` prints them.
- `load` refuses records without `gap_passes`.

### 2. Exports

- `sections.csv`: `gaps` names the distresses with a gap in any drive; `<id>_gap_passes` says which.
- `gaps.csv` in the export: the rows of `passes.csv` that are not assessable.
- The report: the opening says in how many of the rated sections something could not be judged, and which
  distresses most. Pointing at a section names the drive that could not tell. The table of homogeneous sections no
  longer says "all rated" where there are gaps.

### 3. Housekeeping

`condition/README.md` and `CLAUDE.md`. Add `18` to `docs/build/built.txt` as the last step.

## Constraints

- Work on branch `build/stage-18`. No change under `acceptance/`, to `docs/build/stage-*.md`,
  `condition/consensus_rules.yaml` or `condition/method/recap_flexible.yaml`.
- No API call, no new dependency, no change to `video/`, `engine/` or `app.py`. Nothing from a real survey is
  committed.

## Not in scope

Any change to what the raters are asked, to thin or failed ratings, and planning a second survey from the gaps.

## Done when

`make verify STAGE=18` prints `STAGE 18 PASS`.

## Goal command

```text
/goal Implement stage 18 as specified in docs/build/stage-18-gaps.md. Done when `make verify STAGE=18` exits 0 and its output in this conversation ends with "STAGE 18 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md, condition/consensus_rules.yaml or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made and no dependency is added; nothing from a real survey is committed; work stays on branch build/stage-18. If a done-criterion cannot be met, write the reason to docs/build/stage-18-BLOCKED.md and stop. Or stop after 30 turns.
```
