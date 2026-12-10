# Stage 0. Build harness and rule checks

## Objective

Give every later stage one command that proves it is finished, and make the standing rules
checkable by script. This stage changes no pipeline behaviour.

## Inputs

- The repository at `main` after pull request 7 (`condition/` package, 10 unit tests).
- `acceptance/stage00/`, which defines done for this stage. Read it first.
- `docs/build/README.md`, which describes the process this harness serves.

## What to build

### 1. `tools/rule_checks.py`

A module (with `tools/__init__.py`) exposing three functions. Each takes the repository root and
returns a list of violations as strings of the form `path/from/root.py:LINE: message`, empty when
the rule holds. Paths use forward slashes. Parse Python with `ast`; do not use regular expressions
on source where `ast` can answer.

- `check_native_resolution(root: Path) -> list[str]`. In the files named by
  `RATING_IMAGE_MODULES = ("condition/views.py", "condition/frames.py")`, report every call whose
  function name is `resize`, `thumbnail` or `pyrDown` (as a bare name or an attribute, so
  `cv2.resize(...)` and `image.resize(...)` both count). Other modules are not scanned: contact
  sheets and motion measurement may shrink frames, rating images may not.
- `check_no_fallbacks(root: Path) -> list[str]`. In every `.py` file under `condition/`, excluding
  any `tests` folder, report every `except` handler that is bare or names `Exception` or
  `BaseException` (alone or inside a tuple) and whose body contains no `raise`. A handler for a
  specific exception type is allowed. Code outside `condition/` is not scanned.
- `check_sealed_path(root: Path) -> list[str]`. With `SEALED_TOKEN = "TARA_SEALED_SURVEY"`, report
  every line containing the token in any `.py` file under the root, except in
  `condition/validation/sealed.py`. Skip folders named `venv`, `.venv`, `.git`, `tools`,
  `acceptance`, `tests`, `__pycache__` and `node_modules`.

### 2. `tools/verify.py`

Run as `python tools/verify.py --stage N` from the repository root. It must also be importable as
`tools.verify` and expose:

- `frozen_check_applies(branch: str) -> bool`. True when the branch name starts with `build/`.
- `frozen_violations(root: Path, base: str) -> list[str]`. Sorted paths, relative to the root, of
  frozen files that differ between the git ref `base` and the working tree. Changed, deleted,
  committed and untracked files all count. Frozen files are everything under `acceptance/`, and
  `docs/build/stage-*.md` except names ending in `-BLOCKED.md`.

Behaviour of the command, in this order:

1. If `acceptance/stageNN/` does not exist, print an error naming `stageNN` and exit 2. Never
   print `PASS` in this case.
2. Find the branch from the environment variable `GITHUB_HEAD_REF` if set, otherwise from git. If
   the frozen check applies, compare against the ref in `VERIFY_BASE` (default `origin/main`) and
   record each violation. Otherwise print a line containing `Frozen check skipped`.
3. Run the three rule checks on the repository and record each violation.
4. Run `python -m pytest` with the running interpreter, with `--import-mode=importlib`, over
   `condition/tests` and every existing `acceptance/stage00` to `acceptance/stageNN`. Later
   stages' folders are not run.
5. Print each recorded problem on its own line, with the file it concerns.
6. Print `STAGE N PASS` and exit 0 if there were no problems; otherwise print `STAGE N FAIL` and
   exit 1. This is the last line of standard output in both cases.

The command locates the repository root from its own file path, not from the current directory.

### 3. `Makefile`

A `verify` target that runs `$(PY) tools/verify.py --stage $(STAGE)`, with `PY ?= venv/bin/python`.
`make verify` without `STAGE` stops with an error.

### 4. `.github/workflows/ci.yml`

On every pull request: check out with `fetch-depth: 0`, set up Python 3.11, install
`requirements.txt` and `pytest`, and run `python tools/verify.py --stage 0`. No secrets and no API
key. Later stages raise the stage number in this file as part of their own work.

### 5. `CLAUDE.md`

Add a section headed `## Standing rules`, placed before `## Conventions`, stating these rules in
plain sentences:

1. Road condition is never assessed from a resized image; rating images are at native resolution.
2. No silent fallbacks: a missing input or failed call raises or is reported as missing.
3. The engineer's survey is sealed. Its location is read from `TARA_SEALED_SURVEY`, only by
   `condition/validation/sealed.py`, and only for the one-time scoring run.
4. Prompts, thresholds and formulas are tuned on calibration data only.
5. Every command that can call a paid API takes a US dollar cap and defaults to a dry run.
6. Every output row records model, prompt version, method version and image hashes.
7. A stage is done when `make verify STAGE=N` passes. Files under `acceptance/` and the briefs in
   `docs/build/` are not changed on a build branch.
8. Surface type and other inventory facts come from the survey manifest, not from a model.

Also add `pytest` to a new `requirements-dev.txt` and mention it in the venv instructions.

## Done when

`make verify STAGE=0` exits 0 and its last line is `STAGE 0 PASS`. That requires all of:

1. Every test in `acceptance/stage00/` passes (18 tests).
2. The 10 existing tests in `condition/tests` pass.
3. The three rule checks report nothing on the repository as it stands.
4. On branch `build/stage-00`, nothing under `acceptance/` or `docs/build/stage-*.md` differs from
   `origin/main`.

## Constraints

- Work on branch `build/stage-00`, created from current `main`.
- No change to any file under `condition/`, `video/`, `engine/` or `app.py`.
- No new runtime dependency. The tools use the standard library only.
- No API call of any kind.
- Public functions carry type hints and docstrings, as the repository requires.

## Not in scope

Any pipeline behaviour, any later stage's checks, and any change to the acceptance tests. If a
test looks wrong, write why in `docs/build/stage-00-BLOCKED.md` and stop.

## Goal command

Run in Claude Code, in auto mode, from the repository root on branch `build/stage-00`:

```text
/goal Implement stage 0 as specified in docs/build/stage-00-harness.md. Done when `make verify STAGE=0` exits 0 and its output in this conversation ends with "STAGE 0 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened; no file under condition/, video/, engine/ or app.py is changed; no API call is made; work stays on branch build/stage-00. If a done-criterion cannot be met, write the reason to docs/build/stage-00-BLOCKED.md and stop. Or stop after 30 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 0: build harness and rule checks".
