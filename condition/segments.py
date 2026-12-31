"""Longer pieces of road from the 100 m sections: fixed lengths and homogeneous sections.

Quantities are added up and extents worked out again from the sums; codes are never averaged. Road that
waits for a person, could not be assessed or was not rated keeps its own length in every segment, so
that nobody can read "not known" as "nothing found". What stage 9 decided is only read here.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from typing import Any

from condition import consensus, rating
from condition.manifest import Manifest
from condition.method import Method

RATED = "rated"
QUEUED = consensus.QUEUED
NOT_RATED = "not_rated"
NOT_ASSESSABLE = "not_assessable"
NOT_SURVEYED = "not_surveyed"
JUDGED = ("present", "absent")
UNJUDGED = (QUEUED, NOT_ASSESSABLE, NOT_RATED)  # a segment nobody could judge takes the first of these it holds
CONFIDENCES = ("high", "medium", consensus.PERSON)
VALUE_KEYS = ("status", "degree", "extent", "affected_length_m", "assessed_length_m", "count", "confidence", "reason")

# Condition classes, mildest first. Waiting and not rated road is outside this order.
CLASSES = ("none", "slight", "warning", "severe")
CLASS_OF_DEGREE = {0: 0, 1: 1, 2: 1, 3: 2, 4: 3, 5: 3}
_ROUNDING_M = 1e-6


class SegmentError(ValueError):
    """Sections cannot be grouped or combined as asked."""


# --- the 100 m table -------------------------------------------------------------------------

def _sources(summary: dict[str, Any]) -> dict[str, str]:
    """What made the values, short enough to stand on every exported row."""
    return {"models": ";".join(sorted({r["model"] for r in summary["runs"]})),
            "prompt_versions": ";".join(sorted({r["prompt_version"] for r in summary["runs"]})),
            "method_version": summary["method_version"], "rules_version": summary["rules_version"]}


def _values(d: dict[str, Any]) -> dict[str, Any]:
    """A distress of the consensus: the section's value, the pass it comes from, and what each pass says."""
    passes = {pass_id: {key: p[key] for key in VALUE_KEYS} for pass_id, p in d["passes"].items()}
    # A person's decision has no rating to name, so the pass is the one that holds the section's value.
    source = None
    if d["status"] in JUDGED:
        same = [key for key in sorted(passes) if all(passes[key][k] == d[k] for k in VALUE_KEYS if k != "confidence")]
        source = d["taken_from"]["pass_id"] if d["taken_from"] else same[0]
    return {**{key: d[key] for key in VALUE_KEYS}, "from_pass": source, "gap_passes": d["gap_passes"], "passes": passes}


def gaps(row: dict[str, Any]) -> list[str]:
    """The distresses that at least one drive could not judge in a section."""
    return [did for did, d in row["distresses"].items() if d["gap_passes"]]


def _row(method: Method, section: dict[str, Any], record: dict[str, Any] | None, surface_type: str,
         sources: dict[str, str]) -> dict[str, Any]:
    if record is None:
        blank = {**dict.fromkeys(VALUE_KEYS), "status": NOT_RATED, "from_pass": None, "gap_passes": []}
        distresses = {item["id"]: {**blank, "passes": {}} for item in method.asked}
        state = NOT_RATED
    else:
        distresses = {item["id"]: _values(record["distresses"][item["id"]]) for item in method.asked}
        state = QUEUED if record["queued"] else RATED
    return {"section_id": section["section_id"], "section_index": section["section_index"],
            "start_m": float(section["start_m"]), "end_m": float(section["end_m"]), "length_m": float(section["length_m"]),
            "state": state, "confidence": record["confidence"] if record else None, "surface_type": surface_type,
            "distresses": distresses, "image_sha256": record["image_sha256"] if record else [],
            "pass_image_sha256": record["pass_image_sha256"] if record else {},
            "sources": sources}


def section_table(manifest: Manifest, method: Method, name: str) -> list[dict[str, Any]]:
    """Every section of the road in order, with what the consensus ``name`` says about it.

    A section without a record is ``not_rated``; one with anything waiting is ``queued``, and what is
    agreed in it is kept. Raises ConsensusError when there is no such consensus or it was made with another
    method file.
    """
    summary, records = consensus.load(manifest.out_dir, name)
    if summary["method_sha256"] != method.sha256:
        raise consensus.ConsensusError(f"{name} was made with another method file than the present one ({method.version})")
    path = manifest.out_dir / "sections.geojson"
    if not path.exists():
        raise SegmentError(f"sections.geojson is missing from {manifest.out_dir}; run the reference stage first")
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    sections = sorted((f["properties"] for f in features), key=lambda p: p["section_index"])
    by_id = {r["section_id"]: r for r in records}
    for s in sections:
        r = by_id.get(s["section_id"])
        if r is not None and (r["start_m"], r["end_m"]) != (float(s["start_m"]), float(s["end_m"])):
            raise SegmentError(f"section {s['section_id']} is not where {name} has it; build the consensus again")
    unknown = sorted(set(by_id) - {s["section_id"] for s in sections})
    if unknown:
        raise SegmentError(f"{name} has sections that sections.geojson does not have: {', '.join(unknown)}")
    sources = _sources(summary)
    return [_row(method, s, by_id.get(s["section_id"]), manifest.surface_type, sources) for s in sections]


# --- grouping --------------------------------------------------------------------------------

def check_length(length_m: float, section_length_m: float) -> float:
    """A segment length that holds whole sections, or SegmentError."""
    if not math.isfinite(length_m) or length_m <= 0:
        raise SegmentError(f"a segment length must be above 0 m, got {length_m}")
    times = length_m / section_length_m
    if round(times) < 1 or abs(times - round(times)) > 1e-9:
        raise SegmentError(f"a segment length must be a whole multiple of the {section_length_m:g} m sections, got {length_m:g}")
    return float(length_m)


def fixed(rows: list[dict[str, Any]], length_m: float) -> list[list[dict[str, Any]]]:
    """Sections grouped into segments of ``length_m`` from chainage 0. The last can be shorter."""
    if not rows:
        return []
    # The first section always has the full length unless it is the whole road.
    if len(rows) > 1:
        check_length(length_m, rows[0]["length_m"])
    groups: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(int((r["start_m"] + _ROUNDING_M) // length_m), []).append(r)
    return [groups[key] for key in sorted(groups)]


def condition_class(row: dict[str, Any]) -> str:
    """``none``, ``slight``, ``warning`` or ``severe`` by the worst degree; else ``queued`` or ``not_rated``.

    A rated section where no distress could be judged is ``not_rated``: nothing is
    known of it.
    """
    if row["state"] != RATED:
        return row["state"]
    degrees = [d["degree"] for d in row["distresses"].values() if d["status"] in JUDGED]
    return CLASSES[CLASS_OF_DEGREE[max(degrees)]] if degrees else NOT_RATED


def homogeneous(rows: list[dict[str, Any]], min_length_m: float) -> list[list[dict[str, Any]]]:
    """Sections grouped where the condition class stays the same.

    A run shorter than ``min_length_m`` joins the neighbour nearest in class, the worse on a tie, and
    takes its class; the shortest run goes first. Road that waits or was not rated is never joined to
    road that was judged. Quantities are not touched: ``merge`` still sees every section as it is.
    """
    runs: list[tuple[str, list[dict[str, Any]]]] = []

    def add(into: list, cls: str, group: list[dict[str, Any]]) -> None:
        if into and into[-1][0] == cls:
            into[-1][1].extend(group)
        else:
            into.append((cls, list(group)))

    for r in rows:
        add(runs, condition_class(r), [r])
    while True:
        choices = []
        for i, (cls, group) in enumerate(runs):
            length = sum(r["length_m"] for r in group)
            near = [j for j in (i - 1, i + 1) if 0 <= j < len(runs) and runs[j][0] in CLASSES]
            if cls in CLASSES and near and length < min_length_m - _ROUNDING_M:
                choices.append((length, i, near))
        if not choices:
            return [group for _, group in runs]
        _, i, near = min(choices)
        level = CLASSES.index(runs[i][0])
        joined = min(near, key=lambda j: (abs(CLASSES.index(runs[j][0]) - level), -CLASSES.index(runs[j][0])))
        runs[i] = (runs[joined][0], runs[i][1])
        together: list[tuple[str, list[dict[str, Any]]]] = []
        for cls, group in runs:
            add(together, cls, group)
        runs = together


# --- one segment -----------------------------------------------------------------------------

def _length(rows: Iterable[dict[str, Any]]) -> float:
    return sum((r["length_m"] for r in rows), 0.0)


def _merge_distress(method: Method, did: str, counted: bool, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One distress over a segment: sums, the extent worked out from them, and what is not known."""
    by_status: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_status.setdefault(r["distresses"][did]["status"], []).append(r)
    judged = [r for r in rows if r["distresses"][did]["status"] in JUDGED]
    out = {"status": None, "degree": None, "max_degree": None, "extent": None, "affected_length_m": None,
           "assessed_length_m": None, "count": None, "count_per_km": None, "worst_section_id": None,
           "confidence_lengths_m": {c: _length(r for r in judged if r["distresses"][did]["confidence"] == c)
                                    for c in CONFIDENCES},
           "judged_m": _length(judged), **{f"{s}_m": _length(by_status.get(s, [])) for s in UNJUDGED}}
    if not judged:
        return {**out, "status": next(s for s in UNJUDGED if s in by_status)}
    found = [(r["section_id"], r["distresses"][did]) for r in by_status.get("present", [])]
    affected = sum((d["affected_length_m"] for _, d in found), 0.0)
    assessed = sum((r["distresses"][did]["assessed_length_m"] for r in judged), 0.0)
    out.update(status="absent", degree=0, max_degree=0, affected_length_m=affected, assessed_length_m=assessed)
    if counted:
        out["count"] = sum(r["distresses"][did]["count"] for r in judged)
        out["count_per_km"] = out["count"] / (assessed / 1000.0) if assessed > 0 else None
    if found:
        lengths: dict[int, float] = {}
        for _, d in found:
            lengths[d["degree"]] = lengths.get(d["degree"], 0.0) + d["affected_length_m"]
        # max keeps the first of equals, so the worst section is the first along the road on a tie.
        worst_id, worst = max(found, key=lambda f: (f[1]["degree"], f[1]["affected_length_m"]))
        out.update(status="present", degree=max(lengths, key=lambda deg: (lengths[deg], deg)), max_degree=worst["degree"],
                   extent=rating.extent_code(method, 100.0 * affected / assessed), worst_section_id=worst_id)
    return out


def merge(method: Method, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A segment from sections of ``section_table``, which must follow one another.

    Extent is a share of the road that was judged, so it assumes that the rest is like it; the
    ``*_m`` lengths beside it say how much that is.
    """
    if not rows:
        raise SegmentError("no sections to merge")
    for a, b in zip(rows, rows[1:]):
        if b["start_m"] < a["end_m"] - _ROUNDING_M:
            raise SegmentError(f"sections {a['section_id']} and {b['section_id']} are out of order or repeated")
    if any(r["sources"] != rows[0]["sources"] for r in rows):
        raise SegmentError("sections come from different models, prompts, method or rules; merge one consensus at a time")
    ids = [r["section_id"] for r in rows]
    pictures = "\n".join(h for r in rows for h in r["image_sha256"])
    distresses = {item["id"]: _merge_distress(method, item["id"], bool(item.get("count")), rows) for item in method.asked}
    return {"start_m": rows[0]["start_m"], "end_m": rows[-1]["end_m"], "length_m": _length(rows), "section_ids": ids,
            "sources": rows[0]["sources"], "image_list_sha256": hashlib.sha256(pictures.encode()).hexdigest(),
            "state_lengths_m": {s: _length(r for r in rows if r["state"] == s) for s in (RATED, QUEUED, NOT_RATED)},
            "distresses": distresses, "vci": rating.vci(method, distresses),
            "is_index": rating.is_from_segment(method, {"section_ids": ids})}
