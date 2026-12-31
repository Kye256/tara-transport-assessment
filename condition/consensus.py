"""Several ratings of one section as one record with a stated confidence, and a queue for a person.

The rules are in ``consensus_rules.yaml``. Ratings are compared within one pass (one drive along the road),
because drives in opposite directions look at opposite lanes; each pass keeps its own value and the
section takes the worse one. Where ratings agree the shared rating is kept; one step apart
gives the more severe one at medium confidence; anything further, or anything missing, waits for a
person and has no value until then. What the pictures do not show is a gap: recorded, never called
absent, and nobody is asked. Rating files are only read. A person's decisions go to their own
file and are applied on top. Agreement says that ratings repeat, never that they are right.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any

import yaml

from condition import rating
from condition.manifest import Manifest
from condition.method import PRESENT_DEGREES, STATUSES, Method

DEFAULT_RULES = Path(__file__).with_name("consensus_rules.yaml")
SECTION_REASONS = ("failed_rating", "missing_rating", "thin_section", "off_line", "pass_not_covered")
DISTRESS_REASONS = ("too_few_ratings", "disagreement", "not_assessable")
ALWAYS_WITHHELD = ("too_few_ratings", "disagreement")  # without a value there is nothing to note them beside
QUEUED = "queued"
GAP = "not_assessable"
PERSON = "person"
LEVELS = ("high", "medium", PERSON, QUEUED)
NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")
PASSES_NOTE = ("Drives in opposite directions look at opposite lanes, so they can differ and both be right; "
               "each keeps its own value.")
NOTE = "Agreement shows that ratings repeat. It does not show that any rating is right."
VALUE_KEYS = ("degree", "extent", "affected_length_m", "assessed_length_m", "count")
CSV_FIELDS = ["section_id", "start_m", "end_m", "distress", "status", *VALUE_KEYS, "confidence", "reasons",
              "differs_by", "taken_from_run", "taken_from_pass", "gap_passes", "ratings", "decided_by", "decided_at"]
QUEUE_FIELDS = ["section_id", "start_m", "end_m", "distress", "passes", "reasons", "differs_by"]
PASS_FIELDS = ["section_id", "start_m", "end_m", "pass_id", "distress", "status", *VALUE_KEYS, "confidence", "reasons",
               "differs_by", "taken_from_run", "ratings", "decided_by", "decided_at"]
GAP_FIELDS = ["section_id", "start_m", "end_m", "pass_id", "distress", "reason", "decided_by", "decided_at"]


class ConsensusError(ValueError):
    """Ratings cannot be combined, or a decision cannot be recorded, as asked."""


# --- the rules -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Rules:
    """The loaded, checked rules file. Every record keeps its version and hash."""

    id: str
    version: str
    sha256: str
    min_ratings: int
    min_judged_share: float
    medium_max_steps: int
    withhold_section: tuple[str, ...]
    withhold_distress: tuple[str, ...]
    note: tuple[str, ...]


def load_rules(path: str | Path = DEFAULT_RULES) -> Rules:
    """Read and check a rules file. Raises ConsensusError naming the first fault."""
    raw = Path(path).read_bytes()
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ConsensusError(f"{path}: not a mapping")
    for key in ("id", "version", "min_ratings", "min_judged_share", "medium_max_steps", "reasons"):
        if key not in data:
            raise ConsensusError(f"{path}: {key} missing")
    for key, least in (("min_ratings", 2), ("medium_max_steps", 0)):
        if not isinstance(data[key], int) or isinstance(data[key], bool) or data[key] < least:
            raise ConsensusError(f"{path}: {key} must be a whole number of at least {least}, got {data[key]!r}")
    share = data["min_judged_share"]
    if not isinstance(share, (int, float)) or isinstance(share, bool) or not 0 <= share < 1:
        raise ConsensusError(f"{path}: min_judged_share must be a number of at least 0 and below 1, got {share!r}")
    groups = {}
    for key in ("withhold_section", "withhold_distress", "note"):
        if key not in data["reasons"]:
            raise ConsensusError(f"{path}: reasons.{key} missing")
        groups[key] = tuple(data["reasons"][key] or ())
    listed = Counter(reason for group in groups.values() for reason in group)
    for reason, times in listed.items():
        if reason not in SECTION_REASONS + DISTRESS_REASONS:
            raise ConsensusError(f"{path}: unknown reason {reason!r}")
        if times > 1:
            raise ConsensusError(f"{path}: reason {reason} is listed {times} times")
    for reason in SECTION_REASONS + DISTRESS_REASONS:
        if reason not in listed:
            raise ConsensusError(f"{path}: reason {reason} is in no list")
    for reason in ALWAYS_WITHHELD:
        if reason not in groups["withhold_distress"]:
            raise ConsensusError(f"{path}: {reason} must be in withhold_distress; it leaves no value to keep")
    for reason in groups["withhold_distress"]:
        if reason in SECTION_REASONS:
            raise ConsensusError(f"{path}: {reason} is about a whole section and cannot be in withhold_distress")
    return Rules(id=str(data["id"]), version=str(data["version"]), sha256=hashlib.sha256(raw).hexdigest(),
                 min_ratings=data["min_ratings"], min_judged_share=float(share), medium_max_steps=data["medium_max_steps"], **groups)


# --- one distress ----------------------------------------------------------------------------

def _outcome(r: dict[str, Any]) -> tuple:
    return r["status"], r["degree"], r["extent"]


def _differs_by(ratings: list[dict[str, Any]]) -> list[str]:
    """What two ratings that disagree differ by, for pairs that differ in that one respect only."""
    found = set()
    for a, b in combinations(ratings, 2):
        if _outcome(a) == _outcome(b):
            continue
        if a["pass_id"] == b["pass_id"]:
            if a["model"] != b["model"]:
                found.add("model")
            elif a["run_id"] != b["run_id"]:
                found.add("run")
        elif a["run_id"] == b["run_id"]:
            found.add("pass")
    return sorted(found)


def _steps(judged: list[dict[str, Any]]) -> int:
    """How far ratings lie apart: the wider of the degree spread and the extent spread."""
    degrees = [r["degree"] for r in judged]
    extents = [r["extent"] for r in judged if r["status"] == "present"]
    return max(max(degrees) - min(degrees), max(extents) - min(extents) if extents else 0)


def _severity(r: dict[str, Any]) -> tuple:
    share = r["affected_length_m"] / r["assessed_length_m"] if r["assessed_length_m"] else 0.0
    return r["degree"], r["extent"] or 0, share, r["count"] or 0, r["assessed_length_m"]


def combine(rules: Rules, ratings: list[dict[str, Any]]) -> dict[str, Any]:
    """One distress in one section from the ratings of it, which ``build`` gives one pass at a time.

    A rating is a stage 5 distress row with ``run_id``, ``pass_id``, ``model`` and
    ``assessed_length_m``. With no step between them the confidence is high, up to
    ``medium_max_steps`` it is medium, and the value is the most severe rating, whole, named in
    ``taken_from``. Where too few could judge it and none of them found it, the status is ``not_assessable``
    with the raters' reasons. Otherwise the status is ``queued``. Neither has a value. The order of the
    ratings does not change the value.
    """
    judged = [r for r in ratings if r["status"] != "not_assessable"]
    reasons = []
    if len(judged) < len(ratings):
        reasons.append("not_assessable")
    enough = len(judged) >= rules.min_ratings and len(judged) > rules.min_judged_share * len(ratings)
    found = any(r["status"] == "present" for r in judged)
    gap = not enough and not found and reasons and "not_assessable" in rules.note
    if not enough and not gap:
        reasons.append("too_few_ratings")
    steps = _steps(judged) if judged else 0
    if steps > rules.medium_max_steps:
        reasons.append("disagreement")
    out = {"status": QUEUED, **dict.fromkeys(VALUE_KEYS), "at_m": [], "reason": None, "confidence": None,
           "reasons": reasons, "taken_from": None, "differs_by": _differs_by(ratings), "ratings": list(ratings)}
    if any(reason in rules.withhold_distress for reason in reasons):
        return out
    if gap:
        said = dict.fromkeys(r["reason"] for r in ratings if r["status"] == GAP and r["reason"])
        return {**out, "status": GAP, "reason": "; ".join(said)}
    # Most severe first; the run and pass ids only settle exact ties, so the choice is repeatable.
    ordered = sorted(judged, key=lambda r: (r["run_id"], r["pass_id"]))
    worst = max(ordered, key=_severity)
    out.update({key: worst[key] for key in ("status", *VALUE_KEYS, "at_m")},
               confidence="high" if steps == 0 else "medium",
               taken_from={"run_id": worst["run_id"], "pass_id": worst["pass_id"]})
    return out


# --- reading what earlier stages wrote -------------------------------------------------------

def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise ConsensusError(f"{path.name} is missing from {path.parent}; run the earlier stages first")
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _check_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise ConsensusError(f"name {name!r}: use letters, digits, - and _ only")
    return name


def folder(out_dir: str | Path, name: str) -> Path:
    """Where the consensus called ``name`` lives."""
    return Path(out_dir) / "consensus" / _check_name(name)


def read_run(out_dir: str | Path, run_id: str, method: Method) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A collected run's record and rows. Raises ConsensusError when it cannot be combined."""
    base = Path(out_dir) / "ratings" / _check_name(run_id)
    if not (base / "run.json").exists():
        raise ConsensusError(f"there is no run {run_id} in {base.parent}")
    if not (base / "ratings.jsonl").exists():
        raise ConsensusError(f"run {run_id} has not been collected: {base / 'ratings.jsonl'} is missing")
    record = json.loads((base / "run.json").read_text(encoding="utf-8"))
    rows = _read_jsonl(base / "ratings.jsonl")
    if any(r["method_sha256"] != method.sha256 for r in rows):
        raise ConsensusError(f"run {run_id} was rated with another method file than the present one ({method.version})")
    return record, rows


@dataclass(frozen=True)
class _Survey:
    """What the combining needs from the prepared outputs."""

    sections: list[dict[str, Any]]                      # properties of sections.geojson, in road order
    frames: dict[tuple[str, str], dict[str, str]]       # section_frames.csv by pass and section id
    off_line: frozenset[tuple[str, str]]


def _load_survey(out_dir: Path) -> _Survey:
    path = out_dir / "sections.geojson"
    if not path.exists():
        raise ConsensusError(f"sections.geojson is missing from {out_dir}; run the reference stage first")
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    sections = sorted((f["properties"] for f in features), key=lambda p: p["section_index"])
    frames = {(r["pass_id"], r["section_id"]): r for r in _read_csv(out_dir / "section_frames.csv")}
    off = frozenset((r["pass_id"], r["section_id"]) for r in _read_csv(out_dir / "pass_agreement.csv")
                    if r["status"] == "off_line")
    return _Survey(sections, frames, off)


def _check_pictures(out_dir: Path, runs: dict[str, list[dict[str, Any]]], survey: _Survey) -> None:
    """Refuse runs that saw different pictures of a place, or pictures the present outputs do not have."""
    current: dict[tuple[str, str], set[str]] = {}
    for r in _read_csv(out_dir / "frames.csv"):
        if r["view_sha256"]:
            current.setdefault((r["pass_id"], r["section_id"]), set()).add(r["view_sha256"])
    known = {p["section_id"] for p in survey.sections}
    first: dict[tuple[str, str], tuple[str, list[str]]] = {}
    for run_id, rows in runs.items():
        for r in rows:
            key = (r["pass_id"], r["section_id"])
            if r["section_id"] not in known:
                raise ConsensusError(f"run {run_id} rated section {r['section_id']}, which sections.geojson does not have")
            if not set(r["image_sha256"]) <= current.get(key, set()):
                raise ConsensusError(f"run {run_id} rated frames of {key[0]} {key[1]} that are not in frames.csv; "
                                     "the frames were cut again since, so its chainage may not match")
            other, hashes = first.setdefault(key, (run_id, r["image_sha256"]))
            if hashes != r["image_sha256"]:
                raise ConsensusError(f"runs {other} and {run_id} saw different frames of {key[0]} {key[1]}")


# --- one section -----------------------------------------------------------------------------

def _section_reasons(section_id: str, rows: dict[tuple[str, str], dict[str, Any]], run_ids: list[str],
                     pass_ids: list[str], survey: _Survey) -> list[dict[str, Any]]:
    """What is wrong with the ratings of a section as a whole. ``rows`` is keyed by run and pass."""
    found = []

    def add(reason: str, pass_id: str, detail: str, run_id: str | None = None) -> None:
        found.append({"reason": reason, "run_id": run_id, "pass_id": pass_id, "detail": detail})

    for pass_id in pass_ids:
        frames = survey.frames.get((pass_id, section_id))
        if frames is None or int(frames["usable"]) == 0:
            add("pass_not_covered", pass_id, frames["causes"] if frames else "no frames")
            continue
        if frames["thin"] == "True":
            add("thin_section", pass_id, f"{frames['usable']} of {frames['targets']} frames usable")
        if (pass_id, section_id) in survey.off_line:
            add("off_line", pass_id, "GPS sits off the reference line")
        for run_id in run_ids:
            row = rows.get((run_id, pass_id))
            if row is None:
                add("missing_rating", pass_id, "not rated in this run", run_id)
            elif row["status"] != "rated":
                add("failed_rating", pass_id, row["failure"], run_id)
    return found


def _as_rating(row: dict[str, Any], did: str, length_m: float, method: Method) -> dict[str, Any]:
    """One rater's word on one distress, held to the section's true length."""
    d = row["distresses"][did]
    assessed = min(float(row["assessed_length_m"]), length_m)
    affected, extent = d["affected_length_m"], d["extent"]
    if d["status"] == "present":
        affected = min(float(affected), assessed)
        extent = rating.extent_code(method, 100.0 * affected / assessed)
    return {"run_id": row["run_id"], "pass_id": row["pass_id"], "model": row["model"], "status": d["status"],
            "degree": d["degree"], "extent": extent, "affected_length_m": affected, "assessed_length_m": assessed,
            "count": d["count"], "at_m": d["at_m"], "reason": d["reason"]}


def _apply_decision(method: Method, distress: dict[str, Any], decision: dict[str, Any], pass_id: str) -> None:
    """Put a person's decision in place of the value. The ratings and the reasons for asking stay."""
    assessed = (decision["assessed_length_m"] or {}).get(pass_id)
    distress.update({key: decision[key] for key in ("status", "degree", "affected_length_m", "count", "reason")},
                    assessed_length_m=assessed,
                    extent=rating.extent_code(method, 100.0 * decision["affected_length_m"] / assessed)
                    if decision["status"] == "present" else None,
                    at_m=[], taken_from=None, confidence=PERSON,
                    decision={key: decision[key] for key in ("by", "time_utc", "note")})


def _latest(decisions: list[dict[str, Any]], pass_id: str, waited: bool) -> dict[str, Any] | None:
    """The last decision for a pass. One that names no pass is only for passes without an agreed value."""
    for d in reversed(decisions):
        named = d.get("pass_id")
        if named == pass_id or (named is None and waited):
            return d
    return None


def _across(passes: dict[str, dict[str, Any]], ratings: list[dict[str, Any]]) -> dict[str, Any]:
    """The section's word on a distress from what each pass says: the worse pass, whole, or nothing while one waits."""
    reasons = list(dict.fromkeys(r for p in passes.values() for r in p["reasons"]))
    judged = [passes[key] for key in sorted(passes) if passes[key]["status"] in ("present", "absent")]
    out = {"status": QUEUED, **dict.fromkeys(VALUE_KEYS), "at_m": [], "reason": None, "confidence": None, "reasons": reasons,
           "taken_from": None, "differs_by": _differs_by(ratings), "ratings": ratings,
           "passes_differ": len({_outcome(p) for p in judged}) > 1,
           "gap_passes": [key for key, p in passes.items() if p["status"] == GAP], "passes": passes}
    if any(p["status"] == QUEUED for p in passes.values()):
        return out
    worst = max(judged, key=_severity) if judged else next(iter(passes.values()))
    out.update({key: worst[key] for key in ("status", *VALUE_KEYS, "at_m", "reason", "taken_from")},
               confidence=_level(passes.values()))
    if "decision" in worst:
        out["decision"] = worst["decision"]
    return out


def _level(distresses: Iterable[dict[str, Any]]) -> str | None:
    """The confidence of several values together: anything queued, else anything a person decided, else the lowest.

    Gaps have no confidence and are left out. None when there is nothing else.
    """
    levels = {QUEUED if d["status"] == QUEUED else d["confidence"] for d in distresses}
    return next((level for level in (QUEUED, PERSON, "medium", "high") if level in levels), None)


def _section_record(method: Method, rules: Rules, section: dict[str, Any], rows: dict[tuple[str, str], dict[str, Any]],
                    run_ids: list[str], pass_ids: list[str], survey: _Survey,
                    decisions: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """The consensus record of one section, before provenance shared by all sections."""
    reasons = _section_reasons(section["section_id"], rows, run_ids, pass_ids, survey)
    withheld = {r["pass_id"] for r in reasons if r["reason"] in rules.withhold_section}
    uncovered = {r["pass_id"] for r in reasons if r["reason"] == "pass_not_covered"}
    rated = [rows[key] for key in sorted(rows) if rows[key]["status"] == "rated"]
    distresses = {}
    for item in method.asked:
        did = item["id"]
        ratings = [_as_rating(r, did, float(section["length_m"]), method) for r in rated]
        passes = {}
        for pass_id in pass_ids:
            if pass_id in uncovered:
                continue
            d = combine(rules, [r for r in ratings if r["pass_id"] == pass_id])
            if pass_id in withheld:
                d.update(status=QUEUED, **dict.fromkeys(VALUE_KEYS), at_m=[], confidence=None, reason=None,
                         taken_from=None)
            d["waited"] = d["status"] == QUEUED  # stays true once a person has decided
            decision = _latest(decisions.get(did, []), pass_id, d["waited"])
            if decision:
                _apply_decision(method, d, decision, pass_id)
            passes[pass_id] = d
        distresses[did] = _across(passes, ratings)
    pictures = {r["pass_id"]: r["image_sha256"] for r in rows.values()}
    return {"section_id": section["section_id"], "section_index": section["section_index"],
            "start_m": float(section["start_m"]), "end_m": float(section["end_m"]), "length_m": float(section["length_m"]),
            "confidence": _level(distresses.values()),
            "queued": [did for did, d in distresses.items() if d["status"] == QUEUED],
            "section_reasons": reasons, "distresses": distresses,
            "comments": [{"run_id": r["run_id"], "pass_id": r["pass_id"], "comment": r["comment"]}
                         for r in rated if r.get("comment")],
            "image_sha256": [h for pass_id in sorted(pictures) for h in pictures[pass_id]],
            "pass_image_sha256": {pass_id: pictures[pass_id] for pass_id in sorted(pictures)}}


# --- the whole consensus ---------------------------------------------------------------------

def _was_found(d: dict[str, Any]) -> bool:
    return any(r["status"] == "present" for r in d["ratings"])


def _why(record: dict[str, Any], did: str, rules: Rules) -> list[str]:
    """Every reason that holds a distress up: those of the section, then its own."""
    of_section = [r["reason"] for r in record["section_reasons"] if r["reason"] in rules.withhold_section]
    own = [r for r in record["distresses"][did]["reasons"] if r in rules.withhold_distress]
    return list(dict.fromkeys(of_section + own))


def _summarise(records: list[dict[str, Any]], survey: _Survey, rules: Rules, head: dict[str, Any]) -> dict[str, Any]:
    levels = Counter(r["confidence"] for r in records)
    rated = {r["section_id"] for r in records}
    not_rated = [s["section_id"] for s in survey.sections if s["section_id"] not in rated]
    found = Counter(QUEUED if d["status"] == QUEUED else d["confidence"]
                    for r in records for d in r["distresses"].values() if _was_found(d))
    waiting = [_why(r, did, rules) for r in records for did in r["queued"]]
    gaps = Counter(did for r in records for did, d in r["distresses"].items() for _ in d["gap_passes"])
    return {**head,
            "sections": {"on_road": len(survey.sections), "rated": len(records), "not_rated": len(not_rated),
                         **{level: levels[level] for level in LEVELS}},
            "found": {"judgements": sum(found.values()), **{level: found[level] for level in LEVELS}},
            "passes_differ": sum(d["passes_differ"] for r in records for d in r["distresses"].values()),
            "queue_length": len(waiting),
            "queue_reasons": dict(sorted(Counter(reason for reasons in waiting for reason in reasons).items())),
            "gaps": {"judgements": sum(gaps.values()),
                     "sections": sum(any(d["gap_passes"] for d in r["distresses"].values()) for r in records),
                     "sections_all": sum(all(d["status"] == GAP for d in r["distresses"].values()) for r in records),
                     "by_distress": dict(gaps.most_common())},
            "not_rated": not_rated, "note": NOTE}


def _cell(value: Any) -> Any:
    return "" if value is None else value


def _csv_rows(record: dict[str, Any], rules: Rules) -> list[dict[str, Any]]:
    out = []
    for did, d in record["distresses"].items():
        source, decision = d["taken_from"] or {}, d.get("decision") or {}
        out.append({"section_id": record["section_id"], "start_m": record["start_m"], "end_m": record["end_m"],
                    "distress": did, "status": d["status"], **{key: _cell(d[key]) for key in VALUE_KEYS},
                    "passes": ";".join(p for p, v in d["passes"].items() if v["status"] == QUEUED),
                    "confidence": _cell(d["confidence"]),
                    "reasons": ";".join(dict.fromkeys(_why(record, did, rules) + d["reasons"])),
                    "differs_by": ";".join(d["differs_by"]), "taken_from_run": source.get("run_id", ""),
                    "taken_from_pass": source.get("pass_id", ""), "gap_passes": ";".join(d["gap_passes"]), "ratings": len(d["ratings"]),
                    "decided_by": decision.get("by", ""), "decided_at": decision.get("time_utc", "")})
    return out


def _pass_rows(record: dict[str, Any], rules: Rules) -> list[dict[str, Any]]:
    """What each pass says of each distress, one row each."""
    out = []
    for did, distress in record["distresses"].items():
        for pass_id, d in distress["passes"].items():
            decision = d.get("decision") or {}
            of_pass = [r["reason"] for r in record["section_reasons"]
                       if r["pass_id"] == pass_id and r["reason"] in rules.withhold_section]
            out.append({"section_id": record["section_id"], "start_m": record["start_m"], "end_m": record["end_m"],
                        "pass_id": pass_id, "distress": did, "status": d["status"],
                        **{key: _cell(d[key]) for key in VALUE_KEYS}, "confidence": _cell(d["confidence"]),
                        "reasons": ";".join(dict.fromkeys(of_pass + d["reasons"])), "differs_by": ";".join(d["differs_by"]),
                        "taken_from_run": (d["taken_from"] or {}).get("run_id", ""), "ratings": len(d["ratings"]),
                        "decided_by": decision.get("by", ""), "decided_at": decision.get("time_utc", "")})
    return out


def _gap_rows(record: dict[str, Any]) -> list[dict[str, Any]]:
    """What could not be judged, by which pass, and the reason given."""
    out = []
    for did, distress in record["distresses"].items():
        for pass_id in distress["gap_passes"]:
            d = distress["passes"][pass_id]
            decision = d.get("decision") or {}
            out.append({"section_id": record["section_id"], "start_m": record["start_m"], "end_m": record["end_m"],
                        "pass_id": pass_id, "distress": did, "reason": d["reason"], "decided_by": decision.get("by", ""),
                        "decided_at": decision.get("time_utc", "")})
    return out


def _write_csv(path: Path, fields: list[str], rows: list[dict[str, Any]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _by_place(rows: list[dict[str, Any]]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Decisions of each section and distress, in the order they were made."""
    found: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for d in rows:
        found.setdefault(d["section_id"], {}).setdefault(d["distress"], []).append(d)
    return found


def _build(source: Path, target: Path, method: Method, rules: Rules, run_ids: list[str], pass_ids: list[str],
           name: str, new_decisions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Combine and write. New decisions are appended only once everything else is known to hold."""
    if len(run_ids) < 2:
        raise ConsensusError("a consensus needs at least two runs; one alone has nothing to agree with")
    if len(set(run_ids)) != len(run_ids):
        raise ConsensusError(f"a run is given twice: {run_ids}")
    loaded = {run_id: read_run(source, run_id, method) for run_id in run_ids}
    survey = _load_survey(source)
    _check_pictures(source, {run_id: rows for run_id, (_, rows) in loaded.items()}, survey)
    runs = [{"run_id": run_id, **{key: record[key] for key in ("model", "prompt_version", "prompt_sha256")}}
            for run_id, (record, _) in loaded.items()]
    provenance = {"runs": runs, "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
                  "rules_id": rules.id, "rules_version": rules.version, "rules_sha256": rules.sha256}
    head = {"name": name, "passes": pass_ids, **provenance}
    summary_path = target / "summary.json"
    if summary_path.exists():
        old = json.loads(summary_path.read_text(encoding="utf-8"))
        if any(old[key] != value for key, value in head.items()):
            raise ConsensusError(f"{name} was made from other runs, passes, method or rules; choose another name")

    by_section: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    for run_id, (_, rows) in loaded.items():
        for r in rows:
            by_section.setdefault(r["section_id"], {})[(run_id, r["pass_id"])] = r
    decided = target / "decisions.jsonl"
    decisions = _by_place((_read_jsonl(decided) if decided.exists() else []) + (new_decisions or []))
    records = [{**_section_record(method, rules, s, by_section[s["section_id"]], run_ids, pass_ids, survey,
                                  decisions.get(s["section_id"], {})), **provenance}
               for s in survey.sections if s["section_id"] in by_section]
    summary = _summarise(records, survey, rules, head)

    target.mkdir(parents=True, exist_ok=True)
    if new_decisions:
        with open(decided, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(d) + "\n" for d in new_decisions))
    (target / "consensus.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    rows_out = [row for r in records for row in _csv_rows(r, rules)]
    _write_csv(target / "consensus.csv", CSV_FIELDS, [{key: row[key] for key in CSV_FIELDS} for row in rows_out])
    _write_csv(target / "passes.csv", PASS_FIELDS, [row for r in records for row in _pass_rows(r, rules)])
    _write_csv(target / "gaps.csv", GAP_FIELDS, [row for r in records for row in _gap_rows(r)])
    _write_csv(target / "queue.csv", QUEUE_FIELDS,
               [{key: row[key] for key in QUEUE_FIELDS} for row in rows_out if row["status"] == QUEUED])
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def build(manifest: Manifest, method: Method, rules: Rules, run_ids: list[str], name: str,
          out_dir: str | Path | None = None) -> dict[str, Any]:
    """Combine collected runs into ``consensus/<name>/`` (or ``out_dir``) and return the summary.

    Writes ``consensus.jsonl``, ``consensus.csv``, ``passes.csv``, ``gaps.csv``, ``queue.csv`` and
    ``summary.json``; the ratings are only read. Decisions already recorded under this name are applied. Raises ConsensusError,
    writing nothing, when the runs cannot be combined (see the stage 9 brief).
    """
    target = folder(manifest.out_dir, name)
    return _build(manifest.out_dir, Path(out_dir) if out_dir is not None else target, method, rules, list(run_ids),
                  [p.id for p in manifest.passes], name)


def load(out_dir: str | Path, name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The summary and records of a consensus already built."""
    base = folder(out_dir, name)
    if not (base / "summary.json").exists():
        raise ConsensusError(f"there is no consensus {name} in {base.parent}; build it first")
    records = _read_jsonl(base / "consensus.jsonl")
    if any("pass_image_sha256" not in r for r in records):
        raise ConsensusError(f"{name} was made before each pass kept its own value; build it again under another name")
    if any("gap_passes" not in d for r in records for d in r["distresses"].values()):
        raise ConsensusError(f"{name} was made before gaps were recorded; build it again under another name")
    return json.loads((base / "summary.json").read_text(encoding="utf-8")), records


# --- a person's decisions --------------------------------------------------------------------

def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ConsensusError(f"{what} must be a number of metres above 0, got {value!r}")
    return float(value)


def _whole(value: Any, what: str, allowed: str, least: int, most: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least or (most is not None and value > most):
        raise ConsensusError(f"{what} must be {allowed}, got {value!r}")
    return value


def _decided_for(record: dict[str, Any], distress: str, pass_id: str | None) -> list[str]:
    """The passes a decision is for. Raises ConsensusError for a pass that did not see the section."""
    passes = record["distresses"][distress]["passes"]
    if pass_id is not None:
        if pass_id not in passes:
            raise ConsensusError(f"{distress}: pass {pass_id} has no usable frames in {record['section_id']}; "
                                 f"there is {', '.join(passes)}")
        return [pass_id]
    return [p for p, d in passes.items() if d["waited"]]


def check_decision(method: Method, record: dict[str, Any], distress: str, decision: dict[str, Any],
                   pass_id: str | None = None) -> dict[str, Any]:
    """A decision with every field in place, or ConsensusError saying what does not hold together.

    Without ``pass_id`` it is for every pass of the distress that has no agreed value. In the result
    ``assessed_length_m`` is by pass, because two passes need not have seen the same length.
    """
    item = next((i for i in method.asked if i["id"] == distress), None)
    if item is None:
        raise ConsensusError(f"{distress} is not a distress that can be decided from dashcam pictures")
    of_passes = _decided_for(record, distress, pass_id)
    known = {"status", "degree", "affected_length_m", "assessed_length_m", "count", "reason", "note"}
    extra = sorted(set(decision) - known)
    if extra:
        raise ConsensusError(f"{distress}: unknown fields {extra}")
    status = decision.get("status")
    if status not in STATUSES:
        raise ConsensusError(f"{distress}: status must be one of {STATUSES}, got {status!r}")
    out = {"status": status, "degree": None, "affected_length_m": None, "assessed_length_m": None, "count": None,
           "reason": None, "note": str(decision.get("note") or "").strip()}
    given = [key for key in ("degree", "affected_length_m", "count") if decision.get(key) is not None]
    if status != "present" and given:
        raise ConsensusError(f"{distress}: {status} cannot carry {', '.join(given)}")
    if status == "not_assessable":
        out["reason"] = str(decision.get("reason") or "").strip()
        if not out["reason"]:
            raise ConsensusError(f"{distress}: not_assessable needs a reason")
        return out
    given_m = decision.get("assessed_length_m")
    if given_m is not None:
        given_m = _number(given_m, f"{distress}: assessed_length_m")
        if given_m > record["length_m"]:
            raise ConsensusError(f"{distress}: assessed_length_m {given_m} is longer than the section ({record['length_m']} m)")
    assessed = {}
    for p in of_passes or record["distresses"][distress]["passes"]:
        seen = [r["assessed_length_m"] for d in record["distresses"].values() for r in d["ratings"] if r["pass_id"] == p]
        assessed[p] = given_m if given_m is not None else max(seen, default=0.0)
        if not assessed[p]:
            raise ConsensusError(f"{distress}: no rating says how much road pass {p} saw here; give assessed_length_m")
    out["assessed_length_m"] = assessed
    counted = bool(item.get("count"))
    if status == "absent":
        out.update(degree=0, affected_length_m=0.0, count=0 if counted else None)
        return out
    out["degree"] = _whole(decision.get("degree"), f"{distress}: degree", "1 to 5", PRESENT_DEGREES[0], PRESENT_DEGREES[-1])
    out["affected_length_m"] = _number(decision.get("affected_length_m"), f"{distress}: affected length")
    for p, metres in assessed.items():
        if out["affected_length_m"] > metres:
            raise ConsensusError(f"{distress}: affected length {out['affected_length_m']} m is more than pass {p} saw ({metres} m)")
    if counted:
        out["count"] = _whole(decision.get("count"), f"{distress}: count", "a whole number of at least 1", 1)
    elif decision.get("count") is not None:
        raise ConsensusError(f"{distress}: no count is asked for this distress")
    return out


def record_decisions(out_dir: str | Path, method: Method, name: str, section_id: str,
                     decisions: dict[str | tuple[str, str | None], dict[str, Any]], by: str, now: datetime | None = None) -> dict[str, Any]:
    """Record a person's decisions on one section, all or none, and rebuild. Returns the new summary.

    They are appended to ``consensus/<name>/decisions.jsonl``; nothing there is ever rewritten and
    no rating file is touched. A key is a distress, or a distress and a pass; without a pass the decision is
    for each pass that has no agreed value. The latest decision for a pass is the one that counts.
    """
    who = by.strip()
    if not who:
        raise ConsensusError("a decision needs the name of the person who made it")
    summary, records = load(out_dir, name)
    record = next((r for r in records if r["section_id"] == section_id), None)
    if record is None:
        raise ConsensusError(f"section {section_id} is not in consensus {name}")
    rules = load_rules()
    if rules.sha256 != summary["rules_sha256"] or method.sha256 != summary["method_sha256"]:
        raise ConsensusError(f"the rules or the method file changed since {name} was built; build it under another name")
    when = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    checked = [{"time_utc": when, "by": who, "section_id": section_id, "distress": did, "pass_id": pass_id,
                **check_decision(method, record, did, given, pass_id), "saw_model_output": True}
               for (did, pass_id), given in ((key if isinstance(key, tuple) else (key, None), given)
                                             for key, given in decisions.items())]
    for d in checked:
        if not _decided_for(record, d["distress"], d["pass_id"]):
            raise ConsensusError(f"{d['distress']}: nothing waits in {section_id}; name the pass to replace an agreed value")
    return _build(Path(out_dir), folder(out_dir, name), method, rules, [r["run_id"] for r in summary["runs"]],
                  summary["passes"], name, checked)


def record_decision(out_dir: str | Path, method: Method, name: str, section_id: str, distress: str,
                    decision: dict[str, Any], by: str, now: datetime | None = None,
                    pass_id: str | None = None) -> dict[str, Any]:
    """Record one decision. See ``record_decisions``."""
    return record_decisions(out_dir, method, name, section_id, {(distress, pass_id): decision}, by, now)


# --- command line ----------------------------------------------------------------------------

def _shares(counts: dict[str, int], total: int) -> str:
    if not total:
        return "none"
    return ", ".join(f"{level} {counts[level]} ({100 * counts[level] / total:.0f}%)" for level in LEVELS)


def describe(summary: dict[str, Any]) -> str:
    """The summary as printed: confidence shares, the queue, why it waits, and what agreement means."""
    s, found, gaps = summary["sections"], summary["found"], summary["gaps"]
    most = ", ".join(f"{did} {n}" for did, n in list(gaps["by_distress"].items())[:5]) or "none"
    nothing = f"; in {gaps['sections_all']} of them nothing at all" if gaps["sections_all"] else ""
    why = ", ".join(f"{k} {v}" for k, v in summary["queue_reasons"].items()) or "nothing waits"
    runs = ", ".join(f"{r['run_id']} ({r['model']})" for r in summary["runs"])
    return "\n".join([
        f"[consensus] {summary['name']}: {runs}",
        f"[consensus] sections rated: {s['rated']} of {s['on_road']} on the road. By confidence: {_shares(s, s['rated'])}",
        f"[consensus] judgements where a rating found something: {found['judgements']}. By confidence: "
        f"{_shares(found, found['judgements'])}",
        f"[consensus] queue: {summary['queue_length']} judgements in {s[QUEUED]} sections wait for a person ({why})",
        f"[consensus] gaps: {gaps['judgements']} judgements of one drive in {gaps['sections']} sections could not be judged from the "
        f"pictures{nothing}. They are listed in gaps.csv and nobody is asked about them. Most: {most}",
        f"[consensus] the drives settled on different values for {summary['passes_differ']} judgements. {PASSES_NOTE}",
        f"[consensus] {summary['note']}"])


def main(argv: list[str]) -> int:
    """``python -m condition consensus MANIFEST --runs a,b --name N``."""
    import argparse
    import sys

    from condition.manifest import load_manifest
    from condition.method import load_method

    ap = argparse.ArgumentParser(prog="python -m condition consensus",
                                 description="Combine collected rating runs into one record per section, with a queue.")
    ap.add_argument("manifest")
    ap.add_argument("--runs", required=True, help="collected run ids, comma separated; at least two")
    ap.add_argument("--name", required=True, help="names consensus/<name>/; letters, digits, - and _")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        print(describe(build(m, load_method(), load_rules(), [r.strip() for r in a.runs.split(",") if r.strip()], a.name)))
    except (ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
