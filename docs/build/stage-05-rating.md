# Stage 5. What a rating is: the method, the answer schema and the arithmetic

## Objective

Fix what a rating is, as data, before any model is asked for one: which distresses a rater is
asked about, on what scales, what a valid answer looks like, and how answers for 100 m sections
become quantities, a rating for a longer segment and an index. No model is called in this stage.

## Why

- **The method is published, not invented.** Degree (0 to 5) and extent (1 to 5) per distress
  follow TMH9 Part A (Tables A.1 and A.2) and the ReCAP Raters Guideline Part B, which also gives
  the distress list, the degree descriptions and the Visual Condition Index. Uganda's own damage
  index Is comes from the MoWT 2004 Pavement Rehabilitation Manual (Figure 3.1). The values are in
  `condition/method/recap_flexible.yaml`, each with its table and page. That file is part of this
  specification and a person with pavement knowledge reads it at Gate B.
- **A dashcam cannot see everything, and the data must say so.** Rutting is a depth, roughness is
  felt, binder condition is judged by touch. Ten of the 25 items are marked `dashcam: "no"`. They
  are never asked of a rater and are exported as not surveyed, never as sound.
- **"I could not see" is not "it is not there".** On the real survey a vehicle hid part of the road
  in 40 % of frames. The rater states for each frame how much road it shows, and each distress is
  present, absent or not assessable. Road nobody saw is left out of the length a rating speaks for.
- **Codes are not averaged.** Extent is a share of length, so it depends on the length looked at:
  one pothole cluster is 10 % of a 100 m section and 0.5 % of a 2 km segment. Sections therefore
  carry quantities (metres affected, counts), and a segment's extent is worked out again from the
  sums. Averaging twenty section codes would make an isolated severe defect disappear, which is
  the case TMH9's extent 1 exists to record.

### What the manuals did not give, stated plainly

1. **One of the three manuals was read as a machine text extract, not as pages.** The hosts are
   closed to the session that wrote this brief. The ReCAP guideline and the MoWT manual were
   later supplied as PDFs and checked first hand (11 December 2026). TMH9 Part A was not. A first
   version of this specification filled one cell of Figure 3.1 from the pattern of the table and
   got it wrong: the page prints severity 1 as 1, 3, 3, and the page is now followed. Degree
   descriptions are shortened. Gate B checks the file against the pages.
2. **Is cannot be derived from a dashcam.** Figure 3.1 turns severity (1 to 3) and extent into
   Is, and this stage builds and tests that flow chart. Appendix A of the manual defines the
   severities. Half of the index is deformation and rutting, graded by depth under a 1.5 m
   straightedge (under 2 cm, 2 to 4 cm, over 4 cm), which stills cannot measure. Is is therefore
   reported as `not_derived` with that reason. Counting unseen deformation as none would
   understate every section and would be a silent fallback. With rut depths from another source,
   Is could be completed later.
3. **One worked example exists and is a test.** ReCAP Annex C (p. 53) rates 22 of the 23 items
   on one section and gets 81.4. `test_vci_reproduces_the_published_example` feeds those ratings
   in and expects that value. The MoWT manual's text gives no worked example of Is, so every
   kind of cell of Figure 3.1 is tested instead.
4. **A dashcam index is partial.** The published VCI sums over 23 weighted items. Here 15 can be
   rated. Annex C leaves an unrated item out of both sums, and this system does the same, but
   leaving out 8 items that include rutting and roughness is a different thing from leaving out
   one. The index is labelled partial, gets no category and must not be compared with a full VCI.
5. **There is no IRI formula.** None has been fitted on calibration data, so none is applied. The
   function exists so that an estimate, when there is one, can only ever leave as a labelled band.

### Three choices that are this project's own

They are marked `tara:` in the method file and are open to change at Gate B or after calibration.

- **Which distresses a dashcam can show** (`dashcam: yes | partly | no`). A judgement.
- **Extent from frames.** The rater names the frames a distress is seen in. Each frame stands for
  `spacing_m` of road, so affected length is frames times spacing. This is coarse, a person can
  check it on the contact sheet, and it is repeatable. Forward frames overlap, so it leans high.
- **Counts** of potholes, patches and surfacing failures. ReCAP records degree and extent only.
  Counts are kept because they add up across sections and HDM-4 asks for potholes per km.

## Inputs

- Stages 0 to 4 and 13 merged. Gate A answered (`docs/build/gate-A.md`).
- `condition/method/recap_flexible.yaml`, which this specification supplies. The build does not
  change it.
- `acceptance/stage05/`, which defines done. Read it first.

## What to build

### 1. `condition/method/__init__.py`

- `load_method(path=DEFAULT_PATH) -> Method`, a frozen dataclass with `id`, `version`, `sha256`
  (of the file's bytes), `data` (the parsed file), `distresses`, `asked` (those not marked `no`)
  and `distress(id)`. It raises `MethodError` naming the fault when a distress lacks `dashcam`,
  `dashcam_reason`, `source` or `vci_weight`, or is asked without degrees 1, 3 and 5.
- `answer_schema(method) -> dict`: the JSON schema of one answer. It is the same for every
  request, so its compiled form is reused. It uses only what Claude structured outputs accept:
  every object closed with all properties required, `enum`, `const` and `anyOf`, and no numeric,
  length or conditional keywords. An answer is

  ```json
  {"frames": [{"frame": 1, "road_visible": "clear", "hidden_by": ""}],
   "distresses": {"potholes": {"status": "present", "degree": 4, "frames": [3, 4], "count": 2},
                  "bleeding": {"status": "not_assessable", "reason": "wet surface"},
                  "edge_break": {"status": "absent"}},
   "comment": ""}
  ```

  with one entry per frame shown and one per distress asked. `count` exists only for distresses
  with `count: true`.
- `validate_answer(method, answer, n_frames)` raises `AnswerError` for what the schema cannot
  express: each frame 1 to `n_frames` once; exactly the distresses asked; `present` with a degree
  of 1 to 5, at least one frame, only frames in which the road is visible, and a count where one
  is asked; `absent` refused when no frame shows the road; `not_assessable` with a reason. The
  message for a degree without frames contains the word `extent`.
- `render_prompt(method, version="section_v1") -> Prompt(version, text, sha256)` fills
  `condition/method/prompts/<version>.md`. Each distress asked appears as `[id] name` with its
  degree descriptions, and its `dashcam_reason` when it is only partly visible. Distresses marked
  `no` are not mentioned at all. The text tells the rater to state road visibility per frame, to
  count a defect once when two frames show it, and that not being able to tell is not absence.
  The wording is a first version. It is tuned later, on calibration data only.

### 2. `condition/rating.py`

- `extent_code(method, percent) -> int` from the bands in the file: under 5 is 1, up to 10 is 2,
  up to 25 is 3, up to 50 is 4, above 50 is 5. Zero or less raises.
- `section_rating(method, answer, meta) -> dict`. `meta` must carry `section_id`, `pass_id`,
  `chainage_start_m`, `chainage_end_m`, `frame_chainages_m`, `spacing_m`, `model`,
  `prompt_version` and `image_sha256` (one per frame); a missing one raises `RatingError` naming
  it. The row records those, the method id, version and hash, `frames_by_visibility`,
  `visibility_source` (`"rater"` here, so that another source can be recorded later),
  `assessed_length_m` (frames not marked `not_visible`, times spacing, at most the section
  length) and `assessed_share`. Per distress: `status`, `degree` (0 when absent, `None` when not
  assessable), `affected_length_m`, `extent` (share of the assessed length), `count`, `at_m` (the
  chainages of the frames) and `reason`.
- `merge_sections(method, sections) -> dict`, for sections of one pass. It refuses sections that
  differ in pass, model, prompt version or method hash. Per distress it adds affected lengths and
  counts over the sections where the distress could be assessed, and gives `extent` from those
  sums, `degree` (the degree with the greatest affected length; the higher on a tie),
  `max_degree`, `worst_at_m`, `degree_lengths_m`, `count_per_km`, `assessed_length_m` and
  `sections_not_assessable`. A distress assessable nowhere is `not_assessable`. Extent is a share
  of the length that was seen, which assumes the hidden road is like the seen road; the row
  carries `assessed_share` so a reader can judge that.
- `vci(method, distresses) -> dict` with `value`, `complete`, `label` (`full` or
  `partial: rated items only`), `included`, `missing` and `category` (only when complete).
- `is_index(method, cracking, deformation, repairs) -> int`, each argument `None` or
  `(severity, extent_percent)`, following Figure 3.1 and ending at 7.
  `is_from_segment(method, segment)` returns `value: None`, `status: "not_derived"` and the reason
  while the file has no severity rule.
- `iri_band(segment, vci_result, formula=None) -> dict` with keys
  `iri_visual_estimate_low_m_km`, `iri_visual_estimate_high_m_km`, `source` (always
  `visual_estimate`), `formula`, `calibration`, `status` and `reason`. With no formula, or an
  index outside the formula's range, the band is `None` and the status `unavailable`.
- `export_rows(method, segment) -> list[dict]`: one row per distress of the method, in file order,
  with `status: "not_surveyed"` and the reason for those a dashcam cannot show. Every row carries
  the model, prompt version, method version and hash, section ids and image hashes.

### 3. Housekeeping

Add `5` to `docs/build/built.txt` as the last step. Describe the method package in
`condition/README.md` and in the `condition/` section of `CLAUDE.md`.

## Done when

`make verify STAGE=5` exits 0 and its last line is `STAGE 5 PASS`. That requires:

1. Every test in `acceptance/stage05/` passes (41 tests, none needs footage).
2. The acceptance tests of the stages in `docs/build/built.txt` and the unit tests pass.
3. The rule checks report nothing.

## Gate B, before stage 6

A person with pavement knowledge reads `condition/method/recap_flexible.yaml` beside the manuals
and answers the questions in `docs/build/gate-B.md`. Changes go in through a `spec/` pull request.

## Constraints

- Work on branch `build/stage-05`, created from `main` after this spec is merged.
- No change under `acceptance/`, to `docs/build/stage-*.md` or to
  `condition/method/recap_flexible.yaml`.
- No API call, no new dependency, no change to `video/`, `engine/` or `app.py`.
- Nothing stands in for a missing value: no default degree, no assumed absence, no Is without a
  published severity rule, no IRI without a fitted formula.

## Not in scope

- Calling a model, the batch runner and the cost ledger (stage 6).
- Reconciling the two passes of a section. `merge_sections` works within one pass.
- Choosing segment boundaries. Any run of sections can be merged.
- Detecting hidden road by any means other than the rater. The row records the source.
- The Is severity rule, an IRI formula, and tuning the prompt.

## Goal command

```text
/goal Implement stage 5 as specified in docs/build/stage-05-rating.md. Done when `make verify STAGE=5` exits 0 and its output in this conversation ends with "STAGE 5 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made and no dependency is added; work stays on branch build/stage-05. If a done-criterion cannot be met, write the reason to docs/build/stage-05-BLOCKED.md and stop. Or stop after 30 turns.
```

When it finishes, commit, push the branch and open a pull request titled
"Stage 5: rating method, answer schema and arithmetic".
