"""Arithmetic on ratings: one section from an answer, a segment from sections, and the indices."""

from __future__ import annotations

import bisect
from typing import Any

from condition.method import Method, validate_answer

META_KEYS = ("section_id", "pass_id", "chainage_start_m", "chainage_end_m", "frame_chainages_m",
             "spacing_m", "model", "prompt_version", "image_sha256")
IRI_SOURCE = "visual_estimate"


class RatingError(ValueError):
    """Ratings cannot be combined or an input is missing."""


def extent_code(method: Method, percent: float) -> int:
    """The extent (1 to 5) of a share of length in percent. Zero or less is not an extent."""
    if not 0 < percent <= 100 + 1e-9:
        raise ValueError(f"extent is defined for a share above 0 and up to 100 percent, got {percent}")
    for code, level in sorted(method.data["extent_scale"]["levels"].items()):
        top = level["up_to_percent"]
        if percent < top or (level["top_included"] and percent <= top + 1e-9):
            return int(code)
    raise ValueError(percent)


def section_rating(method: Method, answer: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Turn a rater's answer for one section and pass into a rating row with quantities."""
    missing = [k for k in META_KEYS if meta.get(k) in (None, "", [])]
    if missing:
        raise RatingError(f"section rating needs {missing}")
    chain = list(meta["frame_chainages_m"])
    if len(meta["image_sha256"]) != len(chain):
        raise RatingError("one image hash is needed for each frame")
    validate_answer(method, answer, len(chain))
    length = float(meta["chainage_end_m"]) - float(meta["chainage_start_m"])
    spacing = float(meta["spacing_m"])
    counts = {v: 0 for v in method.data["road_visible"]}
    for f in answer["frames"]:
        counts[f["road_visible"]] += 1
    assessed = len(chain) - counts["not_visible"]
    assessed_m = min(assessed * spacing, length)
    out = {}
    for d in method.asked:
        a = answer["distresses"][d["id"]]
        row: dict[str, Any] = {"status": a["status"], "degree": None, "extent": None, "affected_length_m": None,
                               "count": None, "at_m": [], "reason": a.get("reason")}
        if a["status"] == "present":
            affected = min(len(a["frames"]) * spacing, assessed_m)
            row.update(degree=a["degree"], affected_length_m=affected, extent=extent_code(method, 100 * affected / assessed_m),
                       count=a.get("count"), at_m=sorted(chain[i - 1] for i in a["frames"]))
        elif a["status"] == "absent":
            row.update(degree=0, affected_length_m=0.0)
        out[d["id"]] = row
    return {
        "section_id": meta["section_id"], "pass_id": meta["pass_id"],
        "chainage_start_m": meta["chainage_start_m"], "chainage_end_m": meta["chainage_end_m"], "length_m": length,
        "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
        "model": meta["model"], "prompt_version": meta["prompt_version"], "image_sha256": list(meta["image_sha256"]),
        "frames": len(chain), "frames_by_visibility": counts, "visibility_source": "rater",
        "assessed_length_m": assessed_m, "assessed_share": assessed_m / length if length else 0.0,
        "distresses": out,
    }


def merge_sections(method: Method, sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine section ratings of one pass into one segment by adding quantities, never codes."""
    if not sections:
        raise RatingError("no sections to merge")
    for key in ("pass_id", "method_sha256", "model", "prompt_version"):
        if len({s[key] for s in sections}) != 1:
            raise RatingError(f"sections differ in {key}; ratings are merged only within one")
    if sections[0]["method_sha256"] != method.sha256:
        raise RatingError("sections were rated with a different method file")
    sections = sorted(sections, key=lambda s: s["chainage_start_m"])
    length = sum(s["length_m"] for s in sections)
    out = {}
    for d in method.asked:
        rows = [(s, s["distresses"][d["id"]]) for s in sections]
        known = [(s, r) for s, r in rows if r["status"] != "not_assessable"]
        assessed_m = sum(s["assessed_length_m"] for s, _ in known)
        present = [(s, r) for s, r in known if r["status"] == "present"]
        row: dict[str, Any] = {"status": "not_assessable", "degree": None, "max_degree": None, "worst_at_m": [],
                               "extent": None, "affected_length_m": None, "degree_lengths_m": {}, "count": None,
                               "count_per_km": None, "assessed_length_m": assessed_m,
                               "sections_not_assessable": len(rows) - len(known)}
        if present:
            by_degree: dict[int, float] = {}
            for _, r in present:
                by_degree[r["degree"]] = by_degree.get(r["degree"], 0.0) + r["affected_length_m"]
            affected = sum(by_degree.values())
            worst = max(by_degree)
            row.update(status="present", degree=max(by_degree, key=lambda k: (by_degree[k], k)), max_degree=worst,
                       worst_at_m=sorted(m for _, r in present if r["degree"] == worst for m in r["at_m"]),
                       extent=extent_code(method, 100 * affected / assessed_m), affected_length_m=affected,
                       degree_lengths_m={str(k): v for k, v in sorted(by_degree.items())})
            if d.get("count"):
                n = sum(r["count"] for _, r in present)
                row.update(count=n, count_per_km=1000 * n / assessed_m)
        elif known:
            row.update(status="absent", degree=0, max_degree=0, affected_length_m=0.0)
            if d.get("count"):
                row.update(count=0, count_per_km=0.0)
        out[d["id"]] = row
    assessed = sum(s["assessed_length_m"] for s in sections)
    return {
        "pass_id": sections[0]["pass_id"], "section_ids": [s["section_id"] for s in sections],
        "chainage_start_m": sections[0]["chainage_start_m"], "chainage_end_m": sections[-1]["chainage_end_m"],
        "length_m": length, "assessed_length_m": assessed, "assessed_share": assessed / length if length else 0.0,
        "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
        "model": sections[0]["model"], "prompt_version": sections[0]["prompt_version"],
        "image_sha256": [h for s in sections for h in s["image_sha256"]],
        "distresses": out,
    }


def vci(method: Method, distresses: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The Visual Condition Index over the weighted items that were rated, labelled full or partial."""
    spec = method.data["vci"]
    weighted = [d for d in method.distresses if d["vci_weight"] is not None]
    total = top = 0.0
    included, left_out = [], []
    for d in weighted:
        r = distresses.get(d["id"])
        if r is None or r["status"] not in ("present", "absent"):
            left_out.append(d["id"])
            continue
        included.append(d["id"])
        top += spec["max_degree"] * spec["max_extent"] * d["vci_weight"]
        if r["status"] == "present":
            total += r["degree"] * r["extent"] * d["vci_weight"]
    if not included:
        return {"value": None, "complete": False, "label": "unavailable", "reason": "no weighted item was rated",
                "included": [], "missing": left_out, "category": None}
    value = 100 * (1 - total / top)
    complete = not left_out
    category = None
    if complete:
        category = next(c["name"] for c in spec["categories"] if value >= c["from"])
    return {"value": value, "complete": complete, "label": "full" if complete else "partial: rated items only",
            "reason": None, "included": included, "missing": left_out, "category": category}


def is_index(method: Method, cracking: tuple[int, float] | None, deformation: tuple[int, float] | None,
             repairs: tuple[int, float] | None) -> int:
    """The MoWT 2004 damage index Is from (severity 1 to 3, extent in percent) of each group."""
    spec = method.data["is_index"]

    def band(percent: float) -> int:
        if not 0 < percent <= 100:
            raise ValueError(f"extent in percent must be above 0 and at most 100, got {percent}")
        return bisect.bisect_left(spec["extent_bands_percent"], percent)

    def index(pair: tuple[int, float] | None, table: dict[int, list[int]]) -> int:
        if pair is None:
            return 0
        if pair[0] not in table:
            raise ValueError(f"severity must be 1, 2 or 3, got {pair[0]}")
        return table[pair[0]][band(pair[1])]

    def group(i: int) -> int:
        return next(n for n, g in enumerate(spec["groups"]) if i in g)

    first = spec["first_index"][group(index(deformation, spec["index"]))][group(index(cracking, spec["index"]))]
    return min(first + index(repairs, spec["repairs_correction"]), spec["maximum"])


def is_from_segment(method: Method, segment: dict[str, Any]) -> dict[str, Any]:
    """Is for a segment, or a statement of why it is not derived. Never a stand-in value."""
    spec = method.data["is_index"]
    if spec.get("severity_from_degree") is None:
        return {"value": None, "status": "not_derived", "reason": spec["blocked"]}
    raise NotImplementedError("a severity_from_degree rule exists but this code does not apply it yet")


def iri_band(segment: dict[str, Any], vci_result: dict[str, Any], formula: dict[str, Any] | None = None) -> dict[str, Any]:
    """An estimated IRI band from a calibrated formula, or unavailable. Never a measured roughness."""
    out = {"iri_visual_estimate_low_m_km": None, "iri_visual_estimate_high_m_km": None, "source": IRI_SOURCE,
           "formula": None, "calibration": None, "status": "unavailable", "reason": None}
    if formula is None:
        out["reason"] = "no formula has been fitted on calibration data"
        return out
    out.update(formula=formula["id"], calibration=formula["calibration"])
    if vci_result.get("value") is None:
        out["reason"] = "no index to estimate from"
        return out
    for b in formula["bands"]:
        if b["vci_from"] <= vci_result["value"] <= b["vci_to"]:
            out.update(iri_visual_estimate_low_m_km=b["low"], iri_visual_estimate_high_m_km=b["high"], status="estimated")
            return out
    out["reason"] = "the index falls outside the range the formula was fitted on"
    return out


def export_rows(method: Method, segment: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per distress of the method, including those a dashcam cannot survey."""
    keys = ("pass_id", "chainage_start_m", "chainage_end_m", "length_m", "method_id", "method_version",
            "method_sha256", "model", "prompt_version", "section_ids", "image_sha256")
    rows = []
    for d in method.distresses:
        row = {k: segment[k] for k in keys}
        row.update(distress=d["id"], name=d["name"])
        if d["dashcam"] == "no":
            row.update(status="not_surveyed", reason=d["dashcam_reason"], degree=None, max_degree=None, extent=None,
                       affected_length_m=None, count=None, worst_at_m=[])
        else:
            r = segment["distresses"][d["id"]]
            row.update(status=r["status"], reason=None, degree=r["degree"], max_degree=r["max_degree"], extent=r["extent"],
                       affected_length_m=r["affected_length_m"], count=r["count"], worst_at_m=r["worst_at_m"])
        rows.append(row)
    return rows
