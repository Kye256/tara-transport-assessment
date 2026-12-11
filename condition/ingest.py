"""Ingest: inventory a survey folder, assign clips to passes, draft the manifest.

``python -m condition ingest <clips_dir> <gpx>... --utc-offset-hours H --out DIR``
writes ``ingest.json`` (every video file accounted for) and ``survey.draft.yaml``
(a manifest with the fields only a person can supply left empty).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import yaml

from condition.sync import VIDEO_EXT, Clip, SyncError, clip_start_utc
from video.gps_utils import haversine, parse_gpx_folder

GAP_S = 2.0  # a pass has a gap where the next clip starts more than this after the previous one ends
PERSON_FIELDS = ("survey_id", "road_name", "surface_type", "chainage_origin")
DRAFT_DEFAULTS = {"section_length_m": 100, "frame_spacing_m": 10, "image_format": "jpg"}


@dataclass
class VideoFile:
    """One video file in the clips folder, readable or not."""

    path: Path
    start_utc: float | None    # None when the filename carries no time
    clip: Clip | None          # None when unreadable or untimed
    duration_s: float | None   # None when unreadable

    @property
    def name(self) -> str:
        """File name without the folder."""
        return self.path.name

    @property
    def readable(self) -> bool:
        """OpenCV opened it and it reports frames and a frame rate."""
        return self.duration_s is not None


def scan_folder(clips_dir: Path, utc_offset_hours: float) -> list[VideoFile]:
    """Probe every video file in a folder. Unreadable and untimed files are kept and marked."""
    paths = sorted(p for p in Path(clips_dir).iterdir() if p.suffix.lower() in VIDEO_EXT)
    if not paths:
        raise SyncError(f"ingest: no video files in {clips_dir}")
    files = []
    for p in paths:
        try:
            start = clip_start_utc(p.name, utc_offset_hours)
        except SyncError:
            start = None  # reported as 'no time in filename' in the inventory
        cap = cv2.VideoCapture(str(p))
        fps, n = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        ok = cap.isOpened() and fps > 0 and n > 0
        size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        cap.release()
        duration = n / fps if ok else None
        clip = Clip(str(p), start, duration, fps, *size) if ok and start is not None else None
        files.append(VideoFile(p, start, clip, duration))
    return files


def track_window(trackpoints: list[dict]) -> tuple[float, float]:
    """First and last epoch second of a GPS track."""
    times = [tp["time"].timestamp() for tp in trackpoints if tp.get("time") is not None]
    if not times:
        raise SyncError("ingest: GPX has no timed trackpoints")
    return min(times), max(times)


def track_length_km(trackpoints: list[dict]) -> float:
    """Length of a GPS track in km."""
    return sum(haversine(a["lat"], a["lon"], b["lat"], b["lon"])
               for a, b in zip(trackpoints, trackpoints[1:])) / 1000.0


def files_in_window(files: list[VideoFile], t0: float, t1: float) -> list[VideoFile]:
    """Readable files overlapping the time window, in time order.

    Raises SyncError naming the file when an unreadable one starts inside the
    window (allowing for one clip length before it), because part of the pass
    would then have no video and nobody would know.
    """
    longest = max((f.duration_s for f in files if f.readable), default=0.0)
    keep = []
    for f in files:
        if f.start_utc is None:
            continue
        if f.clip is not None:
            if f.clip.end_utc > t0 and f.start_utc < t1:
                keep.append(f)
        elif t0 - longest <= f.start_utc <= t1:
            raise SyncError(f"ingest: unreadable clip inside a pass: {f.name}. "
                            "Repair or remove it, then run again.")
    return sorted(keep, key=lambda f: f.start_utc)


def pass_clips(clips_dir: Path, utc_offset_hours: float, trackpoints: list[dict]) -> list[Clip]:
    """Readable clips that overlap this pass's GPS track in time, in time order.

    Lets several passes and unrelated footage share one folder. An unreadable
    file outside the pass is skipped; inside it raises SyncError. Raises
    SyncError when nothing overlaps, which usually means a wrong clock offset.
    """
    keep = files_in_window(scan_folder(clips_dir, utc_offset_hours), *track_window(trackpoints))
    if not keep:
        raise SyncError("sync: no clip overlaps the GPX time range. "
                        "Check camera.utc_offset_hours in the manifest.")
    return [f.clip for f in keep]


def find_gaps(files: list[VideoFile]) -> list[dict]:
    """Places where the next clip starts more than GAP_S after the previous one ends."""
    gaps = []
    for a, b in zip(files, files[1:]):
        seconds = b.start_utc - a.clip.end_utc
        if seconds > GAP_S:
            gaps.append({"after": a.name, "start_utc": a.clip.end_utc, "seconds": round(seconds, 1)})
    return gaps


def build_inventory(clips_dir: Path, gpx_paths: list[Path], utc_offset_hours: float) -> dict:
    """The content of ingest.json: passes in time order and every video file once."""
    files = scan_folder(clips_dir, utc_offset_hours)
    tracks = []
    for g in gpx_paths:
        tps = parse_gpx_folder(str(g))
        tracks.append((track_window(tps), Path(g).resolve(), tps))
    tracks.sort(key=lambda t: t[0])

    passes, owner = [], {}
    for i, ((t0, t1), gpx, tps) in enumerate(tracks, 1):
        keep = files_in_window(files, t0, t1)
        for f in keep:
            owner[f.name] = f"pass_{i}"
        passes.append({"id": f"pass_{i}", "gpx": str(gpx), "start_utc": t0, "end_utc": t1,
                       "length_km": round(track_length_km(tps), 3), "primary": False,
                       "clips": [f.name for f in keep], "gaps": find_gaps(keep)})
    if not owner:
        raise SyncError("ingest: no clip overlaps any GPX file. Check --utc-offset-hours: "
                        "it is the zone of the time in the clip filenames.")
    max(passes, key=lambda p: p["length_km"])["primary"] = True

    rows = []
    for f in files:
        reasons = []
        if f.name not in owner:
            if not f.readable:
                reasons.append("unreadable")
            if f.start_utc is None:
                reasons.append("no time in filename")
            if not reasons:
                reasons.append("outside every pass")
        rows.append({"name": f.name, "readable": f.readable, "start_utc": f.start_utc,
                     "duration_s": f.duration_s, "pass": owner.get(f.name), "reason": "; ".join(reasons)})
    offset = int(utc_offset_hours) if float(utc_offset_hours).is_integer() else utc_offset_hours
    return {"utc_offset_hours": offset, "passes": passes, "files": rows}


def draft_manifest_text(inventory: dict, clips_dir: Path, out_dir: Path) -> str:
    """A manifest with everything the folder can tell us, and the person's fields left empty."""
    draft = {
        "survey_id": None,
        "road_name": None,
        "surface_type": None,
        "chainage_origin": {"lat": None, "lon": None},
        "camera": {"utc_offset_hours": inventory["utc_offset_hours"]},
        "passes": [{"id": p["id"], "clips_dir": str(Path(clips_dir).resolve()), "gpx": p["gpx"],
                    "primary": p["primary"]} for p in inventory["passes"]],
        "out_dir": str(Path(out_dir).resolve()),
        **DRAFT_DEFAULTS,
    }
    header = ("# Draft manifest written by `python -m condition ingest`.\n"
              f"# Fill in before use: {', '.join(PERSON_FIELDS)} (lat and lon).\n"
              "# Optional: road_end (lat and lon), where the road ends if the track runs on past it.\n"
              "# surface_type comes from the road inventory. Nothing here is guessed for you.\n")
    return header + yaml.safe_dump(draft, sort_keys=False)


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m condition ingest``. Returns 0 on success, 1 on error."""
    ap = argparse.ArgumentParser(prog="python -m condition ingest", description=__doc__)
    ap.add_argument("clips_dir", help="folder of dashcam clips")
    ap.add_argument("gpx", nargs="+", help="one GPX file per pass")
    ap.add_argument("--utc-offset-hours", type=float, required=True,
                    help="zone of the time in the clip filenames, e.g. 3 for EAT")
    ap.add_argument("--out", required=True, help="folder for ingest.json and survey.draft.yaml")
    a = ap.parse_args(argv)
    try:
        inventory = build_inventory(Path(a.clips_dir), [Path(g) for g in a.gpx], a.utc_offset_hours)
    except (SyncError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ingest.json").write_text(json.dumps(inventory, indent=2))
    (out / "survey.draft.yaml").write_text(draft_manifest_text(inventory, Path(a.clips_dir), out))
    for p in inventory["passes"]:
        print(f"[ingest] {p['id']}: {len(p['clips'])} clips, {p['length_km']:.1f} km, "
              f"{len(p['gaps'])} gaps{', primary' if p['primary'] else ''}")
    print(f"[ingest] fill in {', '.join(PERSON_FIELDS)} in {out / 'survey.draft.yaml'}; "
          "road_end is optional, for a track that runs on past the end of the road")
    unused = sum(1 for f in inventory["files"] if f["pass"] is None)
    print(f"[ingest] {unused} of {len(inventory['files'])} files are in no pass; see {out / 'ingest.json'}")
    return 0
