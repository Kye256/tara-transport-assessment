# Stage 15. Prepared outputs kept in the store

Built out of numeric order, straight after stage 14. Asked for on 12 Dec 2026.

## Objective

Keep a verified copy of a survey's prepared outputs (clock check, reference line, frame tables and
the native frames) in a private bucket, so a fresh cloud machine pulls them in minutes instead of
preparing them again.

## Why

- **The work is lost when a machine is recycled.** Preparing the Namungoona to Kakiri survey
  (pull 9.7 GB, check the clock, build the line, extract about 6,500 native frames) takes about
  1.5 hours. Cloud machines are reclaimed when a session goes idle, and that has already cost
  the pilot one preparation.
- **A separate bucket with its own key.** Cloud sessions were meant to hold a read-only key for
  the footage bucket, and that should stay so: a session that can write outputs should not be
  able to damage the only verified copy of the footage. R2 tokens can be limited to named buckets
  but not to a folder inside one
  ([R2 API tokens](https://developers.cloudflare.com/r2/api/tokens/)), so outputs go to their own
  bucket with a read and write token limited to it. The code only reads the settings; a person
  who prefers one bucket can point both at it.
- **Only what the engine wrote.** Rule 10 keeps the engineer's survey out of the store. The
  footage push enforces it by sending only what `ingest.json` lists. The outputs push enforces it
  the same way: a fixed list of file names plus the frame files that `frames.csv` lists, and
  nothing else in the folder, whatever is lying there.
- **Outputs are only as good as the settings they were made with.** A frame table made with a
  different road start, spacing or camera setting would rate the wrong road without any error.
  The stored manifest records the settings, and a pull is refused when they differ from the
  manifest in hand. Paths on the machine are left out of the comparison, because they differ
  between machines and do not change the outputs.
- **Named, and never overwritten.** As with survey ids: a name holds one set of outputs for
  good. Changed outputs go up under a new name. That keeps every rating traceable to the frames
  it was made from.
- **Code version is recorded, not enforced.** Outputs depend on the code that made them, but
  refusing a pull after any commit would make the store useless. The commit is stored and
  printed on pull. This is a judgement; a stricter rule can come with the hardening pass.

## Inputs

- Stages 13, 4, 6 and 14 merged.
- `acceptance/stage15/`, which defines done. It reuses the stand-in bucket of
  `acceptance/stage13/helpers.py`, so the client is still used only through `put_object`,
  `head_object` and `get_object`.

## Settings

Read from the environment only:

| Variable | Meaning |
|---|---|
| `TARA_STORE_ENDPOINT` | as in stage 13; the same account |
| `TARA_OUTPUTS_BUCKET` | the outputs bucket's name |
| `TARA_OUTPUTS_ACCESS_KEY_ID` | key id of a read and write token limited to that bucket |
| `TARA_OUTPUTS_SECRET_ACCESS_KEY` | its secret |

The outputs commands never use the footage bucket's key, and the footage commands never use
this one.

## What to build

### 1. `condition/store.py`

- `outputs_client_from_env() -> tuple[client, str]`: a client for the endpoint with the outputs
  key, and the outputs bucket's name. `StoreError` naming the first variable that is unset.
- `settings_of(manifest) -> dict`, plain JSON values:
  `survey_id`, `chainage_origin {lat, lon}`, `road_end {lat, lon}` or `None`,
  `camera {utc_offset_hours, clock_correction_s, view_ahead_m, crop}`,
  `passes [{id, primary, gpx}]` with `gpx` the file's name only, `section_length_m`,
  `frame_spacing_m`, `image_format`. No path on the machine appears in it.
- `push_outputs(client, bucket, manifest, survey_id, name, execute=False) -> dict`.
- `pull_outputs(client, bucket, manifest, survey_id, name) -> dict`.

Layout: `surveys/<survey_id>/outputs/<name>/files/<path under the output folder>` and
`surveys/<survey_id>/outputs/<name>/outputs-manifest.json`.

Manifest: `{"survey_id", "name", "created_utc", "code_commit", "settings",
"files": [{"key", "path", "bytes", "sha256"}]}`. `code_commit` is the repository's commit when
it can be read, otherwise `null`.

A name is 1 to 64 letters, digits, `-` and `_`. Anything else is refused before the bucket is
touched, with a message that says `name`.

**What is sent.** From the manifest's output folder: `sync.json`, `centreline.json`,
`sections.geojson`, `reference.json`, `pass_agreement.csv`, `frames.csv`, `section_frames.csv`,
`coverage.json`, and every `frame_path` and `view_path` of the `frames.csv` rows whose status is
`ok`. Nothing else: not `ratings/`, not `sheets/` (rebuilt with `python -m condition sheets`),
not any other file.

**Checked before anything is sent**, each a `StoreError` naming the file:

- one of the eight files is missing (the outputs are not finished);
- a listed frame file is missing, or a view's SHA-256 differs from the one in `frames.csv`;
- a file under `frames/` or `views/` that `frames.csv` does not list (left over from an earlier
  run: the folder is not one set of outputs);
- a path in `frames.csv` that is absolute, holds `..`, or is not under `frames/` or `views/`.

**Push.** As stage 13: one request per file with `ContentMD5` and the SHA-256 as metadata, size
read back, manifest written last, a rerun skips objects already there with the same size and
SHA-256. A name that already has a manifest with the same files and settings is left alone and
the push succeeds; with different ones the push is refused with a message that says
`never overwritten`. Without `--execute` it is a dry run that lists the eight files, the number
of frame files and the total size, and sends nothing. If the bucket refuses a write as access
denied, the error says the key cannot write and names `TARA_OUTPUTS_ACCESS_KEY_ID`.

**Pull.** Reads the manifest; an unknown name is a `StoreError` naming it. The stored settings
are compared with `settings_of` the manifest in hand; if they differ, the error names the
settings that differ and nothing is written, not even the output folder. Then every file already
in the output folder is checked: one that differs from the stored copy stops the pull before
anything is downloaded, and it is not written over. Missing files are downloaded as in stage 13
(temporary name, moved into place only when size and SHA-256 match, no copy kept on a mismatch).
The pull prints the commit the outputs were made at.

### 2. Commands

```text
python -m condition store push-outputs <survey.yaml> --survey-id ID --name NAME [--execute]
python -m condition store pull-outputs <survey.yaml> --survey-id ID --name NAME
```

Exit status 0 on success; non-zero with the reason on standard error otherwise.

### 3. `tools/tracked_files.py`

`outputs-manifest.json` joins the names that may not be committed.

### 4. Housekeeping

`condition/README.md` and the `condition/` section of `CLAUDE.md`: the two commands, the
settings, what is sent. Add `15` to `docs/build/built.txt` as the last step.

## Done when

`make verify STAGE=15` prints `STAGE 15 PASS` on the TARA environment. The real-bucket test
sends two made-up frames under survey id `selftest` and pulls them back; it is skipped with a
printed reason until the `TARA_OUTPUTS_*` settings exist. Say in the pull request whether it ran.

## After the build: setting up and the first real use (a person, then the pilot thread)

Not part of the goal. Keys are typed into Cloudflare and the environment's settings, never into
a chat.

1. In Cloudflare R2: create a private bucket for outputs, and an API token with Object Read and
   Write limited to that bucket only.
2. In the TARA cloud environment: add `TARA_OUTPUTS_BUCKET`, `TARA_OUTPUTS_ACCESS_KEY_ID` and
   `TARA_OUTPUTS_SECRET_ACCESS_KEY`. Sessions started afterwards see them.
3. In a session that has prepared outputs: `store push-outputs survey.yaml --survey-id
   namungoona-kakiri-2026-12-10 --name prep-1` to see the dry run, then with `--execute`.
4. In any later session: write the same `survey.yaml`, then `store pull-outputs` with the same
   id and name, then `python -m condition rate ...` as before.

Ratings are not stored by this stage. A run's `run.json` and `ledger.jsonl` are small, and its
results stay with the API for 29 days
([batch guide](https://platform.claude.com/docs/en/build-with-claude/batch-processing)), but a
machine recycled between sending and collecting would lose the batch ids. Until that has its own
stage, copy `ratings/` to `/mnt/project-files/` after each `--execute`.

## Constraints

- Work on branch `build/stage-15`, created from `main` after this spec is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. No dependency is added or raised.
- No network call in the tests that run without the outputs settings.
- No key is written to a file. Nothing from a real survey is committed.
- `condition/store.py` does not read `TARA_SEALED_SURVEY`.
- The running pilot is not disturbed: do not write into another thread's output folder.

## Not in scope

Deleting from the bucket, listing what a bucket holds, storing ratings or contact sheets,
uploading in parallel (about 6,500 small files one at a time is expected to take some tens of
minutes; measure it on the first real push before optimising), sharing outputs between survey
ids.

## Goal command

```text
/goal Implement stage 15 as specified in docs/build/stage-15-outputs-store.md. Done when `make verify STAGE=15` exits 0 and its output in this conversation ends with "STAGE 15 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no dependency is added or raised; no paid API call is made; no key or secret is written to any file; nothing from a real survey is committed; work stays on branch build/stage-15. If a done-criterion cannot be met, write the reason to docs/build/stage-15-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 15: prepared outputs in the store".
