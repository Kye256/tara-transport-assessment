# Stage 10. Aggregation and exports

## Objective

Deliver the condition dataset in the forms its users need: a 100 m table, longer segments, an HDM-4
table, the appraisal's inputs and a report. Each is a thin layer over the consensus of stage 9.

## Why

- **Codes must not be averaged.** A segment is rebuilt from metres and counts, and its extent is worked
  out again from the sums, so one severe pothole is not smoothed away. The worst 100 m is named.
- **What is not known has to travel too.** A blank read as "sound" is the most expensive mistake this
  dataset could cause. Every form separates found, absent, waiting for a person, not assessable,
  not rated and not surveyed, and lengths are kept for each.
- **HDM-4 and the CBA both want roughness, and no dashcam measures it.** Neither adapter estimates one.

### Choices that are this project's own

- **Homogeneous sections.** The usual way to find them is the cumulative difference approach
  (AASHTO Guide for Design of Pavement Structures 1993, Appendix J). It needs one continuous
  measurement along the road, such as deflection or roughness, which this survey does not have.
  The rule here works on codes instead. A 100 m section's class is its worst degree: none (0), slight
  (1, 2), warning (3) or severe (4, 5), which follows TMH9's reading of degrees 1, 3 and 5. The road
  breaks where the class changes. A run shorter than the minimum joins the neighbour nearest in class,
  the worse on a tie, and takes its class. Its own quantities, worst degree and worst section stay.
  The minimum of 200 m is a judgement, not a standard. Once roughness is measured, use the
  cumulative difference approach.
- **Road that is waiting or not rated is its own class** and is never joined to road that was judged.
- **The HDM-4 file is a table of values, not an HDM-4 import file.** The import format of the program
  could not be checked against its documentation, so the brief fixes the fields and units instead, and
  a person maps them when loading.
- **Potholes per kilometre are the number a rater counted.** HDM-4 counts potholes in standard units
  of 0.1 m² of area. No area is measured, so the field says that the two are not the same.

### A gap in the plan

The plan asks for a roadside and equity summary per section. No stage built so far observes the
roadside: the raters are asked about the pavement only. This stage therefore lists
`roadside_and_equity` as not surveyed, with the reason, and gives no summary. Filling it needs its
own question set and its own check, as a separate stage.

## Inputs

- Stage 9 merged. From the output folder: `consensus/<name>/` and `sections.geojson`; the manifest.
- `acceptance/stage10/`, which this specification supplies. It uses the helpers of stage 9.

## What to build

### 1. `condition/segments.py`

- `section_table(manifest, method, name) -> list[dict]`: one row for **every** section of the road, in
  order, with `section_id`, `section_index`, `start_m`, `end_m`, `length_m`, `state`, `confidence`,
  `surface_type`, `distresses`, `image_sha256` and `sources` (`models`, `prompt_versions`,
  `method_version`, `rules_version`, so that every exported row can carry them: standing rule 6). `state` is `queued` when anything waits,
  `not_rated` when the consensus has no record, else `rated`. Every asked distress is in every row
  with `status` (`present`, `absent`, `queued`, `not_assessable` or `not_rated`), `degree`, `extent`,
  `affected_length_m`, `assessed_length_m`, `count`, `confidence` and `reason`.
- `fixed(rows, length_m) -> list[list[dict]]`: whole sections by where they start. `SegmentError`
  when the length is not a whole multiple of the section length.
- `homogeneous(rows, min_length_m) -> list[list[dict]]` by the rule above.
- `merge(method, rows) -> dict`: per distress, `status` (present or absent if any section could be
  judged, else `queued`, `not_assessable` or `not_rated`, the first that occurs), summed
  `affected_length_m`, `assessed_length_m` and `count`, `extent` from the sums, `degree` (greatest
  affected length, the higher on a tie), `max_degree`, `worst_section_id` (highest degree, then
  greatest affected length, then first), `count_per_km` of assessed road, `confidence_lengths_m`
  (`high`, `medium`, `person`), and `judged_m`, `queued_m`, `not_assessable_m`, `not_rated_m`, which
  add up to the segment's length. Also the partial `vci`, `is_index` (`not_derived`) and ids. The
  segment also carries `sources` and `image_list_sha256`, one hash over its sections' picture hashes in
  order, one per line (the hashes themselves are in `sections.csv`). Use the
  stage 5 arithmetic (`rating.extent_code`, `rating.vci`, `rating.is_from_segment`).

### 2. `condition/hdm4.py`

- `FIELDS`: the agreed fields, in this order.

| Field | Unit | Filled |
|---|---|---|
| `section_id`, `section_name` | text | yes |
| `start_km`, `end_km`, `length_km` | km | yes |
| `carriageway_width_m` | m | from the manifest, or empty |
| `surface_type` | text | from the manifest |
| `potholes_per_km` | number/km | raters' count, or empty where nothing was judged |
| `potholes_judged_share` | share 0 to 1 | yes |
| `cracks_affected_length_pct`, `ravelling_affected_length_pct`, `edge_break_affected_length_pct` | % of assessed length | yes, or empty; cracks are the widest of the asked crack types, because they can overlap |
| `iri_visual_estimate_low_m_km`, `iri_visual_estimate_high_m_km`, `iri_visual_estimate_source` | m/km, text | only when a formula exists |
| `roughness_iri_m_km` | m/km | never |
| `mean_rut_depth_mm`, `texture_depth_mm`, `skid_resistance`, `structural_number` | mm, mm, SFC50, none | never |
| `all_structural_cracking_pct`, `wide_structural_cracking_pct`, `ravelled_area_pct` | % of carriageway area | never: metres of road are known, not areas |
| `edge_break_m2_per_km`, `transverse_thermal_cracks_per_km` | m²/km, number/km | never |
| `models`, `prompt_versions`, `method_version`, `rules_version`, `image_list_sha256` | text | yes: where the row comes from, not HDM-4 inputs |

- `rows(manifest, merged, formula=None) -> list[dict]` with `None` for empty; the IRI band comes from
  `rating.iri_band`. `check(rows)` raises `Hdm4Error` when the fields differ, a band has no
  `visual_estimate` source, or a field that is never filled holds a value.
- `field_list(rows) -> list[dict]`: `field`, `unit`, `filled` (`yes`, `partly` or `no`), `reason`.
  Every field that is empty anywhere has a reason.

### 3. `condition/appraisal.py`

- `condition_store(rows, *, iri_m_km, iri_source) -> dict` from the rows of `sections.csv`. Keys as the
  appraisal's own store has them where they can be known (`source`, `surface_type`, `iri`,
  `defects`, `sections`), with `iri_source`, `road_length_km`, `judged_share` (rated length over road
  length) and `not_given`, which names `condition_rating`, `overall_condition` and
  `drainage_condition` with why. `AppraisalError` for: no rows, no rated section, a surface type
  missing (naming the section), mixed or unknown to the appraisal, an IRI that is not a finite
  number above 0, or an IRI without a source. **A person gives the IRI and says where it is from.**
- `cba_inputs(store, *, base_adt, growth_rate, construction_cost_total, **more) -> dict` for
  `engine.cba.run_cba`, with the vehicle operating costs scaled by IRI exactly as `app.py` does. A
  missing value raises, naming it.
- Nothing in `app.py` changes; stage 11 connects it.

### 4. `condition/report.py`

One HTML file that needs nothing else: no script, link, image or font from outside. Its first
section (`id="coverage"`) gives the share of road length rated, waiting for a person and not rated,
and what is not surveyed at all. Then the map (the reference line, drawn), the strip chart along the
road, confidence with the sentence that agreement does not show that any rating is right, the
homogeneous sections as a table, the limits of the method, and the sources (models, prompt, method and rules
versions with hashes). Each section of the map and strip says what it is when pointed at. Everything
that came from a file is escaped. Condition is never shown by colour alone.

### 5. `condition/export.py` and the command

- `python -m condition export survey.yaml --name N [--segments 500,1000]` prints the coverage and the
  files. `build(manifest, method, name, lengths) -> dict` writes `export/<N>/`: `sections.csv`,
  `sections.geojson` (the same values, `null` where unknown), `segments_<L>m.csv` for each length and
  `segments_homogeneous.csv` (one row per segment and distress), `hdm4_sections.csv`,
  `hdm4_fields.csv`, `not_surveyed.csv` (`item`, `reason`: each distress a dashcam cannot show, `iri`,
  `is_index`, `vci_category`, `roadside_and_equity`), `report.html` and `export.json` (sources with
  hashes, the coverage, and the files written).
- `sections.csv` has per distress `<id>_status`, `_degree`, `_extent`, `_affected_m`, `_assessed_m`,
  `_count` and `_confidence`, and `_status` = `not_surveyed` for those a dashcam cannot show; `waiting`
  lists what waits.
- The same consensus gives byte-identical files. Files of an earlier export that are not made again
  are removed; any other file in the folder is left alone. Everything is worked out before anything
  is written. Errors go to standard error with exit code 1.
- Default lengths and the 200 m minimum live in `config/parameters.py`.

### 6. Housekeeping

`condition/README.md` and the `condition/` section of `CLAUDE.md`. Add `10` to
`docs/build/built.txt` as the last step.

## Constraints

- Work on branch `build/stage-10`. No change under `acceptance/` or to `docs/build/stage-*.md`,
  `condition/consensus_rules.yaml` or `condition/method/recap_flexible.yaml`.
- No API call, no network, no new dependency, no change to `video/`, `engine/` or `app.py`.
- Consensus and rating files are only read. Exports hold the road's coordinates: they stay in the
  survey's output folder and are never committed.

## Not in scope

- An IRI formula: it needs measured roughness. Until then the band is empty.
- Roadside and equity observations, and connecting the appraisal's screens (stage 11).

## Done when

`make verify STAGE=10` prints `STAGE 10 PASS`. The last test checks the sums on a real consensus when
`TARA_RATED_SURVEY` names one, and is skipped otherwise.

## Goal command

```text
/goal Implement stage 10 as specified in docs/build/stage-10-exports.md. Done when `make verify STAGE=10` exits 0 and its output in this conversation ends with "STAGE 10 PASS". Constraints: nothing under acceptance/, docs/build/stage-*.md, condition/consensus_rules.yaml or condition/method/recap_flexible.yaml is modified; no test is skipped, deleted or loosened; no file under video/, engine/ or app.py is changed; no API call is made and no dependency is added; nothing from a real survey is committed; work stays on branch build/stage-10. If a done-criterion cannot be met, write the reason to docs/build/stage-10-BLOCKED.md and stop. Or stop after 30 turns.
```
