"""Command line for the condition engine. Run ``python -m condition <stage> survey.yaml``."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace

from condition import clock, contact, frames, ingest, reference, sync
from condition.manifest import Manifest, load_manifest
from video.gps_utils import parse_gpx_folder


def corrected_clips(m: Manifest, p, trackpoints: list[dict]) -> list:
    """A pass's clips, with the manifest's clock correction (zero unless a person set one) added to their times."""
    return [replace(c, start_utc=c.start_utc + m.camera.clock_correction_s)
            for c in ingest.pass_clips(p.clips_dir, m.camera.utc_offset_hours, trackpoints)]


def run_sync(m: Manifest, accept_unconfirmed: bool = False) -> dict:
    """Check each pass's camera clock against its GPS track and write sync.json.

    Raises SyncError after writing the file when a pass disagrees, or when a
    pass is unconfirmed and a person has not accepted that.
    """
    report = {"camera_utc_offset_hours": m.camera.utc_offset_hours,
              "clock_correction_s": m.camera.clock_correction_s, "passes": {}}
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        clips = corrected_clips(m, p, tps)
        result = clock.check_clock(*clock.yaw_series(clips), tps)
        result["accepted_unconfirmed"] = bool(accept_unconfirmed and result["status"] == "unconfirmed")
        report["passes"][p.id] = {"clock": result, "clips": sync.clips_report(clips)}
        print(f"[sync] {p.id}: {len(clips)} clips, {clips[0].width}x{clips[0].height}, clock {result['status']}, "
              f"measured offset {result['measured_offset_s']} s, correlation {result['correlation']}")
    m.out_dir.mkdir(parents=True, exist_ok=True)
    with open(m.out_dir / "sync.json", "w") as f:
        json.dump(report, f, indent=2)
    clocks = {pid: r["clock"] for pid, r in report["passes"].items()}
    wrong = [pid for pid, c in clocks.items() if c["status"] == "disagrees"]
    open_ = [pid for pid, c in clocks.items() if c["status"] == "unconfirmed"]
    if wrong:
        raise sync.SyncError(f"sync: the camera clock disagrees with GPS for {wrong}. "
                             + " ".join(f"{pid}: {clocks[pid]['reason']}" for pid in wrong)
                             + f" Details are in {m.out_dir / 'sync.json'}.")
    if open_ and not accept_unconfirmed:
        raise sync.SyncError(f"sync: the camera clock could not be confirmed for {open_}. "
                             + " ".join(f"{pid}: {clocks[pid]['reason']}" for pid in open_)
                             + f" Details are in {m.out_dir / 'sync.json'}. Check the clock by eye, then rerun with "
                             "--accept-unconfirmed-clock to go on using the camera clock as it is.")
    return report


def require_clock(m: Manifest, pass_id: str) -> None:
    """Stop unless the sync stage confirmed this pass's clock, or a person accepted it unconfirmed."""
    path = m.out_dir / "sync.json"
    if not path.exists():
        raise sync.SyncError(f"frames: {path} is missing. Run the sync stage first.")
    with open(path) as f:
        report = json.load(f)
    result = report["passes"].get(pass_id, {}).get("clock")
    if result is None:
        raise sync.SyncError(f"frames: {path} has no clock result for pass '{pass_id}'. Run the sync stage again.")
    if report.get("clock_correction_s") != m.camera.clock_correction_s:
        raise sync.SyncError(f"frames: camera.clock_correction_s changed since {path} was written. Run the sync stage again.")
    if result["status"] != "confirmed" and not result.get("accepted_unconfirmed"):
        raise sync.SyncError(f"frames: the clock for pass '{pass_id}' is '{result['status']}' in {path}. "
                             "Run the sync stage again and follow its message.")


AGREEMENT_FIELDS = ["pass_id", "section_index", "section_id", "status", "coverage", "direction", "lateral_m", "points"]


def run_reference(m: Manifest) -> reference.Centreline:
    """Reference line from the primary pass, cut to the road's limits, with every pass checked against it."""
    line = reference.build_centreline(parse_gpx_folder(str(m.primary_pass.gpx)), m.origin_lat, m.origin_lon,
                                      m.end_lat, m.end_lon)
    m.out_dir.mkdir(parents=True, exist_ok=True)
    reference.save_centreline(line, m.out_dir / "centreline.json")
    gj = reference.sections_geojson(line, m.section_length_m)
    json.dump(gj, open(m.out_dir / "sections.geojson", "w"))
    report = {"primary_pass": m.primary_pass.id, "sections": len(gj["features"]),
              "section_length_m": m.section_length_m, **line.limits, "passes": {}}
    with open(m.out_dir / "pass_agreement.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=AGREEMENT_FIELDS)
        w.writeheader()
        for p in m.passes:
            rows = reference.pass_agreement(line, parse_gpx_folder(str(p.gpx)), m.section_length_m)
            for r in rows:
                w.writerow({"pass_id": p.id, **{k: ("" if v is None else v) for k, v in r.items()}})
            report["passes"][p.id] = {k: sum(r["status"] == k for r in rows) for k in ("ok", "off_line", "not_covered")}
    with open(m.out_dir / "reference.json", "w") as f:
        json.dump(report, f, indent=2)
    print(f"[reference] {line.length_m / 1000:.2f} km, {len(gj['features'])} sections of {m.section_length_m:.0f} m, "
          f"{line.limits['trimmed_before_start_m']:.0f} m of track before the start and "
          f"{line.limits['trimmed_after_end_m']:.0f} m after the end left out")
    if line.limits["end"] == "end of track":
        print("[reference] no road_end in the manifest: the road runs to the end of the primary track")
    for pid, c in report["passes"].items():
        print(f"[reference] {pid}: {c}")
    return line


def run_frames(m: Manifest) -> list[dict]:
    """Native frames and rating views for every pass, once its clock has been confirmed or accepted."""
    line = reference.load_centreline(m.out_dir / "centreline.json")
    rows = []
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        require_clock(m, p.id)
        clips = corrected_clips(m, p, tps)
        targets = frames.passing_times(line, tps, m.frame_spacing_m, m.section_length_m, m.camera.view_ahead_m or 0.0)
        rows += frames.extract_pass(p.id, clips, targets, m.camera.crop, m.out_dir, m.section_length_m, line, m.image_format)
    frames.flag_rows(rows)
    frames.write_frames_csv(rows, m.out_dir / "frames.csv")
    sections = frames.section_summary(rows)
    with open(m.out_dir / "section_frames.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=frames.SECTION_FIELDS)
        w.writeheader()
        w.writerows(sections)
    summary = frames.coverage_summary(rows, m.frame_spacing_m)
    for pid, p in summary.items():
        p["flagged"] = sum(r["flagged"] for r in sections if r["pass_id"] == pid)
        p["thin_sections"] = [r["section_id"] for r in sections if r["pass_id"] == pid and r["thin"]]
    for p in summary.values():
        p["view_ahead_m"] = m.camera.view_ahead_m
    if m.camera.view_ahead_m is None:
        print("[frames] camera.view_ahead_m is not set: frames are placed by where the vehicle was, "
              "not by the road they show. This is recorded in coverage.json.")
    json.dump(summary, open(m.out_dir / "coverage.json", "w"), indent=2)
    for pid, s in summary.items():
        print(f"[frames] {pid}: {s}")
    return rows


def run_sheets(m: Manifest) -> None:
    """Contact sheets from the extracted views."""
    print(f"[sheets] {contact.build_sheets(frames.read_frames_csv(m.out_dir / 'frames.csv'), m.out_dir)}")


def main(argv: list[str] | None = None) -> int:
    """Entry point. ``ingest`` takes a folder and GPX files; the other stages take a manifest."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "ingest":
        return ingest.main(argv[1:])
    if argv and argv[0] == "rate":
        from condition import rater
        return rater.main(argv[1:])
    if argv and argv[0] == "consensus":
        from condition import consensus
        return consensus.main(argv[1:])
    if argv and argv[0] == "review":
        from condition import review
        return review.main(argv[1:])
    if argv and argv[0] == "export":
        from condition import export
        return export.main(argv[1:])
    if argv and argv[0] == "store":
        from condition import store  # needs boto3; the other stages do not
        return store.main(argv[1:])
    ap = argparse.ArgumentParser(prog="python -m condition", description=__doc__,
                                 epilog="To inventory a survey folder and draft a manifest: "
                                        "python -m condition ingest --help. "
                                        "To send a survey to the store or fetch one: python -m condition store --help")
    ap.add_argument("stage", choices=["sync", "reference", "frames", "sheets", "all"])
    ap.add_argument("manifest", help="path to survey.yaml")
    ap.add_argument("--accept-unconfirmed-clock", action="store_true",
                    help="go on when the camera clock cannot be confirmed from the footage; recorded in sync.json")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        if a.stage in ("sync", "all"):
            run_sync(m, a.accept_unconfirmed_clock)
        if a.stage in ("reference", "all"):
            run_reference(m)
        if a.stage in ("frames", "all"):
            run_frames(m)
        if a.stage in ("sheets", "all"):
            run_sheets(m)
    except (sync.SyncError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
