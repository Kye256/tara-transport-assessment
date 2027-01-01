"""Frame selection: one native-resolution frame every few metres of chainage, per pass."""

from __future__ import annotations

import csv
import hashlib
import math
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from condition.manifest import Crop
from condition.reference import Centreline, section_id
from condition.sync import Clip
from condition.views import carriageway_view
from config.parameters import (
    FRAME_BLUR_SHARE_OF_MEDIAN,
    FRAME_DARK_BRIGHTNESS,
    FRAME_WASHED_OUT_SHARE,
    SECTION_MIN_USABLE_SHARE,
)

MAX_GPS_GAP_S = 5.0       # never interpolate a passing time across a longer GPS gap
MAX_OFFSET_M = 30.0       # trackpoints further than this from the reference line are off the road
CANDIDATE_OFFSETS_S = (-0.1, 0.0, 0.1)  # frames tried around each target; sharpest is kept
FIELDS = ["pass_id", "section_index", "section_id", "target_chainage_m", "status", "time_utc",
          "clip", "clip_time_s", "lat", "lon", "speed_kmh", "direction", "vehicle_chainage_m", "sharpness",
          "brightness", "bright_share", "flags",
          "width", "height", "view_width", "view_height", "frame_path", "view_path", "view_sha256"]


@dataclass
class Target:
    """A point on the road we want a frame for, and when this pass drove over it."""

    chainage_m: float
    section_index: int
    time_utc: float | None = None
    speed_kmh: float | None = None
    direction: str | None = None
    vehicle_chainage_m: float | None = None
    status: str = "no_gps"  # no_gps | no_video | unreadable | ok


def target_chainages(length_m: float, spacing_m: float) -> np.ndarray:
    """Chainages to photograph: the middle of every ``spacing_m`` stretch of the line."""
    return np.arange(spacing_m / 2.0, length_m, spacing_m)


def passing_times(line: Centreline, trackpoints: list[dict], spacing_m: float, section_length_m: float,
                  view_ahead_m: float = 0.0) -> list[Target]:
    """For every target chainage, the first time this pass's GPS track crosses it.

    A target is left as ``no_gps`` if the track never crosses it on the road, or
    only crosses it inside a GPS gap longer than MAX_GPS_GAP_S. Track beyond an end of
    the road has chainage below 0 or above the length, so it passes no target inside it.
    """
    tps = [tp for tp in trackpoints if tp.get("time") is not None]
    t = np.array([tp["time"].timestamp() for tp in tps])
    # Chainage runs on past either end (below 0, above the length) so a trackpoint beyond the road
    # is never clamped onto its first or last metre: only a step that really crosses a target passes it.
    ch, side, _ = line.project_signed([tp["lat"] for tp in tps], [tp["lon"] for tp in tps])
    off = np.abs(side)
    targets = [Target(float(c), int(c // section_length_m)) for c in target_chainages(line.length_m, spacing_m)]
    by_cell: dict[int, list[Target]] = {}
    for tg in targets:
        by_cell.setdefault(int(tg.chainage_m // spacing_m), []).append(tg)
    for i in range(len(t) - 1):
        dt, a, b = t[i + 1] - t[i], ch[i], ch[i + 1]
        if dt <= 0 or dt > MAX_GPS_GAP_S or a == b or max(off[i], off[i + 1]) > MAX_OFFSET_M:
            continue
        ahead = view_ahead_m if b > a else -view_ahead_m   # the camera shows road ahead of the vehicle
        a, b = a + ahead, b + ahead
        lo, hi = min(a, b), max(a, b)
        for cell in range(int(lo // spacing_m), int(hi // spacing_m) + 1):
            for tg in by_cell.get(cell, ()):
                if tg.time_utc is None and lo <= tg.chainage_m <= hi:
                    tg.time_utc = float(t[i] + (tg.chainage_m - a) / (b - a) * dt)
                    tg.speed_kmh = round(abs(b - a) / dt * 3.6, 1)
                    tg.direction = "increasing" if b > a else "decreasing"
                    tg.vehicle_chainage_m = tg.chainage_m - ahead
                    tg.status = "no_video"
    return targets


def view_metrics(view: np.ndarray) -> dict:
    """Sharpness, brightness (mean grey, 0 to 255) and the share of pixels at 240 or above, of a rating view."""
    grey = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
    return {"sharpness": float(cv2.Laplacian(grey, cv2.CV_64F).var()), "brightness": float(grey.mean()),
            "bright_share": float((grey >= 240).mean())}


def flag_rows(rows: list[dict]) -> None:
    """Fill ``flags`` on every row that has a frame: blurred, dark, washed_out, joined by ';', or empty."""
    medians: dict[str, float] = {}
    for pid in {r["pass_id"] for r in rows}:
        s = [float(r["sharpness"]) for r in rows if r["pass_id"] == pid and r["status"] == "ok"]
        if s:
            medians[pid] = float(np.median(s))
    for r in rows:
        if r["status"] != "ok":
            r["flags"] = ""
            continue
        flags = []
        if float(r["sharpness"]) < FRAME_BLUR_SHARE_OF_MEDIAN * medians[r["pass_id"]]:
            flags.append("blurred")
        if float(r["brightness"]) < FRAME_DARK_BRIGHTNESS:
            flags.append("dark")
        if float(r["bright_share"]) > FRAME_WASHED_OUT_SHARE:
            flags.append("washed_out")
        r["flags"] = ";".join(flags)


SECTION_FIELDS = ["pass_id", "section_index", "section_id", "targets", "ok", "flagged", "usable", "thin", "causes"]


def section_summary(rows: list[dict]) -> list[dict]:
    """Per pass and section: targets, frames, flagged frames, usable frames, and whether the section is thin."""
    groups: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["pass_id"], int(r["section_index"])), []).append(r)
    out = []
    for (pid, idx), items in sorted(groups.items()):
        ok = [r for r in items if r["status"] == "ok"]
        flagged = [r for r in ok if r.get("flags")]
        causes: dict[str, int] = {}
        for r in items:
            for c in ([r["status"]] if r["status"] != "ok" else [f for f in r.get("flags", "").split(";") if f]):
                causes[c] = causes.get(c, 0) + 1
        usable = len(ok) - len(flagged)
        out.append({"pass_id": pid, "section_index": idx, "section_id": items[0]["section_id"], "targets": len(items),
                    "ok": len(ok), "flagged": len(flagged), "usable": usable,
                    "thin": usable < SECTION_MIN_USABLE_SHARE * len(items),
                    "causes": ";".join(f"{k}:{v}" for k, v in sorted(causes.items()))})
    return out


def sharpness(image: np.ndarray) -> float:
    """Variance of the Laplacian: higher means sharper."""
    return float(cv2.Laplacian(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def _write(path: Path, image: np.ndarray, image_format: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    params = [cv2.IMWRITE_JPEG_QUALITY, 95] if image_format == "jpg" else []
    if not cv2.imwrite(str(path), image, params):
        raise OSError(f"frames: could not write {path}")


def _candidates(cap: cv2.VideoCapture, clip: Clip, second: float) -> Iterator[tuple[float, np.ndarray]]:
    """The frames around one moment of a clip, each with its clip time.

    Jumping to a position is the slow part, because the decoder starts again from
    the last key frame. So it jumps once, then reads forward to the later frames.
    """
    at = None  # number of the frame read next, or None when that is not known
    held = None  # the last frame read, with its number: at a low frame rate two moments can share a frame
    for d in CANDIDATE_OFFSETS_S:
        t = second + d
        if t < 0 or t > clip.duration_s - 1.0 / clip.fps:
            continue
        wanted = int(t * clip.fps + 0.5)  # the frame OpenCV gives for a jump to t
        if held is None or held[0] != wanted:
            if at is None or at > wanted:
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                at = wanted
            while at < wanted and cap.grab():
                at += 1
            ok, frame = cap.read() if at == wanted else (False, None)
            at, held = (wanted + 1, (wanted, frame)) if ok else (None, None)
        if held is not None:
            yield t, held[1]


def extract_pass(
    pass_id: str, clips: list[Clip], targets: list[Target], crop: Crop | None,
    out_dir: Path, section_length_m: float, line: Centreline, image_format: str = "jpg",
) -> list[dict]:
    """Extract the sharpest native frame near each target's passing time.

    Writes the full frame under ``frames/`` and, when a crop is set, the rating
    view under ``views/``. Returns one row per target, including the targets that
    got no frame, so coverage gaps are always explicit.
    """
    rows, cap, opened = [], None, None
    lat, lon = line.locate([tg.chainage_m for tg in targets])
    try:
        for k, tg in enumerate(targets):
            sid = section_id(tg.section_index, section_length_m)
            row = {f: "" for f in FIELDS} | {
                "pass_id": pass_id, "section_index": tg.section_index, "section_id": sid,
                "target_chainage_m": round(tg.chainage_m, 1), "status": tg.status,
                "lat": round(float(lat[k]), 7), "lon": round(float(lon[k]), 7),
                "speed_kmh": tg.speed_kmh if tg.speed_kmh is not None else "", "direction": tg.direction or "",
                "vehicle_chainage_m": round(tg.vehicle_chainage_m, 1) if tg.vehicle_chainage_m is not None else "",
            }
            rows.append(row)
            if tg.time_utc is None:
                continue
            row["time_utc"] = datetime.fromtimestamp(tg.time_utc, timezone.utc).isoformat(timespec="milliseconds")
            clip = next((c for c in clips if c.start_utc <= tg.time_utc <= c.end_utc - 1.0 / c.fps), None)
            if clip is None:
                continue
            if opened != clip.path:  # one clip open at a time: each holds about 28 MB
                if cap is not None:
                    cap.release()
                cap, opened = cv2.VideoCapture(clip.path), clip.path
            best = None
            for ct, frame in _candidates(cap, clip, tg.time_utc - clip.start_utc):
                s = sharpness(carriageway_view(frame, crop))
                if best is None or s > best[0]:
                    best = (s, ct, frame)
            if best is None:
                row["status"] = "unreadable"
                continue
            s, ct, frame = best
            view = carriageway_view(frame, crop)
            metrics = view_metrics(view)
            name = f"{int(round(tg.chainage_m * 10)):07d}.{image_format}"
            frame_path = Path("frames") / pass_id / sid.replace("+", "_") / name
            _write(out_dir / frame_path, frame, image_format)
            view_path = frame_path
            if crop is not None:
                view_path = Path("views") / pass_id / sid.replace("+", "_") / name
                _write(out_dir / view_path, view, image_format)
            row.update({
                "status": "ok", "clip": Path(clip.path).name, "clip_time_s": round(ct, 3), "sharpness": round(s, 1),
                "brightness": round(metrics["brightness"], 1), "bright_share": round(metrics["bright_share"], 4),
                "width": frame.shape[1], "height": frame.shape[0],
                "view_width": view.shape[1], "view_height": view.shape[0],
                "frame_path": str(frame_path), "view_path": str(view_path),
                "view_sha256": hashlib.sha256((out_dir / view_path).read_bytes()).hexdigest(),
            })
    finally:
        if cap is not None:
            cap.release()
    return rows


def write_frames_csv(rows: list[dict], path: Path) -> None:
    """Write the frame table."""
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def read_frames_csv(path: Path) -> list[dict]:
    """Read the frame table."""
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def coverage_summary(rows: list[dict], spacing_m: float) -> dict:
    """Per pass: targets, frames obtained, and metres of road with no frame, by reason."""
    out: dict[str, dict] = {}
    for r in rows:
        p = out.setdefault(r["pass_id"], {"targets": 0, "ok": 0, "no_gps": 0, "no_video": 0, "unreadable": 0})
        p["targets"] += 1
        p[r["status"]] += 1
    for p in out.values():
        p["covered_km"] = round(p["ok"] * spacing_m / 1000, 2)
        p["median_sharpness"] = None
    for pid, p in out.items():
        s = [float(r["sharpness"]) for r in rows if r["pass_id"] == pid and r["status"] == "ok"]
        p["median_sharpness"] = round(float(np.median(s)), 1) if s else None
    return out
