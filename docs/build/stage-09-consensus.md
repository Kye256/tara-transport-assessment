# Stage 9. Review and consensus

## Objective

Turn several ratings of the same section into one record with a stated confidence, and send the
doubtful ones to a person, whose decision is kept apart from what the models said.

## Why

- **One rating cannot show its own doubt.** The stage 6 pilot rated the same 20 sections six
  times. Two runs of one model repeat well or poorly depending on the model, and different models
  agree on "present or not" only a little better than chance would give. Where ratings differ,
  picking one silently would hide exactly what a reader needs to know.
- **Agreement is not accuracy.** Raters that share a blind spot agree. The record says how far
  ratings agree and the printed summary says that this does not show any of them is right. That
  question belongs to stages 7, 8 and 12.
- **Most judgements are "absent".** On the pilot about nine in ten were. A share of high
  confidence over all judgements therefore looks good whatever happens to the distresses found, so
  the summary counts the judgements where at least one rating found something apart.
- **Nothing fills a gap.** A failed or missing rating, a thin section or a pass off the line
  withholds the section's values. The rating that did arrive does not stand in (standing rule 2).

### Choices that are this project's own

No manual covers combining several machine ratings of one set of pictures, so these are the plan's
rules, held in `condition/consensus_rules.yaml` (part of this specification) and open to change.

- **A step** is one degree or one extent code. `absent` counts as degree 0, so absent against
  degree 1 is one step (TMH9 calls degree 1 difficult to discern) and against degree 2 is two.
  Extent is compared only among the ratings that found the distress.
- **The value is one whole rating, the more severe one**, not the worst of each number. Degree,
  length and count then come from one answer that a person can check against its frames. The cost:
  when the higher degree came with the smaller extent, the smaller extent is recorded.
- **All ratings of a section count alike**, across runs, passes and models, as the plan says. Two
  passes look at opposite lanes, so they can differ and both be right (an edge break on one side).
  The record therefore says what the ratings differ by: `run`, `model` or `pass`.
- **A pass with no usable frame in a section is noted, not queued.** The real outbound track
  starts about 6 km along the road; two runs of the other pass can still agree there.
- **A person who decides here has seen the models' answers.** People lean towards an answer they
  are shown, so every decision is marked `saw_model_output` and must never be used as a reference
  for measuring the models. Stage 7's rating page hides them for that reason.

## Inputs

- Stages 0 to 6 and 13 to 16 merged. From the output folder: `sections.geojson`,
  `pass_agreement.csv`, `frames.csv`, `section_frames.csv` and `ratings/<run>/` of collected runs.
- `condition/consensus_rules.yaml` and `acceptance/stage09/`, which this specification supplies.

Stages 7 and 8 are not needed: which model is better is not decided here, and all runs given are kept.

## What to build

### 1. `condition/consensus.py`

- `load_rules(path=DEFAULT_RULES) -> Rules` (frozen: `id`, `version`, `sha256`, `min_ratings`,
  `medium_max_steps`, `withhold_section`, `withhold_distress`, `note`). `ConsensusError`, naming the
  fault, when a key is missing or a reason is unknown, missing or listed twice. `disagreement` and
  `too_few_ratings` must be in `withhold_distress`, and section reasons cannot be there.
- `combine(rules, ratings) -> dict` for one distress. A rating is a stage 5 distress row plus
  `run_id`, `pass_id`, `model` and `assessed_length_m`. The result has `status` (`present`,
  `absent` or `queued`), `degree`, `extent`, `affected_length_m`, `assessed_length_m`, `count`,
  `at_m`, `reason`, `confidence` (`high`, `medium` or `None`), `reasons`, `taken_from` (run and
  pass), `differs_by` and `ratings` (as given). A queued one has no value. The order of the
  ratings never changes the value. `differs_by` holds `run`, `model` or `pass` when two ratings
  that differ only in that respect give different ratings (a different run of the same model on
  the same pass; another model on the same pass; the same run on another pass).
- `build(manifest, method, rules, run_ids, name, out_dir=None) -> dict`, the summary. It writes to
  `consensus/<name>/` in the output folder (or `out_dir`):
  - `consensus.jsonl`: one record per section rated by any run, in road order, with `section_id`,
    `section_index`, `start_m`, `end_m`, `length_m` (from `sections.geojson`), `confidence`,
    `queued` (distress ids waiting), `section_reasons` (`reason`, `run_id`, `pass_id`, `detail`),
    `distresses`, `comments`, `runs` (id, model, prompt version and hash), the method and rules
    ids, versions and hashes, and `image_sha256`.
  - `consensus.csv` (one row per section and distress), `queue.csv` (what waits and why) and
    `summary.json`.
  Lengths are held to the section's true length: the rater counts a short last section as 100 m.
  A section's confidence is `queued` if anything waits, else `person` if a person decided
  anything, else the lowest of its distresses.
- It refuses, writing nothing: fewer than two runs, a run twice, unknown or not collected; rows
  rated with another method file; runs that saw different pictures of the same pass and section,
  or pictures that are not in `frames.csv` (chainage may have moved between them); a missing
  input file; a bad name; a name already used with other runs, method or rules. The same inputs
  give byte-identical files.
- `record_decision(out_dir, method, name, section_id, distress, decision, by, now=None)` checks a
  person's decision, appends it to `consensus/<name>/decisions.jsonl` (who, when, what, a note,
  `saw_model_output: true`) and rebuilds the record. The latest decision for a distress counts; none
  is removed. `present` needs a degree of 1 to 5, an affected length above 0 and within the
  assessed length, and a count where one is asked; extent is worked out from the lengths.
  `not_assessable` needs a reason; `absent` carries nothing. The assessed length is the longest any
  rating had there; when no rating exists the person must give it. The decided distress has
  confidence `person`, a `decision` (who, when, note), and keeps its `ratings` and `reasons`.
- `describe(summary) -> str`: the share of rated sections at each confidence, the queue length, the
  same for judgements where something was found, why sections wait, and the sentence that agreement
  does not show that any rating is right.

### 2. `condition/review.py`

- `make_server(manifest, method, name, by, port=0)`: a standard-library web server on 127.0.0.1
  only. `/` lists what waits. `/section/<id>` shows the frames of each pass at their native size, a table
  of what each rating said per distress (status, degree, extent, count, chainages, reason,
  comment, failure), and a form for what waits with nothing filled in. Posting it saves every
  entry or, if one is wrong, none. Blank entries go on waiting.
- Everything a model or a file supplied is escaped. A post needs the token printed in the form; any
  request whose `Host` is not this server is refused (403). Only frames that the rating runs list are
  served, as the files themselves.

### 3. Commands

- `python -m condition consensus survey.yaml --runs a,b --name N` prints `describe`.
- `python -m condition review survey.yaml --name N --by "Name" [--port P]`. `--by` is required.
- Errors go to standard error with exit code 1.

### 4. Housekeeping

`condition/README.md` and the `condition/` section of `CLAUDE.md`. Add `9` to
`docs/build/built.txt` as the last step.

## Constraints

- Work on branch `build/stage-09`. No change under `acceptance/`, to `docs/build/stage-*.md`,
  `condition/consensus_rules.yaml` or `condition/method/recap_flexible.yaml`.
- No API call, no new dependency, no change to `video/`, `engine/` or `app.py`.
- Rating files are never written to. Nothing from a real survey is committed.

## Not in scope

- Choosing the better model, weighting models, or tuning the rules.
- Telling lanes apart. Combining the two directions into one carriageway needs a decision on what a
  pass speaks for, and that needs calibration data.
- Longer segments and exports (stage 10).

## Done when

`make verify STAGE=9` prints `STAGE 9 PASS`. With `TARA_RATED_SURVEY` naming a `survey.yaml` whose
output folder holds collected runs, the last test prints the confidence shares and the queue length
for them; without it that test is skipped.

## Goal command

```text
/goal Implement stage 9 as specified in docs/build/stage-09-consensus.md. Done when `make verify STAGE=9` exits 0 and its output in this conversation ends with "STAGE 9 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md, condition/consensus_rules.yaml or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made and no dependency is added; nothing from a real survey is committed; work stays on branch build/stage-09. If a done-criterion cannot be met, write the reason to docs/build/stage-09-BLOCKED.md and stop. Or stop after 30 turns.
```
