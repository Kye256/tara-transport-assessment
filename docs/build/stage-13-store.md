# Stage 13. Survey store in a Cloudflare R2 bucket

Built straight after stage 2 was attempted, out of numeric order. Decided on 10 Dec 2026.

## Objective

Hold one verified copy of each survey's clips and GPX files in a private bucket, so a cloud session
can run real-footage checks without the Mac. Every pull is checked against a manifest. Nothing that
`ingest.json` does not list is ever sent.

## Why

Stages 1 and 2 were built in a cloud session, but their real-footage checks had to be relayed to
the Mac because the clips exist only there. Stage 2 then failed on real footage after passing on
synthetic video, which showed that methods must be developed against the real clips. The 97 survey
clips measure 9.8 GB.

## Inputs

- Stage 1 merged (`python -m condition ingest`, `ingest.json`).
- `acceptance/stage13/`, which defines done, and `acceptance/conftest.py`. Read them first,
  including `helpers.py`: its stand-in bucket fixes which client calls may be used.
- Cloudflare R2 speaks the S3 interface. Client setup:
  https://developers.cloudflare.com/r2/examples/aws/boto3/ . Supported operations and headers:
  https://developers.cloudflare.com/r2/api/s3/api/ (it lists `Content-MD5` on PutObject).

## Settings

Read from the environment only, never from a file in the repository:

| Variable | Meaning |
|---|---|
| `TARA_STORE_ENDPOINT` | `https://<account id>.r2.cloudflarestorage.com` |
| `TARA_STORE_BUCKET` | bucket name |
| `TARA_STORE_ACCESS_KEY_ID` | access key id |
| `TARA_STORE_SECRET_ACCESS_KEY` | secret access key |
| `TARA_STORE_SURVEY_ID` | tests only: which survey the real-footage tests pull |
| `TARA_STORE_CACHE` | tests only, optional: where pulled surveys are kept |

The Mac uses a read and write key. Cloud sessions use a read-only key.

## What to build

### 1. `condition/store.py`

- `StoreError(RuntimeError)`.
- `client_from_env() -> tuple[client, str]`. A boto3 S3 client for the endpoint (region `auto`) and
  the bucket name. Raises `StoreError` naming the first variable that is unset.
- `push(client, bucket, ingest_path, clips_dir, survey_id, also=(), execute=False) -> dict`.
- `pull(client, bucket, survey_id, to, kinds=("clip", "extra", "gpx")) -> dict` (the manifest).
- The client is used only through `put_object`, `head_object` and `get_object`.

Layout in the bucket: `surveys/<survey_id>/clips/<name>`, `surveys/<survey_id>/gpx/<name>`,
`surveys/<survey_id>/store-manifest.json`.

Manifest: `{"survey_id", "created_utc", "files": [{"key", "kind", "name", "bytes", "sha256"}]}`
where `kind` is `clip` (in a pass), `gpx`, or `extra` (named with `--also`; stored under `clips/`).

**Push.** Sends the clips that `ingest.json` assigns to a pass and each pass's GPX file. A file
named with `--also` is added only if `ingest.json` lists it and it exists; otherwise the push is
refused before anything is sent. Each file goes in one request with `ContentMD5`, so the server
rejects a damaged upload, and with its SHA-256 as object metadata (`sha256`). After each upload the
object's size is read back and compared. The manifest is written last, so a bucket without a
manifest is an unfinished upload. A rerun skips objects already present with the same size and
SHA-256. If the survey id already has a manifest that lists different files, the push is refused:
a survey id is never overwritten. Without `--execute` the push is a dry run that lists each file
and the total size and sends nothing.

**Pull.** Reads the manifest, then downloads each wanted file to `<to>/clips/` or `<to>/gpx/`. A
file is written under a temporary name and moved into place only after its size and SHA-256 match
the manifest. A mismatch raises `StoreError` naming the file and leaves no copy of it. A file
already present and correct is not downloaded again. An unknown survey id raises `StoreError`
naming it. Files should be streamed to disk in pieces, not held whole in memory.

### 2. Commands

Reached through `condition.cli.main`:

```text
python -m condition store push <ingest.json> --clips-dir DIR --survey-id ID [--also NAME ...] [--execute]
python -m condition store pull <survey_id> --to DIR
```

Exit status 0 on success; non-zero with the reason on standard error otherwise.

### 3. Rule check for committed keys

`tools/rule_checks.py::check_no_secrets(root)`, added to `ALL_CHECKS`. It reports `path:line:` for
any text file (outside `.git` and virtual environments) where a name ending in `SECRET_ACCESS_KEY`
or `ACCESS_KEY_ID` is given a literal value of 16 or more key characters. The report does not
repeat the value. Empty values and placeholders such as `<your secret>` are not reported.

### 4. Harness: stages built out of order

`tools/verify.py::test_dirs(root, stage) -> list[str]`, used by `main`. With
`docs/build/built.txt` present, it returns the unit tests, then the acceptance folders of the
stages listed there plus the stage asked for, in numeric order. Without that file it behaves as
before (stage 0 up to the stage asked for). `built.txt` lists the stages whose build is merged,
one number a line; lines starting with `#` are comments. It is not a frozen file. This build
creates it with 0, 1 and 13. Each later build adds its own number as its last step.

This is needed because stage 2's acceptance tests are on `main` while its build is blocked.

### 5. Housekeeping

Add `boto3` (pinned) to `requirements.txt`. Set the stage in `.github/workflows/ci.yml` to 13.
Update `condition/README.md`, the `condition/` section of `CLAUDE.md`, and
`docs/build/README.md` (the built list). Add to `CLAUDE.md`'s standing rules: keys are never
committed, and the engineer's survey is never uploaded.

## Done when

`make verify STAGE=13` exits 0 and its last line is `STAGE 13 PASS`. That requires:

1. Every test in `acceptance/stage13/` passes (19 tests; the real-bucket test is skipped with a
   printed reason when the store variables are unset).
2. The acceptance tests of stages 0 and 1 and the unit tests pass.
3. The rule checks, including the new one, report nothing.

## After the build: first upload and the real check (a person and the Mac)

Not part of the goal. Keys are typed into a terminal or an environment's settings, never into a chat.

1. On the Mac, with the read and write key exported in the shell:
   `python -m condition ingest <clips> <gpx>... --utc-offset-hours 3 --out <dir>`, then
   `python -m condition store push <dir>/ingest.json --clips-dir <clips> --survey-id namungoona-kakiri-2026-12-10 --also 2026_12_10_160800_00.MP4`
   to see the dry run, then again with `--execute`. The truncated clip is included on purpose:
   stage 1's real-footage test expects to find it and set it aside.
2. In a cloud session whose environment holds the read-only key and
   `TARA_STORE_SURVEY_ID=namungoona-kakiri-2026-12-10`: `make verify STAGE=13`. The survey is pulled
   and verified first (9.8 GB, once per session), then the real-bucket test and stage 1's
   real-footage test run instead of being skipped. Both must pass.

If the upload is refused by R2 for a reason the stand-in bucket did not show (for example a
checksum header that boto3 adds by default), fix the client configuration in `client_from_env`,
record what was needed in `condition/README.md`, and do not weaken the checks.

## Constraints

- Work on branch `build/stage-13`, created from `main` after this spec is merged.
- No change under `acceptance/` or to `docs/build/stage-*.md`.
- No change to `video/`, `engine/` or `app.py`. No API call. `boto3` is the only new dependency.
- No network call in the tests that run without the store variables.
- `condition/store.py` does not read `TARA_SEALED_SURVEY` (rule 3 allows that in one file only). The
  engineer's survey stays out of the bucket because only files listed in `ingest.json` are sent.

## Not in scope

Google Drive, public links, deleting from the bucket, storing frames or model outputs, multipart
uploads (every clip is far below the single-request limit).

## Goal command

```text
/goal Implement stage 13 as specified in docs/build/stage-13-store.md. Done when `make verify STAGE=13` exits 0 and its output in this conversation ends with "STAGE 13 PASS". Constraints: nothing under acceptance/ or docs/build/stage-*.md is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no paid API call is made; no key or secret is written to any file; work stays on branch build/stage-13. If a done-criterion cannot be met, write the reason to docs/build/stage-13-BLOCKED.md and stop. Or stop after 40 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 13: survey store".
