# Stage 16. An answer format the API accepts, checked against the real API

This amends stages 5 and 6. Built out of numeric order, before the pilot can run.

## Objective

Change the answer schema to a form the API compiles, turn the model's answer back into the
stage 5 answer before anything else reads it, and make a paid run impossible from the command
until the real API has accepted the schema.

## Why

- **The pilot's first run failed whole, at no cost.** All 40 requests of the first run came back
  `invalid_request_error: The compiled grammar is too large, which would cause performance
  issues.` Structured outputs compile the schema into a grammar and refuse one that is too large;
  the documented limits (16 parameters with unions, 24 optional parameters) are not the whole
  rule, and the page says so
  ([schema complexity limits](https://platform.claude.com/docs/en/build-with-claude/structured-outputs#schema-complexity-limits)).
  The stage 5 schema had 15 distresses, each a choice of three object shapes. That was under the
  16-union line and still too large. The spec was wrong to rely on the documented numbers alone.
- **What was tried on the real API (12 Dec 2026, text only, about $0.01).** Removing the unions
  but keeping one object per distress (6.4 KB) was refused the same way on all three rating
  models. A list of one item shape with the distress id as an enum (1.2 KB) compiled on all
  three. So size is what counts, and the list form is the one specified here.
- **What the list gives up, and how it is kept.** A list cannot promise every distress once, and
  one shape for all statuses cannot forbid a degree on an absent distress. Both are checked after
  the answer arrives. An answer that breaks them is a failed row (`invalid_answer`), never
  repaired: an "absent" with a degree is a contradiction, and guessing which half the model
  meant would be a silent fallback.
- **The rest of the engine does not change.** The list is turned into the stage 5 answer (keyed
  by distress id, the three shapes) at one place, so `validate_answer`, `section_rating`, stored
  rows and their tests stay as they are.
- **A new prompt version.** The instructions for filling the answer change, so the prompt is
  `section_v2`. No rating was ever made with `section_v1`, but a version whose text changes
  under the same name would break rule 6. This is a format change, not tuning (rule 4).
- **No test can catch this without the API.** Every stage 6 test stood in for the API, so none
  compiled the grammar. The only honest check is one real request. It is small (text only, 16
  output tokens, under one cent), it is a paid call, so it follows rule 5 (a cap, a dry run by
  default), and the command refuses a paid run until it has passed for that model and that
  schema.

## What to build

### 1. `condition/method/__init__.py`

- `answer_schema(method)`: an object with `frames` (as now), `distresses`, `comment`.
  `distresses` is a list of one closed item shape with every field required:
  `id` (enum of the asked distress ids, in method order), `status` (enum `present`, `absent`,
  `not_assessable`), `degree` (integer enum 0 to 5), `frames` (list of integers), `count`
  (integer), `reason` (string). No `anyOf`, `oneOf`, `allOf`, `$ref`, `$defs` and no list-valued
  `type` anywhere. Its JSON is under 2,000 bytes.
- `answer_from_wire(method, wire) -> dict`: the stage 5 answer. `frames` and `comment` pass
  through. Each distress becomes `{"status": "present", "degree", "frames"[, "count"]}`,
  `{"status": "absent"}` or `{"status": "not_assessable", "reason"}`, keyed by id in method
  order. `AnswerError`, naming the distress, when:
  - a distress asked is missing, appears twice (`twice`), or an id is not asked (`not asked`);
  - a field of an item is missing;
  - `present` has a degree outside 1 to 5, or a count other than 0 for a distress with no count;
  - `absent` or `not_assessable` has a degree other than 0, any frame, or a count other than 0;
  - `not_assessable` has an empty reason.
  `reason` on `present` or `absent` is dropped. An answer whose `distresses` is already keyed by
  id is returned unchanged, so stored rows and older fixtures still read. The rules that need the
  frames (frames visible, at least one frame, a count of at least 1) stay in `validate_answer`.
- `DEFAULT_PROMPT_VERSION = "section_v2"` and `prompts/section_v2.md`: as `section_v1`, with
  step 2 rewritten for the list: every distress exactly once with its `id`; what `degree`,
  `frames`, `count` and `reason` hold for each status (0, empty, 0, empty when they do not
  apply). `section_v1.md` stays and still renders.

### 2. `condition/rater.py`

- `row_from_result` passes the parsed answer through `answer_from_wire` before
  `section_rating`. A refusal there is a failed row, `invalid_answer`, with the raw text and the
  cost. The row's `answer` is the stage 5 answer.
- `schema_sha256(method) -> str`: SHA-256 of the schema as compact JSON with sorted keys.
- `check_schema(out_dir, method, model, run_id, cap_usd=None, execute=False, client=None) -> dict`
  with `run_id`, `model`, `schema_sha256`, `executed`, `ok`, `error`, `cost_usd`.
  - Without `execute`: nothing is sent, nothing is written, `ok` is `None`.
  - With it: a cap is required (`RaterError` saying `cap`). A small ceiling (under $0.10) is
    reserved in the ledger under `run_id`. One request goes through `client.messages.create`:
    the model, `max_tokens = RATING_SCHEMA_CHECK_MAX_TOKENS`, one short text message, no image,
    and `output_config = {"format": {"type": "json_schema", "schema": answer_schema(method)}}`.
  - Any answer means the schema compiled: `ok` true, cost from the reported tokens at full
    price (this request is not a batch).
  - An exception whose `status_code` is 400 means refused: `ok` false, `error` its text, cost 0.
  - Any other exception is `RaterError` with its text: the check was not made. Nothing is
    recorded and the reservation stays.
  - A check that was made is settled in the ledger and appended to
    `ratings/schema_checks.jsonl`.
- `schema_checked(out_dir, method, model) -> bool`: true when the latest recorded check for that
  model is `ok` and was made on the present schema's hash.
- `main`: `--check-schema` (with `--model`, `--run-id`, and `--cap-usd`, `--execute` as for a
  run). A dry run prints `DRY RUN`. An accepted schema prints a line with `accepted` and exits
  0; a refused one prints the API's message to standard error and exits 1. `--execute` for a
  rating run exits 1, before any client call or ledger entry, unless `schema_checked` is true,
  and the message names `--check-schema`. The cap is still demanded first.

### 3. `config/parameters.py`

`RATING_SCHEMA_CHECK_MAX_TOKENS = 16`, with a comment.

### 4. `condition/README.md` and `CLAUDE.md`

The answer is a list turned into the stage 5 answer; a paid run needs a passed schema check.

## Two stage 5 tests changed by this spec

`acceptance/stage05/test_rating.py`: the test that read the distress ids from the schema's
object now reads them from either form, and the prompt test expects the default version instead
of naming `section_v1`. Both hold before and after this build. Nothing else in stages 5, 6 or 14
changes, and all of it must still pass.

## The pilot, restated

Before the first run of each model: `rate survey.yaml --model M --run-id check-M --check-schema
--cap-usd 30 --execute`. A refusal stops the pilot for that model; report the message. The run
id `fable-a` is used up by the failed run (reserved $9.67, cost $0.00); name the runs anew.
Everything else is as in stages 6 and 14.

## Constraints

- Work on branch `build/stage-16`, created from `main` after this spec is merged.
- No change under `acceptance/`, to `docs/build/stage-*.md` or to
  `condition/method/recap_flexible.yaml`.
- No test calls the API, and the build does not either: `--execute` is never used. No dependency
  is added or raised. No change to `video/`, `engine/` or `app.py`.
- A result that cannot be used is a failed row. No default rating, no repair of a broken answer.
- No key is written to a file. Nothing from a real survey is committed.

## Not in scope

- Any change to what is asked, the scales, the effort setting or the output allowance.
- Checking the schema inside `make verify`: it would need a key and a paid call in every build.
- Retrying a refused schema with a smaller one automatically.

## Done when

`make verify STAGE=16` prints `STAGE 16 PASS` on the TARA environment. Add `16` to
`docs/build/built.txt` as the last step.

## Goal command

```text
/goal Implement stage 16 as specified in docs/build/stage-16-answer-format.md. Done when `make verify STAGE=16` exits 0 and its output in this conversation ends with "STAGE 16 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no dependency is added or raised; the API is never called and --execute is never used; nothing from a real survey is committed; work stays on branch build/stage-16. If a done-criterion cannot be met, write the reason to docs/build/stage-16-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 16: an answer format the API accepts".
