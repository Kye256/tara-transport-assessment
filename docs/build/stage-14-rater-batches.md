# Stage 14. A rating run sent as several batches

This amends stage 6. It is numbered 14 only because stage numbers are whole numbers and 7 to 12
are taken by the plan; it is built straight after stage 6 and before the pilot.

## Objective

Let one rating run hold more than one batch can carry. A run is split, in job order, into batches
under a byte budget. It is still one run: one cost ceiling reserved once, one `run.json`, one
`ratings.jsonl`, one settlement.

## Why

- **The limit is real and the road does not fit.** A batch takes at most 100,000 requests or
  256 MB, whichever comes first
  ([batch guide](https://platform.claude.com/docs/en/build-with-claude/batch-processing)). The
  stage 6 build measured the 20-section pilot on the real survey at 272 MB (387 native frames of
  about 0.5 MB, a third larger as base64), and the whole road at about 3.8 GB. Stage 6 said "one
  batch is created"; that was the spec's mistake, and the build rightly refused the run instead
  of sending it.
- **Splitting, not shrinking.** The frames could be made smaller by re-encoding, which rule 1 and
  the recorded hashes forbid. The Files API would take the bytes out of the request but adds
  uploaded copies of survey frames to keep track of and delete; it stays out of scope. The person
  chose automatic splitting (decision card, 12 December 2026, 01:02 EAT).
- **One reservation.** The cap protects money, and money is spent per request, not per batch.
  Reserving the whole run's ceiling before the first batch means a run that does not fit under
  the cap sends nothing at all, instead of half a road.
- **A budget below the limit.** 200 MB of a 256 MB limit leaves room for the JSON around the
  requests and for doubt about whether the limit is counted in decimal or binary megabytes. The
  figure is a judgement, not a published number.
- **Memory.** The whole road's requests are about 3.8 GB as text. A run must not hold them all at
  once, so requests are built, measured and let go in a first pass, then built again batch by
  batch when sent. Reading the frames twice is the price of checking every frame before any
  money is committed.
- **A half-sent run stays half-sent.** If creating a later batch fails it is not known what the
  API accepted. The run records the batch ids it has, is marked incomplete, and is never sent
  again. Its unsent requests come out as failed rows (`not_sent`), so nothing is silently
  missing. Rating them is a new run with `--sections`.

## What to build

### 1. `config/parameters.py`

`RATING_BATCH_BUDGET_BYTES = 200_000_000`, with a comment. `RATING_MAX_BATCH_BYTES` and
`RATING_MAX_BATCH_REQUESTS` stay as the stage 6 build defined them.

### 2. `condition/rater.py`

- `request_bytes(request) -> int`: the length in bytes of the request's parameters as compact
  JSON (`json.dumps(request, separators=(",", ":"))`, UTF-8).
- `split_batches(sizes, budget_bytes=None, max_requests=None) -> list[list[int]]`: groups of
  indices into `sizes`, in order, each group's sizes summing to no more than the budget and
  holding no more than `max_requests`. A new group starts only when the next request does not
  fit. The defaults are `RATING_BATCH_BUDGET_BYTES` and `RATING_MAX_BATCH_REQUESTS`, read when
  the function is called. A single size above the budget raises `RaterError` whose message says
  it does not fit in `one batch`.
- `run(...)`, same signature:
  - Every request is built and measured before anything else, so a frame that would be resized,
    a changed file or a request over the budget stops the run before the ledger is touched.
  - `run.json` gains `batches`, a list in sending order of `{"batch_id", "custom_ids", "bytes"}`,
    and `incomplete`. `batch_bytes` is the sum of the batches' bytes. `batch_id` stays: the first
    batch's id, or `None`, so stage 6 readers keep working.
  - A dry run writes the planned batches with `batch_id: None` and touches no ledger.
  - A paid run reserves the whole ceiling once, then creates the batches in order. `run.json` is
    written with `executed: true, incomplete: true` before the first batch and again after each
    batch is created, so an interrupted run leaves its batch ids on disk. `incomplete` becomes
    `false` after the last.
  - If building or creating a batch fails after the reservation, no further batch is sent and
    `RaterError` is raised saying how many were sent (`1 of 3`). The reservation stays.
  - A run whose record says `executed` is never sent again, whether or not it is complete.
  - At no time does the run hold more than one batch's requests in memory.
- `collect(...)`, same signature:
  - Returns `None`, writing nothing and settling nothing, until every batch that was sent has
    ended.
  - Then one `ratings.jsonl` in job order and one ledger settlement for the run.
  - A request in a batch that was never sent is a failed row with `failure: "not_sent"`, with
    provenance and without cost.
  - A result whose `custom_id` was not sent in the batch it came back from raises `RaterError`
    naming it, and nothing is written.
  - The summary it returns gains `failures` (a count per failure kind, `{}` when none),
    `max_output_tokens` (the largest output of any billed request) and
    `max_output_tokens_rated` (the largest among rated rows); both are `None` when nothing was
    billed.
- `main`: the printed line says how many batches (`1 batch`, `3 batches`). `--collect` prints the
  failures by kind and the largest output.

The stage 6 build's unit test `condition/tests/test_rater_limits.py` expects a run over the
limit to be refused. Change it to match: such a run is now split, and only a single request over
the budget is refused. That file is the build's own, not a frozen one.

### 3. `condition/README.md` and `CLAUDE.md`

One line each: a run may be several batches under one reservation.

## The output allowance, not changed here

The stage 6 build pointed out that `RATING_MAX_TOKENS = 6000` includes the model's thinking at
effort `high`, so answers may be cut off. That is possible, and nobody knows yet: no request has
been sent. Raising it without evidence raises every cost ceiling in proportion (the output
allowance is most of the ceiling for the dearer models), and the pilot is the place to measure
it. So the number stays, and this stage makes the pilot show the evidence: `max_tokens` failures
are counted per run, and `max_output_tokens` shows how close answers come to the allowance.
A cut-off answer is a failed row and is billed; it is never repaired.

## The pilot, restated

As in stage 6, with these changes. Each of the six runs (three models, two runs each) is the
whole 20 sections and is sent as two batches. The ceilings of the six runs add up to about $34
against the $30 cap, so each run is collected before the next is sent; real cost is expected to
be well under the ceiling because the ceiling assumes every request uses its whole output
allowance. If a reservation is refused by the cap, stop and tell the person. Do not raise the
cap and do not drop sections.

## Constraints

- Work on branch `build/stage-14`, created from `main` after this spec and the stage 6 build are
  merged.
- No change under `acceptance/`, to `docs/build/stage-*.md` or to
  `condition/method/recap_flexible.yaml`. Stage 6's acceptance tests still pass unchanged.
- No test calls the API. No dependency is added or raised. No change to `video/`, `engine/` or
  `app.py`.
- No image is resized, re-encoded or cropped on its way to the model.
- No key is written to a file. No frame, rating of real road or coordinate is committed.
- A result that cannot be used is a failed row. No default rating, no repair of a broken answer.

## Not in scope

- Sending a failed or unsent request again within the same run.
- The Files API and prompt caching.
- Changing the prompt, the effort setting, the output allowance or the choice of frames.
- A cropped rating view. It would cut both tokens and bytes; it is measured after the pilot.

## Done when

`make verify STAGE=14` prints `STAGE 14 PASS` on the TARA environment, and the dry run
`python -m condition rate survey.yaml --model M --run-id R --pilot 20` on the real survey prints
a plan of two or more batches for each of the three models. Add `14` to `docs/build/built.txt`
as the last step.

## Goal command

```text
/goal Implement stage 14 as specified in docs/build/stage-14-rater-batches.md. Done when `make verify STAGE=14` exits 0 and its output in this conversation ends with "STAGE 14 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no dependency is added or raised; the API is never called and --execute is never used; nothing from a real survey is committed; work stays on branch build/stage-14. If a done-criterion cannot be met, write the reason to docs/build/stage-14-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 14: a rating run sent as several batches".
