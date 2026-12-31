"""A rated survey as stages 3, 4 and 6 leave it, small enough to build in a test.

Rows are made by the real stage 5 arithmetic from answers in the stage 5 form, so a test says what a
rater answered and never writes a quantity by hand.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import yaml

from condition import frames, method as M, rating

METHOD = M.load_method()
ASKED = [d["id"] for d in METHOD.asked]
COUNTED = {d["id"] for d in METHOD.asked if d.get("count")}
PER_SECTION = 10
PASSES = ("out", "back")
AGREEMENT_FIELDS = ["pass_id", "section_index", "section_id", "status", "coverage", "direction", "lateral_m", "points"]


def sid(index: int) -> str:
    """A section id as stage 4 writes it, such as 1+200."""
    return f"{index * 100 // 1000}+{index * 100 % 1000:03d}"


def present(degree: int, n_frames: int, count: int | None = None, first: int = 1) -> dict:
    """An answer that saw a distress in ``n_frames`` frames from frame ``first`` on."""
    out = {"status": "present", "degree": degree, "frames": list(range(first, first + n_frames))}
    return out if count is None else {**out, "count": count}


def cannot_tell(reason: str = "wet road") -> dict:
    """An answer that could not judge a distress."""
    return {"status": "not_assessable", "reason": reason}


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def survey(root: Path, sections: int = 4, passes: tuple[str, ...] = PASSES, last_length_m: float = 100.0,
           usable: dict[tuple[str, int], int] | None = None, off_line: set[tuple[str, int]] = frozenset(),
           surface_type: str = "paved_asphalt", width_m: float | None = 7.0) -> Path:
    """Write survey.yaml and the prepared outputs. ``usable`` gives fewer good frames for a (pass, section).

    Returns the manifest path. The last section can be shorter than 100 m, as on a real road.
    """
    out = root / "out"
    out.mkdir(parents=True)
    usable = usable or {}
    rng = np.random.default_rng(3)
    rows, agreement = [], []
    for pass_id in passes:
        for s in range(sections):
            agreement.append({"pass_id": pass_id, "section_index": s, "section_id": sid(s),
                              "status": "off_line" if (pass_id, s) in off_line else "ok", "coverage": 1.0,
                              "direction": "increasing", "lateral_m": 1.0, "points": 12})
            good = usable.get((pass_id, s), PER_SECTION)
            for i in range(PER_SECTION):
                row = dict.fromkeys(frames.FIELDS, "")
                row.update(pass_id=pass_id, section_index=s, section_id=sid(s), target_chainage_m=s * 100 + 5 + 10 * i,
                           status="ok" if i < good else "no_gps", flags="", speed_kmh=30, direction="increasing",
                           view_path="", view_sha256="", view_width="", view_height="")
                if i < good:
                    rel = f"frames/{pass_id}/{sid(s).replace('+', '_')}/{i:02d}.jpg"
                    path = out / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(path), rng.integers(0, 255, (36, 64, 3), dtype=np.uint8))
                    row.update(view_path=rel, view_width=64, view_height=36,
                               view_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                rows.append(row)
    write_csv(out / "frames.csv", frames.FIELDS, rows)
    write_csv(out / "section_frames.csv", frames.SECTION_FIELDS, frames.section_summary(rows))
    write_csv(out / "pass_agreement.csv", AGREEMENT_FIELDS, agreement)
    features = []
    for s in range(sections):
        start, end = s * 100.0, s * 100.0 + (last_length_m if s == sections - 1 else 100.0)
        features.append({"type": "Feature",
                         "geometry": {"type": "LineString", "coordinates": [[32.0 + start / 1e5, 1.0], [32.0 + end / 1e5, 1.0]]},
                         "properties": {"section_index": s, "section_id": sid(s), "start_m": start, "end_m": end,
                                        "length_m": end - start}})
    (out / "sections.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    manifest = {"survey_id": "made-up", "road_name": "Test <road>", "surface_type": surface_type,
                "chainage_origin": {"lat": 1.0, "lon": 32.0}, "camera": {"utc_offset_hours": 3},
                "passes": [{"id": p, "clips_dir": "clips", "gpx": f"{p}.gpx", "primary": n == 0}
                           for n, p in enumerate(passes)], "out_dir": "out"}
    if width_m is not None:
        manifest["carriageway_width_m"] = width_m
    path = root / "survey.yaml"
    path.write_text(yaml.safe_dump(manifest))
    return path


def _frame_rows(out: Path) -> dict[tuple[str, int], list[dict]]:
    groups: dict[tuple[str, int], list[dict]] = {}
    with open(out / "frames.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            groups.setdefault((r["pass_id"], int(r["section_index"])), []).append(r)
    return groups


def rate(root: Path, run_id: str, answers: dict[tuple[str, int], dict] | None = None, model: str = "claude-opus-5-5",
         failed: dict[tuple[str, int], str] | None = None, skip: set[tuple[str, int]] = frozenset(),
         sections: list[int] | None = None, comment: str = "") -> Path:
    """Write ``ratings/<run_id>/`` as the rater does. Everything not in ``answers`` is absent.

    ``failed`` gives a (pass, section) a failed row; ``skip`` leaves it out of the run; ``sections``
    limits the run to those sections. Returns the ratings file.
    """
    out = root / "out"
    prov = {"method_id": METHOD.id, "method_version": METHOD.version, "method_sha256": METHOD.sha256}
    jobs, rows = [], []
    for (pass_id, s), group in _frame_rows(out).items():
        good = [r for r in group if r["status"] == "ok"]
        if not good or (pass_id, s) in skip or (sections is not None and s not in sections):
            continue
        shown = [{"view_path": r["view_path"], "view_sha256": r["view_sha256"], "width": 64, "height": 36,
                  "target_chainage_m": float(r["target_chainage_m"])} for r in good]
        job = {"custom_id": f"{pass_id}-{s}", "pass_id": pass_id, "section_index": s, "section_id": sid(s),
               "chainage_start_m": s * 100.0, "chainage_end_m": (s + 1) * 100.0, "spacing_m": 10.0,
               "targets": len(group), "frames": shown}
        jobs.append(job)
        common = {"run_id": run_id, "custom_id": job["custom_id"], "section_id": sid(s), "pass_id": pass_id,
                  "model": model, "prompt_version": "section_v2", "prompt_sha256": "p" * 64, **prov,
                  "image_sha256": [f["view_sha256"] for f in shown]}
        if (pass_id, s) in (failed or {}):
            rows.append({"status": "failed", "failure": failed[(pass_id, s)], "detail": "made up", "raw": None, **common})
            continue
        given = {d: {"status": "absent"} for d in ASKED}
        given.update((answers or {}).get((pass_id, s), {}))
        answer = {"frames": [{"frame": i + 1, "road_visible": "clear", "hidden_by": ""} for i in range(len(shown))],
                  "distresses": given, "comment": comment}
        meta = {"section_id": sid(s), "pass_id": pass_id, "chainage_start_m": s * 100.0, "chainage_end_m": (s + 1) * 100.0,
                "frame_chainages_m": [f["target_chainage_m"] for f in shown], "spacing_m": 10.0, "model": model,
                "prompt_version": "section_v2", "image_sha256": common["image_sha256"]}
        rows.append({**rating.section_rating(METHOD, answer, meta), "status": "rated", **common, "answer": answer})
    folder = out / "ratings" / run_id
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({
        "run_id": run_id, "model": model, "prompt_version": "section_v2", "prompt_sha256": "p" * 64, **prov,
        "requests": len(jobs), "executed": True, "jobs": jobs}))
    path = folder / "ratings.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def records(root: Path, name: str = "c1") -> dict[str, dict]:
    """The consensus records of ``name``, by section id."""
    text = (root / "out" / "consensus" / name / "consensus.jsonl").read_text(encoding="utf-8")
    return {r["section_id"]: r for r in map(json.loads, text.splitlines())}


def tree_hash(folder: Path) -> dict[str, str]:
    """SHA-256 of every file under a folder."""
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}
