"""Write one consensus in the forms its users need, into ``export/<name>/``.

The 100 m table (CSV and GeoJSON), segments, the HDM-4 table, what was not surveyed and the report all
come from the same rows. Everything is worked out before anything is written. The files hold the road's
coordinates, so they belong to the survey's private output folder.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from condition import consensus, hdm4, rating, report, segments
from condition.manifest import Manifest, load_manifest
from condition.method import Method, load_method
from config.parameters import EXPORT_SEGMENT_LENGTHS_M, HOMOGENEOUS_MIN_LENGTH_M

RECORD = "export.json"
HOMOGENEOUS = "homogeneous"
VCI_CATEGORY_REASON = ("a category needs every weighted item of the index; a dashcam cannot rate them all, so the "
                       "index is partial and must not be compared with a full one")
ROADSIDE_REASON = ("no stage of this survey observes the roadside: the raters are asked about the pavement only, so there "
                   "is no roadside or equity summary")
SECTION_KEYS = ("degree", "extent", "affected_length_m", "assessed_length_m", "count", "confidence")
SHORT = {"affected_length_m": "affected_m", "assessed_length_m": "assessed_m"}
SEGMENT_KEYS = ("status", "degree", "max_degree", "extent", "affected_length_m", "assessed_length_m", "count",
                "count_per_km", "worst_section_id", "judged_m", "queued_m", "not_assessable_m", "not_rated_m")


# --- rows ------------------------------------------------------------------------------------

def _section_rows(method: Method, table: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in table:
        waiting = [did for did, d in r["distresses"].items() if d["status"] == segments.QUEUED]
        row = {key: r[key] for key in ("section_id", "section_index", "start_m", "end_m", "length_m", "surface_type",
                                       "state", "confidence")}
        row["waiting"] = ";".join(waiting)
        row["gaps"] = ";".join(segments.gaps(r))
        for item in method.distresses:
            did = item["id"]
            if item["dashcam"] == "no":
                row[f"{did}_status"] = segments.NOT_SURVEYED
                continue
            d = r["distresses"][did]
            row[f"{did}_status"] = d["status"]
            row.update({f"{did}_{SHORT.get(key, key)}": d[key] for key in SECTION_KEYS})
            row[f"{did}_from_pass"] = d["from_pass"]
            row[f"{did}_gap_passes"] = ";".join(d["gap_passes"])
        out.append({**row, **r["sources"], "image_sha256": ";".join(r["image_sha256"])})
    return out


def _directions(manifest: Manifest) -> dict[tuple[str, str], str]:
    """Which way each pass went along the road in each section, from ``pass_agreement.csv``."""
    with open(manifest.out_dir / "pass_agreement.csv", newline="", encoding="utf-8") as f:
        return {(r["pass_id"], r["section_id"]): r["direction"] for r in csv.DictReader(f)}


def _pass_rows(table: list[dict[str, Any]], pass_ids: list[str], directions: dict[tuple[str, str], str]) -> list[dict[str, Any]]:
    """What each drive says by itself: one row per section, pass and distress, ``not_rated`` where it has no word."""
    out = []
    for r in table:
        for pass_id in pass_ids:
            pictures = r["pass_image_sha256"].get(pass_id)
            listed = hashlib.sha256("\n".join(pictures).encode()).hexdigest() if pictures else None
            for did, d in r["distresses"].items():
                value = d["passes"].get(pass_id) or {"status": segments.NOT_RATED}
                out.append({"section_id": r["section_id"], "start_m": r["start_m"], "end_m": r["end_m"], "pass_id": pass_id,
                            "direction": directions.get((pass_id, r["section_id"])), "distress": did,
                            **{key: value.get(key) for key in segments.VALUE_KEYS}, **r["sources"], "image_list_sha256": listed})
    return out


def _segment_rows(merged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per segment and distress. The pictures are named by one hash over the list in ``sections.csv``."""
    out = []
    for n, s in enumerate(merged, 1):
        for did, d in s["distresses"].items():
            out.append({"segment_id": n, "start_m": s["start_m"], "end_m": s["end_m"], "length_m": s["length_m"],
                        "distress": did, **{key: d[key] for key in SEGMENT_KEYS},
                        **{f"confidence_{c}_m": d["confidence_lengths_m"][c] for c in segments.CONFIDENCES},
                        "vci": s["vci"]["value"], "vci_label": s["vci"]["label"], "vci_items": len(s["vci"]["included"]),
                        "is_index": s["is_index"]["status"], "section_ids": ";".join(s["section_ids"]), **s["sources"],
                        "image_list_sha256": s["image_list_sha256"]})
    return out


def not_surveyed(method: Method) -> list[dict[str, str]]:
    """Everything a reader could expect in a condition dataset that this one does not hold, and why."""
    rows = [{"item": d["id"], "name": d["name"], "reason": f"not surveyed by dashcam: {d['dashcam_reason']}"}
            for d in method.distresses if d["dashcam"] == "no"]
    nothing = {"section_ids": []}
    return rows + [
        {"item": "iri", "name": "IRI", "reason": rating.iri_band(nothing, {"value": None})["reason"]
         + "; roughness is measured with an instrument, never from pictures"},
        {"item": "is_index", "name": "MoWT damage index Is", "reason": rating.is_from_segment(method, nothing)["reason"]},
        {"item": "vci_category", "name": "Category of the visual condition index", "reason": VCI_CATEGORY_REASON},
        {"item": "roadside_and_equity", "name": "Roadside and equity", "reason": ROADSIDE_REASON}]


def coverage(table: list[dict[str, Any]]) -> dict[str, Any]:
    """Length and share of the road in each state, and how many single judgements are settled."""
    total = sum(r["length_m"] for r in table)
    lengths = {s: sum((r["length_m"] for r in table if r["state"] == s), 0.0)
               for s in (segments.RATED, segments.QUEUED, segments.NOT_RATED)}
    seen = [d["status"] for r in table if r["state"] != segments.NOT_RATED for d in r["distresses"].values()]
    return {"length_m": total, "lengths_m": lengths, "shares": {s: v / total for s, v in lengths.items()},
            "sections": len(table), "judgements": len(seen), "judgements_settled": len(seen) - seen.count(segments.QUEUED) - seen.count(segments.NOT_ASSESSABLE),
            "judgements_not_assessable": seen.count(segments.NOT_ASSESSABLE),
            "sections_with_gaps": sum(bool(segments.gaps(r)) for r in table)}


# --- files -----------------------------------------------------------------------------------

def _csv(rows: list[dict[str, Any]], fields: list[str] | None = None) -> str:
    """The rows as CSV text. ``fields`` is needed only where there can be no rows."""
    text = io.StringIO()
    w = csv.DictWriter(text, fieldnames=fields or list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)  # None is written as an empty cell
    return text.getvalue()


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, allow_nan=False) + "\n"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lengths(manifest: Manifest, lengths: Iterable[float]) -> list[float]:
    checked = [segments.check_length(float(v), manifest.section_length_m) for v in lengths]
    return sorted(set(checked))


def build(manifest: Manifest, method: Method, name: str, lengths: Iterable[float] = EXPORT_SEGMENT_LENGTHS_M) -> dict[str, Any]:
    """Export the consensus ``name`` and return the record written to ``export.json``.

    ``lengths`` are segment lengths in metres, each a whole number of sections; homogeneous sections are
    always made. Files of an earlier export of this name that are not made again are removed, and
    nothing else in the folder is touched. Raises before writing when anything is wrong.
    """
    lengths = _lengths(manifest, lengths)
    summary, _ = consensus.load(manifest.out_dir, name)
    table = segments.section_table(manifest, method, name)
    if not table:
        raise segments.SegmentError("sections.geojson has no sections")
    grouped = {f"{length:g}m": segments.fixed(table, length) for length in lengths}
    grouped[HOMOGENEOUS] = segments.homogeneous(table, HOMOGENEOUS_MIN_LENGTH_M)
    merged = {key: [segments.merge(method, g) for g in groups] for key, groups in grouped.items()}

    hdm4_rows = hdm4.rows(manifest, merged[HOMOGENEOUS])
    hdm4.check(hdm4_rows)
    section_rows = _section_rows(method, table)
    pass_rows = _pass_rows(table, [p.id for p in manifest.passes], _directions(manifest))
    features = json.loads((manifest.out_dir / "sections.geojson").read_text(encoding="utf-8"))["features"]
    lines = {f["properties"]["section_id"]: f["geometry"] for f in features}
    unknown = not_surveyed(method)
    record = {"survey_id": manifest.survey_id, "consensus": name,
              "consensus_sha256": _sha256(consensus.folder(manifest.out_dir, name) / "consensus.jsonl"),
              **{key: summary[key] for key in ("runs", "method_id", "method_version", "method_sha256", "rules_id",
                                               "rules_version", "rules_sha256")},
              "coverage": coverage(table), "segment_lengths_m": lengths,
              "homogeneous_min_length_m": HOMOGENEOUS_MIN_LENGTH_M}
    files = {
        "sections.csv": _csv(section_rows),
        "sections.geojson": _json({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": lines[r["section_id"]], "properties": r} for r in section_rows]}),
        **{f"segments_{key}.csv": _csv(_segment_rows(value)) for key, value in merged.items()},
        "passes.csv": _csv(pass_rows),
        "gaps.csv": _csv([r for r in pass_rows if r["status"] == segments.NOT_ASSESSABLE], list(pass_rows[0])),
        "hdm4_sections.csv": _csv(hdm4_rows), "hdm4_fields.csv": _csv(hdm4.field_list(hdm4_rows)),
        "not_surveyed.csv": _csv(unknown),
        "report.html": report.render(manifest, method, summary, record, table, merged[HOMOGENEOUS], lines, unknown),
    }
    record["files"] = sorted(files)

    target = manifest.out_dir / "export" / name
    target.mkdir(parents=True, exist_ok=True)
    _remove_earlier(target, keep=set(files))
    for file_name, text in files.items():
        (target / file_name).write_text(text, encoding="utf-8")
    (target / RECORD).write_text(_json(record), encoding="utf-8")
    return record


def _remove_earlier(target: Path, keep: set[str]) -> None:
    """Remove what an earlier export listed as its own and this one does not make."""
    if not (target / RECORD).exists():
        return
    for file_name in json.loads((target / RECORD).read_text(encoding="utf-8"))["files"]:
        if file_name not in keep and Path(file_name).name == file_name:
            (target / file_name).unlink(missing_ok=True)


# --- command ---------------------------------------------------------------------------------

def describe(record: dict[str, Any], folder: Path) -> str:
    """The coverage and the files, for the terminal."""
    c = record["coverage"]
    lines = [f"[export] {record['consensus']}: {c['length_m'] / 1000:.2f} km in {c['sections']} sections"]
    lines += [f"  {report.STATE_NAMES[s]}: {c['shares'][s]:.1%} of the road ({c['lengths_m'][s]:.0f} m)" for s in c["shares"]]
    lines.append(f"  single judgements settled: {c['judgements_settled']} of {c['judgements']}")
    lines.append(f"  could not be judged from the pictures: {c['judgements_not_assessable']}")
    lines += [f"  {consensus.NOTE}", f"  {folder}: {', '.join([*record['files'], RECORD])}"]
    return "\n".join(lines)


def _parse_lengths(text: str) -> list[float]:
    try:
        return [float(part) for part in text.split(",")]
    except ValueError as e:
        raise segments.SegmentError(f"--segments takes segment lengths in metres such as 500,1000, got {text!r}") from e


def main(argv: list[str]) -> int:
    """``python -m condition export survey.yaml --name N [--segments 500,1000]``."""
    ap = argparse.ArgumentParser(prog="python -m condition export", description=__doc__)
    ap.add_argument("manifest", help="path to survey.yaml")
    ap.add_argument("--name", required=True, help="the consensus to export")
    ap.add_argument("--segments", default=",".join(map(str, EXPORT_SEGMENT_LENGTHS_M)),
                    help="segment lengths in metres, separated by commas (default %(default)s)")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        record = build(m, load_method(), a.name, _parse_lengths(a.segments))
    except (ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(describe(record, m.out_dir / "export" / a.name))
    return 0
