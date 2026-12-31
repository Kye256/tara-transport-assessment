# condition: section-based condition engine (v2)

Phases 0 and 1, the rating method (stage 5), the rater (stage 6), the consensus of its runs (stage 9) and the exports (stage 10). The rater is the only part that can call the API, and only with `--execute` and a US dollar cap.

## Start with ingest

```
venv/bin/python -m condition ingest <clips_dir> <gpx> [<gpx> ...] --utc-offset-hours 3 --out <dir>
```

Give it the clips folder and one GPX file per pass. `--utc-offset-hours` is the zone of the time in
the clip filenames (3 for East Africa Time); it is required and never guessed. It writes:

- `ingest.json`: each pass (time range, length, its clips, any gaps between clips) and every video
  file in the folder with the pass it belongs to or the reason it belongs to none (`unreadable`,
  `outside every pass`, `no time in filename`).
- `survey.draft.yaml`: a manifest with the passes filled in. Fill in `survey_id`, `road_name`,
  `surface_type` and `chainage_origin` yourself, then save it as `survey.yaml`. The longest pass is
  marked primary. If the track runs on past the end of the road, also add `road_end` (lat and lon).

Passes can share one clips folder, and unrelated or damaged clips can stay in it. The run stops only
when an unreadable clip lies inside a pass, or when no clip overlaps any GPX file (usually a wrong
clock offset).

## Keep a verified copy in the store

A survey's clips and GPX files can be kept in a private Cloudflare R2 bucket, so a cloud session can
work on real footage without the machine the clips came from.

```
venv/bin/python -m condition store push <dir>/ingest.json --clips-dir <clips_dir> --survey-id <id>            # dry run
venv/bin/python -m condition store push <dir>/ingest.json --clips-dir <clips_dir> --survey-id <id> --execute  # send
venv/bin/python -m condition store pull <id> --to <folder>
```

- Settings come from four environment variables and nowhere else: `TARA_STORE_ENDPOINT`
  (`https://<account id>.r2.cloudflarestorage.com`), `TARA_STORE_BUCKET`, `TARA_STORE_ACCESS_KEY_ID`,
  `TARA_STORE_SECRET_ACCESS_KEY`. Use a read and write key to push and a read-only key to pull. Keys
  are never written to a file in this repository; `tools/rule_checks.py` fails the build if one is.
- `push` sends only the clips that `ingest.json` assigns to a pass, and the GPX files. `--also NAME`
  adds one more file that `ingest.json` lists. Nothing else in the folder can be sent.
- Each upload carries a checksum the server verifies. The manifest (`store-manifest.json`: name,
  size and SHA-256 of every file) is written last, so an interrupted push leaves no manifest and a
  rerun sends only what is missing. A survey id is never overwritten with different files.
- `pull` checks every file's size and SHA-256 against the manifest before putting it in place, skips
  files already present and correct, and fails naming the file on any mismatch.
- With the four variables and `TARA_STORE_SURVEY_ID` set, and `TARA_SURVEY_DIR` unset, the
  real-footage tests pull the survey themselves into `TARA_STORE_CACHE` (default
  `~/.cache/tara-surveys`).
- Not yet confirmed against a real bucket: this was built and tested against a stand-in. If R2
  refuses an upload, the fix belongs in `client_from_env` and is recorded here.

### Keep prepared outputs in the store

Preparing a whole survey (clock check, reference line, about 6,500 native frames) takes about 1.5
hours. A verified copy of the prepared outputs can be kept in a separate private bucket, so a fresh
cloud machine pulls them in minutes instead.

```
venv/bin/python -m condition store push-outputs survey.yaml --survey-id <id> --name <name>            # dry run
venv/bin/python -m condition store push-outputs survey.yaml --survey-id <id> --name <name> --execute  # send
venv/bin/python -m condition store pull-outputs survey.yaml --survey-id <id> --name <name>
```

- Settings: `TARA_STORE_ENDPOINT` (the same account), `TARA_OUTPUTS_BUCKET`,
  `TARA_OUTPUTS_ACCESS_KEY_ID`, `TARA_OUTPUTS_SECRET_ACCESS_KEY`: a read and write token limited to
  the outputs bucket. R2 tokens can be limited to buckets but not to folders, so the footage key
  stays read-only. The outputs commands never use the footage key, and the footage commands never
  use this one. The dry run needs no settings.
- What is sent, from the manifest's output folder: `sync.json`, `centreline.json`,
  `sections.geojson`, `reference.json`, `pass_agreement.csv`, `frames.csv`, `section_frames.csv`,
  `coverage.json`, and every `frame_path` and `view_path` of the `frames.csv` rows with status `ok`.
  Nothing else: not `ratings/`, not `sheets/` (rebuild them with `python -m condition sheets`).
- Checked before anything is sent: all eight files present, every listed frame present, every
  view's SHA-256 as `frames.csv` records it, no unlisted file under `frames/` or `views/`, and no
  frame path outside those folders.
- Layout: `surveys/<id>/outputs/<name>/files/...` and `.../outputs-manifest.json` (survey id, name,
  time, commit, survey settings, size and SHA-256 of every file), written last. A name is never
  overwritten: a push of the same outputs does nothing, a push of different ones is refused.
- `pull-outputs` is refused, with nothing written, when the stored settings (`store.settings_of`:
  chainage origin, road end, camera, passes, section length, frame spacing, image format; no paths)
  differ from this `survey.yaml`, or when a file already in the output folder differs from the
  stored copy. It prints the commit the outputs were made at; the commit is recorded, not enforced.
- Ratings are not stored. Copy `ratings/` somewhere safe after each `rate --execute`.

### Copy a survey from Google Drive into the store

When the clips are already in a Google Drive folder, a cloud session can copy them to the store so
they are not uploaded from the original machine a second time.

```
venv/bin/python -m condition.drive_copy <drive folder id> --survey-id <id>            # dry run
venv/bin/python -m condition.drive_copy <drive folder id> --survey-id <id> --execute  # copy
```

- The Drive folder must also hold `ingest.json` and `checksums.sha256`, both made on the machine
  the clips came from (`shasum -a 256 *.MP4 *.gpx > checksums.sha256`). Without the checksum list
  nothing is copied: it is the only proof that a file reached Drive unchanged.
- Only files that `ingest.json` lists are read. Each download is checked against the checksum list
  before it is accepted, and the verified copies go through the same `store push` as any other.
- The dry run downloads only the two small text files, compares Drive's own checksums with the
  list, and prints what would be copied.
- Drive access comes from the environment: `TARA_DRIVE_SERVICE_ACCOUNT_JSON` (the JSON key, or base64 of it, of a service account
  the folder is shared with as Viewer, which can read that folder only) or
  `TARA_DRIVE_ACCESS_TOKEN` (a short-lived token with the `drive.readonly` scope). The store
  variables must hold a key that can write.
- Not yet confirmed against real Drive or a real bucket: built and tested against stand-ins.

## Then run the stages

```
venv/bin/python -m condition all survey.yaml      # or: sync | reference | frames | sheets
```

| Stage | What it does | Output in `out_dir` |
|---|---|---|
| `sync` | Places each clip in time from its filename (`camera.utc_offset_hours`, plus `camera.clock_correction_s` if a person set one), then checks each pass's camera clock against GPS by matching the picture's sideways slide to the GPS heading rate at bends (`condition/clock.py`). Result per pass: `confirmed`, `disagrees` or `unconfirmed`. | `sync.json` |
| `reference` | Cuts the road out of the primary pass's track between `chainage_origin` and `road_end` and divides it into fixed sections, then checks every pass against that line. GPS only: it runs without clips. | `centreline.json`, `sections.geojson`, `reference.json`, `pass_agreement.csv` |
| `frames` | For every 10 m of road and every pass, takes the frame at the moment the camera shows that place (the vehicle `camera.view_ahead_m` short of it), keeps the sharpest of three frames 0.1 s apart at native resolution plus the crop that will be rated, measures it and flags extremes. Road with no GPS or no video is listed, not filled in. | `frames/`, `views/`, `frames.csv`, `section_frames.csv`, `coverage.json` |
| `sheets` | One page per section with the passes side by side, one row per 10 m target, and a front page listing thin sections. Pictures are reduced copies for people; each links to the native file used for rating. | `sheets/index.html`, `sheets/sections/`, `sheets/thumbs/` |

Rules the code enforces:

- The road's limits are facts a person gives, never read from the shape of the track. Chainage 0+000 is the place on the primary track nearest `chainage_origin`; the road ends at the place nearest `road_end`, or, without it, at the far end of the track (and `reference.json` says `"end": "end of track"`). Chainage rises from start to end whichever way the primary pass was driven. A limit more than 50 m from the track stops the run before anything is written. Track outside the limits is left out, and `reference.json` records how much (`trimmed_before_start_m`, `trimmed_after_end_m`).
- `pass_agreement.csv` has one row per pass and section: `coverage` (share of the section spanned by consecutive trackpoints at most 3 s apart; a dropout is not bridged), `points`, `direction` (`increasing` or `decreasing`), `lateral_m` (median distance from the line, positive to the right facing increasing chainage) and `status`: `not_covered` under 0.5 coverage, else `ok` within 15 m of the line and `off_line` beyond it. A section a pass did not cover has empty cells, never zero. `off_line` and `not_covered` are reported; they do not stop the run. GPS cannot show disagreement along the road between passes, so none is reported.
- Frames are cut only for targets on the cut line. Track beyond an end of the road has chainage below 0 or above the road's length, so it never gives a passing time to a target inside it.

- Look-ahead: a forward camera shows road ahead of the vehicle, so a frame for chainage X is taken when the vehicle is at X - `view_ahead_m` driving up-chainage and at X + `view_ahead_m` driving down. A person measures `camera.view_ahead_m` (metres to the middle of the road in the rating view) for the camera mounting. Without it, nothing is assumed: frames are placed where the vehicle was, the `frames` stage says so, and `coverage.json` records `view_ahead_m: null`. `frames.csv` records `vehicle_chainage_m` for every frame.
- Measurements: `sharpness` (variance of the Laplacian), `brightness` (mean grey, 0 to 255) and `bright_share` (share of pixels at 240 or above), all on the rating view at native resolution, because the bright pixels of a whole frame are mostly sky. `flags` is `blurred` (sharpness under 0.2 of the pass's median), `dark` (brightness under 30) or `washed_out` (bright_share over 0.5), joined by `;`. The limits are in `config/parameters.py`; they catch extremes only and were not tuned to separate good frames from bad.
- `section_frames.csv` has one row per pass and section: `targets`, `ok` (frames cut), `flagged`, `usable` (frames with no flag), `thin` (usable under 0.6 of targets) and `causes` (what was lost, such as `no_video:3;dark:2`). `coverage.json` adds `flagged`, `thin_sections` and `view_ahead_m` per pass.
- A section is never called thin because vehicles hid the road. This stage cannot measure that. The rater reports how much road each frame hides (stage 6); until then a person sees it on the sheets.
- A rating view is a pixel slice of the original frame. It is never resized. A view over 2576 px on the long edge or 4784 visual tokens raises an error, because the API would downscale it.
- The camera clock is used as it is. The clock check only confirms it; nothing it measures is applied. `measured_offset_s` in `sync.json` is the seconds that would have to be added to filename time to get GPS time (a clock 7 s fast gives -7).
- `confirmed`: the bends match clearly (correlation at least 0.3, standing at least 0.15 above any offset more than 5 s away, at least 60 s of overlap) within 1.5 s of zero. The run goes on.
- `disagrees`: a clear match further from zero. The run stops and no switch overrides it. Find out why; if the camera clock really was wrong, set `camera.clock_correction_s` in the manifest to the measured value and run again. The software never writes it.
- `unconfirmed`: no clear match (a straight road, too little video, a clock that jumped, clips that do not belong to the GPX). No number is given. The run stops unless `--accept-unconfirmed-clock` is passed, for a person who checked the clock another way (for example by filming the phone clock at the start of the drive). That is recorded as `accepted_unconfirmed` in `sync.json`.
- `frames` will not run unless `sync.json` holds a confirmed or accepted result for every pass, written with the same `clock_correction_s`.
- Shrunk grey frames are used only to measure motion for the clock check (`condition/clock.py`), never for rating.
- Passes may share one clips folder. Each pass uses only the clips that overlap its GPX in time, so unrelated footage in the folder is ignored.
- Clip names must contain the start time as `YYYYMMDD_HHMMSS` (underscores optional).

## The rating method (stage 5)

What a rating is, as data. No model is called here.

- `condition/method/recap_flexible.yaml`: the distresses, scales, weights and index tables, each with its manual table and page (TMH9 Part A, ReCAP Raters Guideline Part B, MoWT 2004 Pavement Rehabilitation Manual). Choices that are this project's own are marked `tara:`. A person with pavement knowledge checks it at Gate B (`docs/build/gate-B.md`); changes go through a `spec/` pull request.
- `condition.method`: `load_method()` loads and checks the file (`MethodError` names the fault) and gives its SHA-256. `answer_schema()` is the JSON schema of one section answer as the model writes it, the same for every request: `distresses` is a list of one small item shape (`id`, `status`, `degree` 0 to 5, `frames`, `count`, `reason`, all required, no unions), because the API refused the stage 5 form (one object per distress, each a choice of three shapes) as "compiled grammar is too large" (stage 16). `answer_from_wire()` turns that list into the stage 5 answer, keyed by distress id; a missing, repeated or unasked distress, or an entry that contradicts itself (a degree, frame or count on an absent or not assessable distress), is an `AnswerError`, never repaired. An answer already keyed by id is returned unchanged. `validate_answer()` checks what the schema cannot (`AnswerError`). `render_prompt()` fills `prompts/<version>.md`; distresses marked `dashcam: "no"` are never mentioned.
- An answer gives, per frame, how much road it shows (`clear`, `partly_hidden`, `mostly_hidden`, `not_visible`, with `hidden_by`), and per distress asked `present` (degree 1 to 5, the frames it is seen in, a count where asked), `absent`, or `not_assessable` with a reason. Not being able to tell is not absence.
- `condition.rating`: `section_rating()` turns one answer into quantities for a 100 m section. Each frame stands for `spacing_m` of road; assessed length is the frames that show the road times the spacing; affected length is the frames a distress is seen in times the spacing; extent (TMH9 Table A.2) is a share of the assessed length. `merge_sections()` adds lengths and counts over the sections of one pass, model, prompt and method and works out extent again from the sums, so an isolated severe defect is not averaged away. `vci()` is the ReCAP Visual Condition Index; from a dashcam it is partial (rated items only), labelled so and given no category. `is_index()` follows MoWT 2004 Figure 3.1, but `is_from_segment()` reports `not_derived` with the method file's reason (deformation and rutting are graded by depth, which stills cannot measure). `iri_band()` is `unavailable` until a formula is fitted on calibration data, and is only ever a labelled visual estimate. `export_rows()` gives one row per distress of the method; those a dashcam cannot show are `not_surveyed`, never sound.
- Every row carries the model, prompt version, method id, version and hash, section ids and image hashes.

## The rater (stage 6)

```
venv/bin/python -m condition rate survey.yaml --model claude-opus-5-5 --run-id opus-a --pilot 20                 # dry run
venv/bin/python -m condition rate survey.yaml --model claude-opus-5-5 --run-id opus-a --pilot 20 --cap-usd 30 --execute
venv/bin/python -m condition rate survey.yaml --model claude-opus-5-5 --run-id opus-a --collect                  # until it ends
```

- One request per pass and section, holding that section's usable frames (status `ok`, no flag) in chainage order, each as a `Frame n` label and the file's own bytes. Each image block carries `"transformations": {"oversized_image": "error"}`, so the API refuses rather than resizes; a frame the model would resize, a file whose hash differs from `frames.csv`, or a model outside `RATING_MODELS` stops the run before anything is sent. Sections with no usable frame are counted and listed in the printed line, not dropped silently.
- The answer is held to the list schema by the API (`output_config.format`), turned into the stage 5 answer by `answer_from_wire` and checked again by `validate_answer`; a row's `answer` is the stage 5 answer. The prompt is `section_v2`. Effort and output allowance are `RATING_EFFORT` and `RATING_MAX_TOKENS`; no `thinking` or sampling parameter is sent.
- `--sections a,b` rates those section ids; `--pilot N` takes N sections spread evenly along the road from those every pass covers and none has thin (`condition.pilot.pick_sections`).
- Without `--execute` it is a dry run: it builds every request (so a bad frame shows up), writes `ratings/<run id>/run.json` with the jobs and the cost ceiling, sends nothing and does not touch the ledger. A run larger than one batch takes is split in job order into several batches under `RATING_BATCH_BUDGET_BYTES` (200 MB, below the API's 256 MB): still one run, one reservation, one `ratings.jsonl`, one settlement (stage 14). A batch that cannot be sent leaves the run `incomplete`; its requests come out as `not_sent` rows and the run is never sent again. Only a single request over the budget is refused. The ceiling counts every image token, text high, and every output token used, at the batch price.
- A paid run needs a passed schema check first (stage 16). `rate survey.yaml --model M --run-id check-M --check-schema --cap-usd X --execute` sends one text-only request (`RATING_SCHEMA_CHECK_MAX_TOKENS` of output, under one cent, full price) with the answer schema; without `--execute` it is a dry run. Accepted or refused (HTTP 400 with a message about the schema, shown on standard error, exit 1), the check is settled in the ledger and recorded in `ratings/schema_checks.jsonl` with the schema's SHA-256 (`rater.schema_sha256`). `rate --execute` exits 1 before any client call or ledger entry unless the latest check for that model passed on the present schema (`rater.schema_checked`). Any other error, such as the 400 the API gives at a spend limit, means the check was not made: nothing is recorded, and a new run id is needed. No test can show schema acceptance: only the real API compiles the grammar.
- `--execute` needs `--cap-usd`, the most all runs in this survey's `ratings/ledger.jsonl` may cost together. The ceiling is reserved there first; a run that would pass the cap is not sent (`CapExceeded`). One batch is created (Message Batches API, half price). A run id that already has a batch is never sent again. The API key comes from `ANTHROPIC_API_KEY` in the environment, never a file.
- `--collect` returns while the batch runs, then writes `ratings/<run id>/ratings.jsonl`, one row per request in job order, and replaces the reservation in the ledger with the cost of the tokens used. A rated row is the stage 5 section rating plus `status: "rated"`, the answer as given, token usage and cost. Anything else is `status: "failed"` with `failure` (`errored`, `expired`, `canceled`, `no_result`, `refusal`, `max_tokens`, `invalid_json`, `invalid_answer`), a `detail` and the raw text where there is one; it carries no distresses. Nothing is retried on its own and nothing is filled in. A collect that is stopped part way can be run again. The last section ends where the road ends (`centreline.json`), not a whole section length on.
- `condition.pilot.report(out_dir, run_ids)` writes `ratings/pilot_report.json`: per run the cost, failures by kind and the share of frames reported not visible; per pair of runs how often distress statuses and degrees agree. Agreement says whether ratings repeat, not whether they are right. Gate C (`docs/build/gate-C.md`) is answered from it.

## Consensus and review (stage 9)

```
venv/bin/python -m condition consensus survey.yaml --runs fable-a,opus-a --name c1       # combine collected runs
venv/bin/python -m condition review survey.yaml --name c1 --by "Your Name"               # decide what waits
```

- `consensus` combines two or more collected runs per section, pass and distress, by the rules in `condition/consensus_rules.yaml` (this project's own; changed only through a `spec/` pull request). No step apart is `high` confidence; one step of degree or extent is `medium` and takes the more severe rating, whole (`taken_from`); more waits for a person. `absent` counts as degree 0. Ratings are compared within one pass (stage 17): two drives in opposite directions see opposite lanes, so a difference between them is recorded (`passes_differ`), not queued. The section takes its worse pass, whole; a fault in one pass does not empty the other. `differs_by` says whether ratings differ between runs of a model, between models or between passes (which see opposite lanes).
- A failed or missing rating, a thin section or a pass off the reference line withholds the whole section; a disagreement withholds that distress, and so does a finding that too few others could judge. What is withheld has status `queued` and no value. A pass with no usable frame in a section is only noted.
- What the pictures do not show is a gap (stage 18). Where too few ratings of a pass could judge a distress (fewer than `min_ratings`, or no more than `min_judged_share` of them) and none found it, the pass is `not_assessable` with the raters' reasons: no value, no confidence, never `absent`, and nobody is asked. `gap_passes` names the drives on each distress, also where the other drive gave the section its value. A person can still fill a gap by naming the pass.
- Output in `consensus/<name>/`: `consensus.jsonl` (one record per rated section, with every rating, the reasons and the provenance), `consensus.csv`, `passes.csv` (each pass by itself), `gaps.csv`, `queue.csv`, `summary.json`. The same inputs give the same files. A name belongs to its runs, method and rules. Runs that saw different pictures, or pictures no longer in `frames.csv`, are refused.
- `review` serves a page on this machine only (127.0.0.1) with the frames at native size, what each rating said, and an empty form. Decisions are appended to `consensus/<name>/decisions.jsonl` with name and time and applied on top; the rating files are never written to. A decision can name a pass; without one it is for every pass that waits, never for an agreed value. The latest decision for a pass counts.
- Agreement shows that ratings repeat, not that they are right. Whoever decides on the review page has seen the models' answers, so decisions (`saw_model_output`) must not be used to measure the models.

Tests: `venv/bin/python -m pytest condition/tests` (synthetic GPX and video).

## Exports (stage 10)

```
venv/bin/python -m condition export survey.yaml --name c1 --segments 500,1000
```

- Writes `export/<name>/` from one consensus: `sections.csv` and `sections.geojson` (every 100 m section of the road, with `state` rated, queued or not_rated), `passes.csv` (each drive by itself), `gaps.csv` (what a drive could not judge, and why), `segments_<L>m.csv` and `segments_homogeneous.csv`, `hdm4_sections.csv` with `hdm4_fields.csv`, `not_surveyed.csv`, `report.html` and `export.json`. These files hold the road's coordinates: keep them out of the repository.
- Segments add up metres and counts and work the extent out again (`condition/segments.py`). An empty value means not known, never sound; a section with `gaps` is rated only for the rest; `judged_m`, `queued_m`, `not_assessable_m` and `not_rated_m` add up to the segment's length. The visual index covers rated items only and must not be compared with a full VCI.
- Homogeneous sections break where the class of the worst degree changes; a run under 200 m joins its nearest neighbour in class (`HOMOGENEOUS_MIN_LENGTH_M`, a judgement). Waiting and not rated road is never joined to judged road.
- `hdm4_sections.csv` is a table to load by hand, not an HDM-4 import file. Roughness, rutting, texture, strength and every area are left empty, with the reason in `hdm4_fields.csv`. Potholes per km are a rater's count in the worse of the drives, not HDM-4's standard units. Its rows trace to `sections.csv` by chainage.
- `condition/appraisal.py` turns the rows of `sections.csv` into the appraisal's condition record and the inputs of `engine.cba.run_cba`. A person gives the IRI and its source; a missing surface type, IRI, traffic or cost raises. `app.py` does not use it yet (stage 11).
- `report.html` opens with the share of the road rated, waiting and not rated. It needs no network. The roadside is not surveyed by any stage, and the report says so.
