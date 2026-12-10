"""Command line for the condition engine. Run ``python -m condition <stage> survey.yaml``."""

from __future__ import annotations

import argparse
import json
import sys

from condition import contact, frames, ingest, reference, sync
from condition.manifest import Manifest, load_manifest
from video.gps_utils import parse_gpx_folder


def run_sync(m: Manifest, skip_stop_check: bool = False) -> dict:
    """Stage 1: probe clips, place them on the GPS clock, verify against stops."""
    report = {"camera_utc_offset_hours": m.camera.utc_offset_hours, "passes": {}}
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        clips = ingest.pass_clips(p.clips_dir, m.camera.utc_offset_hours, tps)
        check = {"status": "skipped"} if skip_stop_check else sync.stop_check(clips, tps)
        report["passes"][p.id] = {"stop_check": check, "clips": sync.clips_report(clips)}
        print(f"[sync] {p.id}: {len(clips)} clips, {clips[0].width}x{clips[0].height}, stop check {check}")
    m.out_dir.mkdir(parents=True, exist_ok=True)
    json.dump(report, open(m.out_dir / "sync.json", "w"), indent=2)
    failed = [pid for pid, r in report["passes"].items() if r["stop_check"]["status"] == "failed"]
    if failed:
        raise sync.SyncError(
            f"sync: stop check failed for {failed}; see residual_s in {m.out_dir / 'sync.json'}. "
            "Correct camera.utc_offset_hours or the clip times before extracting frames."
        )
    return report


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
    """Stages 3 and 4: native frames and rating views for every pass."""
    line = reference.load_centreline(m.out_dir / "centreline.json")
    rows = []
    for p in m.passes:
        tps = parse_gpx_folder(str(p.gpx))
        clips = ingest.pass_clips(p.clips_dir, m.camera.utc_offset_hours, tps)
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
    if argv and argv[0] == "store":
        from condition import store  # needs boto3; the other stages do not
        return store.main(argv[1:])
    ap = argparse.ArgumentParser(prog="python -m condition", description=__doc__,
                                 epilog="To inventory a survey folder and draft a manifest: "
                                        "python -m condition ingest --help. "
                                        "To send a survey to the store or fetch one: python -m condition store --help")
    ap.add_argument("stage", choices=["sync", "reference", "frames", "sheets", "all"])
    ap.add_argument("manifest", help="path to survey.yaml")
    ap.add_argument("--skip-stop-check", action="store_true",
                    help="skip the video/GPS stop check (recorded as 'skipped' in sync.json)")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        if a.stage in ("sync", "all"):
            run_sync(m, a.skip_stop_check)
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
