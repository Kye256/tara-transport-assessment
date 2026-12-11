"""The pilot: pick sections spread along the road, and compare rating runs with each other.

Nothing here knows what is right. Agreement between runs says whether ratings repeat, which is worth
knowing first: a rater that disagrees with itself cannot agree with an engineer. No reference survey
is read.
"""

from __future__ import annotations

import json
from itertools import combinations
from pathlib import Path
from typing import Any

NOTE = ("Agreement between runs shows whether ratings repeat, between runs of one model or between models. "
        "It does not show that any rating is right.")


def _is_true(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes")


def pick_sections(section_rows: list[dict], n: int) -> list[str]:
    """Up to ``n`` section ids spread evenly along the road, in chainage order.

    Candidates are sections that every pass in ``section_rows`` (section_frames.csv) covers and that
    no pass has thin. The first and last candidates are always taken when ``n`` is 2 or more. The
    same input gives the same sections.
    """
    if n < 1:
        return []
    passes = {r["pass_id"] for r in section_rows}
    covered: dict[str, set[str]] = {}
    index: dict[str, int] = {}
    thin: set[str] = set()
    for r in section_rows:
        sid = r["section_id"]
        covered.setdefault(sid, set()).add(r["pass_id"])
        index[sid] = int(r["section_index"])
        if _is_true(r["thin"]):
            thin.add(sid)
    good = sorted((s for s, seen in covered.items() if seen == passes and s not in thin), key=lambda s: index[s])
    if len(good) <= n:
        return good
    if n == 1:
        return [good[len(good) // 2]]
    return [good[round(i * (len(good) - 1) / (n - 1))] for i in range(n)]


def compare(rows_a: list[dict], rows_b: list[dict]) -> dict[str, Any]:
    """How far two sets of rating rows agree, over the pass sections both rated.

    ``status_agreement`` is the share of distress judgements (section x distress) with the same
    status. Over distresses both found present, ``degree_exact`` and ``degree_within_one`` are the
    shares with the same degree and with degrees at most one apart. A share with nothing to count
    is None.
    """
    def rated(rows: list[dict]) -> dict[tuple[str, str], dict]:
        return {(r["pass_id"], r["section_id"]): r for r in rows if r.get("status") == "rated"}

    a, b = rated(rows_a), rated(rows_b)
    both = sorted(set(a) & set(b))
    judgements = same = both_present = exact = within_one = 0
    for key in both:
        da, db = a[key]["distresses"], b[key]["distresses"]
        for distress in sorted(set(da) & set(db)):
            judgements += 1
            sa, sb = da[distress]["status"], db[distress]["status"]
            same += sa == sb
            if sa == sb == "present":
                both_present += 1
                gap = abs(int(da[distress]["degree"]) - int(db[distress]["degree"]))
                exact += gap == 0
                within_one += gap <= 1
    return {"sections_compared": len(both), "only_in_a": len(set(a) - set(b)), "only_in_b": len(set(b) - set(a)),
            "judgements": judgements, "status_agreement": same / judgements if judgements else None,
            "both_present": both_present,
            "degree_exact": exact / both_present if both_present else None,
            "degree_within_one": within_one / both_present if both_present else None}


def _read_run(base: Path, run_id: str) -> tuple[dict, list[dict]]:
    record = json.loads((base / run_id / "run.json").read_text(encoding="utf-8"))
    path = base / run_id / "ratings.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"run {run_id} has not been collected: {path} is missing")
    with open(path, encoding="utf-8") as f:
        return record, [json.loads(line) for line in f if line.strip()]


def report(out_dir: str | Path, run_ids: list[str]) -> dict[str, Any]:
    """Write ``ratings/pilot_report.json`` for collected runs and return it.

    Per run: model, requests, rated, failures by kind, cost, cost per request and the share of
    frames the rater reported not visible. Per pair of runs: ``compare``. Raises FileNotFoundError
    for a run that has not been collected.
    """
    base = Path(out_dir) / "ratings"
    loaded = {run_id: _read_run(base, run_id) for run_id in run_ids}
    runs = []
    for run_id, (record, rows) in loaded.items():
        rated = [r for r in rows if r["status"] == "rated"]
        failures: dict[str, int] = {}
        for r in rows:
            if r["status"] == "failed":
                failures[r["failure"]] = failures.get(r["failure"], 0) + 1
        cost = sum(r.get("cost_usd", 0.0) for r in rows)
        frames_seen = sum(sum(r["frames_by_visibility"].values()) for r in rated)
        not_visible = sum(r["frames_by_visibility"].get("not_visible", 0) for r in rated)
        runs.append({"run_id": run_id, "model": record["model"], "prompt_version": record["prompt_version"],
                     "method_version": record["method_version"], "requests": record["requests"],
                     "rated": len(rated), "failures": failures, "cost_usd": round(cost, 4),
                     "cost_ceiling_usd": record["cost_ceiling_usd"],
                     "cost_per_request_usd": round(cost / record["requests"], 4) if record["requests"] else None,
                     "frames_not_visible_share": not_visible / frames_seen if frames_seen else None})
    pairs = [{"a": a, "b": b, **compare(loaded[a][1], loaded[b][1])} for a, b in combinations(run_ids, 2)]
    out = {"runs": runs, "pairs": pairs, "note": NOTE}
    base.mkdir(parents=True, exist_ok=True)
    (base / "pilot_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out
