"""Compare rating runs with each other. No engineer's data is involved."""

from __future__ import annotations


def pick_sections(section_rows: list[dict], n: int) -> list[str]:
    """Up to n sections spread evenly along the road, taken from those no pass has thin."""
    thin = {r["section_id"] for r in section_rows if str(r["thin"]).lower() in ("true", "1")}
    passes = {r["pass_id"] for r in section_rows}
    seen: dict[str, set] = {}
    index: dict[str, int] = {}
    for r in section_rows:
        seen.setdefault(r["section_id"], set()).add(r["pass_id"])
        index[r["section_id"]] = int(r["section_index"])
    good = sorted((s for s in seen if seen[s] == passes and s not in thin), key=index.get)
    if len(good) <= n:
        return good
    return [good[round(i * (len(good) - 1) / (n - 1))] for i in range(n)] if n > 1 else good[:1]


def compare(rows_a: list[dict], rows_b: list[dict], key: tuple[str, ...] = ("pass_id", "section_id")) -> dict:
    """How far two sets of ratings agree, over the sections both rated."""
    a = {tuple(r[k] for k in key): r for r in rows_a if r["status"] == "rated"}
    b = {tuple(r[k] for k in key): r for r in rows_b if r["status"] == "rated"}
    both = sorted(set(a) & set(b))
    judged = same_status = both_present = within_one = exact = 0
    for k in both:
        for d, ra in a[k]["distresses"].items():
            rb = b[k]["distresses"][d]
            judged += 1
            same_status += ra["status"] == rb["status"]
            if ra["status"] == rb["status"] == "present":
                both_present += 1
                exact += ra["degree"] == rb["degree"]
                within_one += abs(ra["degree"] - rb["degree"]) <= 1
    return {"sections_compared": len(both), "only_in_a": len(set(a) - set(b)), "only_in_b": len(set(b) - set(a)),
            "judgements": judged, "status_agreement": same_status / judged if judged else None,
            "both_present": both_present, "degree_exact": exact / both_present if both_present else None,
            "degree_within_one": within_one / both_present if both_present else None}


def report(out_dir, run_ids: list[str]) -> dict:
    """Read collected runs and write ratings/pilot_report.json: what each cost and how far each pair agrees."""
    import json
    from itertools import combinations
    from pathlib import Path

    base = Path(out_dir) / "ratings"
    runs, rows = [], {}
    for run_id in run_ids:
        record = json.loads((base / run_id / "run.json").read_text(encoding="utf-8"))
        path = base / run_id / "ratings.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"run {run_id} has not been collected")
        rows[run_id] = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        rated = [r for r in rows[run_id] if r["status"] == "rated"]
        cost = sum(r.get("cost_usd", 0.0) for r in rows[run_id])
        failures: dict[str, int] = {}
        for r in rows[run_id]:
            if r["status"] == "failed":
                failures[r["failure"]] = failures.get(r["failure"], 0) + 1
        runs.append({"run_id": run_id, "model": record["model"], "prompt_version": record["prompt_version"],
                     "requests": record["requests"], "rated": len(rated), "failures": failures,
                     "cost_usd": round(cost, 4), "cost_ceiling_usd": record["cost_ceiling_usd"],
                     "cost_per_request_usd": round(cost / len(rows[run_id]), 4) if rows[run_id] else None,
                     "frames_not_visible_share": (sum(r["frames_by_visibility"]["not_visible"] for r in rated)
                                                  / sum(r["frames"] for r in rated)) if rated else None})
    pairs = [{"a": a, "b": b, **compare(rows[a], rows[b])} for a, b in combinations(run_ids, 2)]
    out = {"runs": runs, "pairs": pairs,
           "note": "Agreement between runs says whether ratings repeat. It does not say they are right."}
    (base / "pilot_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out
