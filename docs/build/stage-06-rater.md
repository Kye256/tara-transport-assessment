# Stage 6. The rater: requests, a cost cap, a batch, and a pilot on 20 sections

## Objective

Ask a model to rate sections, safely: one request per section and pass carrying that section's
frames at native resolution, an answer held to the stage 5 schema, a US dollar cap that is checked
before anything is sent, and every result kept as either a rating or a stated failure. Then a
pilot on 20 sections that shows what rating costs and whether ratings repeat.

## Why

- **One request per section and pass.** The method rates sections, and extent comes from the
  share of a section's frames that show a distress, so the rater must see the section's frames
  together. About ten 1920 x 1080 frames is 26,910 visual tokens (2,691 each: one token per
  28 x 28 px patch, [vision guide](https://platform.claude.com/docs/en/build-with-claude/vision)),
  well inside one request and under the 20-image line above which a stricter size rule applies.
- **Only models that do not resize the frame.** Models of the high-resolution tier (Claude 4.7 and
  later) take a long edge up to 2,576 px; older ones shrink a 1920 px frame to 1,456 px. Rule 1
  forbids rating from a resized image, so the rating models are a short list in
  `config/parameters.py`, each image block carries `"transformations": {"oversized_image":
  "error"}` so the API refuses instead of resizing, and the file's bytes are sent untouched so the
  recorded hash is the hash of what the model saw.
- **A batch, because nobody is waiting.** The Message Batches API costs half and takes requests
  with images and structured outputs
  ([batch guide](https://platform.claude.com/docs/en/build-with-claude/batch-processing)). Most
  batches end within an hour. Results come back per `custom_id` as succeeded, errored, canceled
  or expired.
- **The schema is enforced by the API** (`output_config.format`,
  [structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)),
  and what a schema cannot express is checked by `validate_answer` from stage 5. A refusal or an
  answer cut off at `max_tokens` can still break the schema, so both are checked for.
- **A ceiling before, the bill after.** Before a run its highest possible cost is worked out
  (every image token, text counted high, every output token used) and reserved in a ledger. A
  run that would pass the cap is not sent. When results arrive the reservation is replaced by the
  cost of the tokens actually used.
- **A pilot cannot say a rating is right.** There is no reference survey to compare with: the
  engineer's is sealed. The pilot measures cost, failures, how often road is reported hidden, and
  agreement between two runs of one model and between models. A rater that disagrees with itself
  cannot agree with an engineer, so repeatability is the first thing worth knowing.

Checked while writing this brief: the installed SDK (`anthropic` 0.79.0) passes `output_config`
and `transformations` through to the wire unchanged, and one acceptance test keeps proving it.
The SDK therefore need not be raised for this stage. Prices and limits were read on 11 December
2026 and are settings, not facts for ever.

## Inputs

- Stage 5 built and merged (`condition/method`, `condition/rating.py`).
- `frames.csv` and `section_frames.csv` as stage 4 writes them.
- `acceptance/stage06/`, which defines done. Read it first.

## What to build

### 1. Settings in `config/parameters.py`

`RATING_MODELS` (model id to standard input and output price per million tokens, for
`claude-fable-5-2`, `claude-opus-5-5` and `claude-sonnet-5-5`), `RATING_BATCH_PRICE_FACTOR` 0.5,
`RATING_IMAGE_PATCH_PX` 28, `RATING_IMAGE_MAX_LONG_EDGE_PX` 2576, `RATING_IMAGE_MAX_TOKENS` 4784,
`RATING_MAX_IMAGES` 20, `RATING_MAX_TOKENS` 6000, `RATING_EFFORT` `"high"`, and the two numbers
used only for the cost ceiling. Each with a comment naming its source.

### 2. `condition/ledger.py`

`Ledger(path)`, an append-only JSON-lines file. `reserve(run_id, ceiling_usd, cap_usd, **more)`
raises `CapExceeded` and writes nothing when what is already committed plus the ceiling passes the
cap, and refuses a run id it has seen. `settle(run_id, actual_usd, **more)`. `committed_usd()`
counts, per run, the actual cost when known and the reservation when not. `entries()`.

### 3. `condition/rater.py`

- `image_tokens(width, height)`.
- `jobs(rows, section_length_m, spacing_m, sections=None) -> (jobs, empty)`: one job per pass and
  section from frames whose status is `ok` and that carry no flag, in chainage order. A job
  carries its `section_id` (such as `1+200`) and a `custom_id` of `<pass>-<section_index>`
  (such as `outbound-12`), because the Batches API takes only letters, digits, `-` and `_` in a
  `custom_id` and a section id holds a `+`. A pass id outside that set raises `RaterError`.
  Results are matched back to their jobs through `run.json`. Sections with no usable frame are
  returned apart, not dropped. More than 20 frames in a job raises `RaterError`.
- `build_request(method, prompt, job, model, root) -> dict`: the Messages parameters. The system
  text is the rendered prompt. Each frame is a `Frame n` text block and an image block whose data
  is the file's bytes. It refuses a model outside `RATING_MODELS`, a frame the model would resize,
  and a file whose hash differs from the one in `frames.csv`. It sets no `thinking` and no
  sampling parameter: current models refuse them.
- `cost_ceiling_usd(prompt, jobs, model)` and `actual_cost_usd(model, input_tokens, output_tokens)`.
- `run(out_dir, method, prompt, jobs, model, run_id, cap_usd=None, execute=False, client=None)`
  writes `ratings/<run_id>/run.json` (model, prompt and method versions and hashes, the jobs, the
  ceiling). Without `execute` it sends nothing and touches no ledger. With it, a cap is required,
  the ceiling is reserved in `ratings/ledger.jsonl`, and one batch is created. A run that already
  has a batch id is never sent again.
  (Amended by [stage 14](stage-14-rater-batches.md): a batch holds at most 256 MB, so a run is
  sent as several batches under the one reservation.)
- `collect(out_dir, method, prompt, run_id, client)` returns `None` while the batch runs.
  Otherwise it writes `ratings/<run_id>/ratings.jsonl`, one row per job in job order, and settles
  the ledger. A rated row is the stage 5 section rating plus `status: "rated"`, the answer as
  given, token usage and cost. Anything else is `status: "failed"` with `failure` (`errored`,
  `expired`, `canceled`, `no_result`, `refusal`, `max_tokens`, `invalid_json`,
  `invalid_answer`), a `detail`, the raw text where there is one, and the same provenance. A
  failed row carries no distresses. Nothing is retried on its own and nothing is filled in.
- `main(argv)`, reached as `python -m condition rate MANIFEST --model M --run-id R
  [--sections a,b | --pilot N] [--cap-usd X] [--execute] [--collect]`. It prints the number of
  requests, the ceiling, how many section passes have no usable frame, and `DRY RUN, nothing sent`
  unless `--execute` was given. `--execute` without `--cap-usd` is an error. The API client is
  created only for `--execute` and `--collect`, and reads its key from the environment.

### 4. `condition/pilot.py`

- `pick_sections(section_rows, n)`: up to `n` sections spread evenly along the road, from those
  every pass covers and none has thin. The same input gives the same sections.
- `compare(rows_a, rows_b)`: over sections both rated, the share of distress judgements with the
  same status, and for distresses both found, the share with the same degree and within one.
- `report(out_dir, run_ids)` writes `ratings/pilot_report.json`: per run the model, requests,
  rated, failures by kind, cost, cost per request and the share of frames reported not visible;
  per pair of runs the comparison. It says in a note that agreement is not correctness.

### 5. Housekeeping

Add `6` to `docs/build/built.txt` as the last step. Describe the `rate` command in
`condition/README.md` and in the `condition/` section of `CLAUDE.md`. Create
`docs/build/gate-C.md` with these questions and empty answers: (1) Is the cost per section
acceptable for the whole road? (2) Do two runs of one model agree well enough to go on? (3) On
ten sections looked at beside their contact sheets, does the rater report hidden road where road
is hidden, and are its distresses there? (4) Which model goes forward?

## Done when

`make verify STAGE=6` exits 0 and its last line is `STAGE 6 PASS`. That requires:

1. Every test in `acceptance/stage06/` passes (23 tests; none calls the API).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

Before the pull request is opened, run the command as a dry run on the real survey
(`--pilot 20`, each of the three models) and put the three lines it prints in the description.
The build does not use `--execute`.

## The pilot, after the build is merged

Not part of the build. It spends money and needs the person's go-ahead and an
`ANTHROPIC_API_KEY` in the environment, never in a file or a chat.

1. For each model: `rate --pilot 20 --run-id <model>-a --cap-usd <cap> --execute`, then
   `--collect` until it ends; then the same as `<model>-b`. Collect a run before sending the
   next, so the cap is tested against real cost and not against stacked ceilings.
2. `pilot.report` over all runs. Give the person `pilot_report.json` in words, and ten rated
   sections beside their contact sheets.
3. The person answers `docs/build/gate-C.md`.

## Constraints

- Work on branch `build/stage-06`, created from `main` after this spec and the stage 5 build are
  merged.
- No change under `acceptance/`, to `docs/build/stage-*.md` or to
  `condition/method/recap_flexible.yaml`.
- No test calls the API. No dependency is added or raised. No change to `video/`, `engine/` or
  `app.py`.
- No image is resized, re-encoded or cropped on its way to the model.
- No key is written to a file. No frame, rating of real road or coordinate is committed.
- A result that cannot be used is a failed row. No default rating, no repair of a broken answer.

## Not in scope

- Tuning the prompt, the effort setting or the choice of frames. Those change only on calibration
  data.
- A cropped rating view. A slice of the lower frame at native pixels would cut image tokens by
  more than half; it is measured against the whole frame after this pilot gives a baseline.
- Reconciling passes, segments, indices and the report (later stages).
- Local detection or segmentation models.
- Retrying failed requests, prompt caching and the Files API.

## Goal command

```text
/goal Implement stage 6 as specified in docs/build/stage-06-rater.md. Done when `make verify STAGE=6` exits 0 and its output in this conversation ends with "STAGE 6 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no dependency is added or raised; the API is never called and --execute is never used; nothing from a real survey is committed; work stays on branch build/stage-06. If a done-criterion cannot be met, write the reason to docs/build/stage-06-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 6: rater, cost cap and batch runner".
