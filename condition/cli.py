"""Command line for the condition engine. Run ``python -m condition <stage> survey.yaml``."""

from __future__ import annotations

import argparse
import json
import sys

from dataclasses import replace

from condition import clock, contact, frames, ingest, reference, sync
from condition.manifest import Manifest, load_manifest
from video.gps_utils import parse_gpx_folder


def run_sync(m: Manifest, accept_unverified: bool = False) -> dict:
    """Measure each pass's camera clock against GPS speed and write sync.json.

    Raises SyncError after writing the file when a pass is unverified, unless a
    person has accepted that with ``accept_unverified``.
    """
    report = {"camera_utc_offset_hours": m.camera.utc_offset_hours, "passes": {}}
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        clips = ingest.pass_clips(p.clips_dir, m.camera.utc_offset_hours, tps)
        result = clock.estimate_offset(*clock.motion_series(clips), tps)
        result["accepted_unverified"] = bool(accept_unverified and result["status"] != "verified")
        report["passes"][p.id] = {"clock": result, "clips": sync.clips_report(clips)}
        print(f"[sync] {p.id}: {len(clips)} clips, {clips[0].width}x{clips[0].height}, clock {result['status']}, "
              f"offset_s {result['offset_s']}, correlation {result['correlation']}")
    m.out_dir.mkdir(parents=True, exist_ok=True)
    with open(m.out_dir / "sync.json", "w") as f:
        json.dump(report, f, indent=2)
    unverified = [pid for pid, r in report["passes"].items() if r["clock"]["status"] != "verified"]
    if unverified and not accept_unverified:
        reasons = " ".join(f"{pid}: {report['passes'][pid]['clock']['reason']}" for pid in unverified)
        raise sync.SyncError(
            f"sync: the camera clock could not be verified for {unverified}. {reasons} "
            f"Details are in {m.out_dir / 'sync.json'}. Check the clock by eye, then rerun with "
            "--accept-unverified-sync to go on with no offset applied to those passes."
        )
    return report


def clock_offset(m: Manifest, pass_id: str) -> float:
    """Seconds to add to a pass's clip times, read from sync.json. Never assumed.

    Raises SyncError when the sync stage has not produced a usable result for the pass.
    """
    path = m.out_dir / "sync.json"
    if not path.exists():
        raise sync.SyncError(f"frames: {path} is missing. Run the sync stage first.")
    with open(path) as f:
        result = json.load(f)["passes"].get(pass_id, {}).get("clock")
    if result is None:
        raise sync.SyncError(f"frames: {path} has no clock result for pass '{pass_id}'. Run the sync stage again.")
    if result["status"] == "verified":
        return float(result["offset_s"])
    if result.get("accepted_unverified"):
        return 0.0  # a person accepted the unverified clock; recorded in sync.json
    raise sync.SyncError(f"frames: the clock for pass '{pass_id}' is unverified in {path}. "
                         "Run the sync stage again, with --accept-unverified-sync if you have checked it by eye.")


def run_reference(m: Manifest) -> reference.Centreline:
    """Stage 2: reference centreline from the primary pass, cut into fixed sections."""
    line = reference.build_centreline(parse_gpx_folder(str(m.primary_pass.gpx)), m.origin_lat, m.origin_lon)
    m.out_dir.mkdir(parents=True, exist_ok=True)
    reference.save_centreline(line, m.out_dir / "centreline.json")
    gj = reference.sections_geojson(line, m.section_length_m)
    json.dump(gj, open(m.out_dir / "sections.geojson", "w"))
    print(f"[reference] {line.length_m / 1000:.2f} km, {len(gj['features'])} sections of {m.section_length_m:.0f} m")
    return line


def run_frames(m: Manifest) -> list[dict]:
    """Native frames and rating views for every pass, with each pass's measured clock offset applied."""
    line = reference.load_centreline(m.out_dir / "centreline.json")
    rows = []
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        offset = clock_offset(m, p.id)
        clips = [replace(c, start_utc=c.start_utc + offset)
                 for c in ingest.pass_clips(p.clips_dir, m.camera.utc_offset_hours, tps)]
        targets = frames.passing_times(line, tps, m.frame_spacing_m, m.section_length_m)
        rows += frames.extract_pass(p.id, clips, targets, m.camera.crop, m.out_dir, m.section_length_m, line, m.image_format)
    frames.write_frames_csv(rows, m.out_dir / "frames.csv")
    summary = frames.coverage_summary(rows, m.frame_spacing_m)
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
    ap = argparse.ArgumentParser(prog="python -m condition", description=__doc__,
                                 epilog="To inventory a survey folder and draft a manifest: "
                                        "python -m condition ingest --help")
    ap.add_argument("stage", choices=["sync", "reference", "frames", "sheets", "all"])
    ap.add_argument("manifest", help="path to survey.yaml")
    ap.add_argument("--accept-unverified-sync", action="store_true",
                    help="go on when the camera clock cannot be verified; recorded in sync.json, no offset applied")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        if a.stage in ("sync", "all"):
            run_sync(m, a.accept_unverified_sync)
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
