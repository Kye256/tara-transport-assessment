"""Clock sync: place each clip on the GPS clock and verify the offset against stops."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np

from video.gps_utils import haversine

VIDEO_EXT = (".mp4", ".mov", ".avi")
FILENAME_TIME = re.compile(r"(\d{4})_?(\d{2})_?(\d{2})_?(\d{2})(\d{2})(\d{2})")
MOVING_MPS = 1.0          # GPS speed above this counts as moving
STILL_DIFF = 2.0          # mean abs grey-level change per second below this counts as still
MAX_LAG_S = 120           # search window for the stop check
MAX_RESIDUAL_S = 2.0      # sync fails above this
MIN_STOPPED_S = 20        # stopped time needed (in clips) before the check is trusted


class SyncError(RuntimeError):
    """The camera clock and the GPS clock disagree, or cannot be related."""


@dataclass
class Clip:
    """One video file placed on the UTC clock."""

    path: str
    start_utc: float  # epoch seconds
    duration_s: float
    fps: float
    width: int
    height: int

    @property
    def end_utc(self) -> float:
        """Epoch seconds of the clip's last frame."""
        return self.start_utc + self.duration_s


def clip_start_utc(filename: str, utc_offset_hours: float) -> float:
    """Epoch seconds of a clip's start, from its filename written in the camera's zone."""
    m = FILENAME_TIME.search(filename)
    if not m:
        raise SyncError(f"sync: no timestamp in clip filename '{filename}'")
    local = datetime(*map(int, m.groups()), tzinfo=timezone(timedelta(hours=utc_offset_hours)))
    return local.timestamp()


def probe_clips(clips_dir: Path, utc_offset_hours: float) -> list[Clip]:
    """Read duration, frame rate and size of every clip in a folder, in time order."""
    files = sorted(p for p in Path(clips_dir).iterdir() if p.suffix.lower() in VIDEO_EXT)
    if not files:
        raise SyncError(f"sync: no video files in {clips_dir}")
    clips = []
    for p in files:
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            raise SyncError(f"sync: cannot open {p}")
        fps, n = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()
        if fps <= 0 or n <= 0:
            raise SyncError(f"sync: {p.name} reports no frames or no frame rate")
        clips.append(Clip(str(p), clip_start_utc(p.name, utc_offset_hours), n / fps, fps, w, h))
    return sorted(clips, key=lambda c: c.start_utc)


def clips_for_pass(clips: list[Clip], trackpoints: list[dict]) -> list[Clip]:
    """Clips that overlap this pass's GPS track in time.

    Lets several passes, and unrelated footage, share one clips folder. Raises
    SyncError if nothing overlaps, which usually means a wrong clock offset.
    """
    times = [tp["time"].timestamp() for tp in trackpoints if tp.get("time") is not None]
    if not times:
        raise SyncError("sync: GPX has no timed trackpoints")
    t0, t1 = min(times), max(times)
    keep = [c for c in clips if c.end_utc > t0 and c.start_utc < t1]
    if not keep:
        raise SyncError(
            "sync: no clip overlaps the GPX time range. Check camera.utc_offset_hours in the manifest."
        )
    return keep


def gps_speed_series(trackpoints: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Epoch times and speeds (m/s) between consecutive timed trackpoints."""
    tps = [tp for tp in trackpoints if tp.get("time") is not None]
    t = np.array([tp["time"].timestamp() for tp in tps])
    if len(t) < 2:
        raise SyncError("sync: GPX has fewer than 2 timed trackpoints")
    d = np.array([haversine(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(tps, tps[1:])])
    dt = np.diff(t)
    ok = dt > 0
    return t[1:][ok], d[ok] / dt[ok]


def video_motion_series(clip: Clip) -> tuple[np.ndarray, np.ndarray]:
    """Once a second: epoch time and mean grey-level change since the previous second.

    Frames are shrunk here on purpose. This measures motion only and is never used
    to judge condition.
    """
    cap = cv2.VideoCapture(clip.path)
    step = max(1, int(round(clip.fps)))
    times, diffs, prev, i = [], [], None, 0
    try:
        while True:
            if not cap.grab():
                break
            if i % step == 0:
                ok, frame = cap.retrieve()
                if not ok:
                    break
                small = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY).astype(np.float32)
                if prev is not None:
                    times.append(clip.start_utc + i / clip.fps)
                    diffs.append(float(np.mean(np.abs(small - prev))))
                prev = small
            i += 1
    finally:
        cap.release()
    return np.array(times), np.array(diffs)


def stop_check(clips: list[Clip], trackpoints: list[dict], motion=None) -> dict:
    """Compare when the video is still with when the GPS says the vehicle stopped.

    Slides the video's moving/still series against the GPS series and returns the
    lag (seconds) that agrees best. ``status`` is 'verified', 'unverified' (too
    little stopped time to tell) or 'failed'.
    """
    gt, gv = gps_speed_series(trackpoints)
    vt, vd = motion if motion is not None else map(np.concatenate, zip(*(video_motion_series(c) for c in clips)))
    if len(vt) == 0:
        raise SyncError("sync: no video motion samples")
    overlap = (vt >= gt[0]) & (vt <= gt[-1])
    if overlap.mean() < 0.5:
        raise SyncError(
            f"sync: only {overlap.mean():.0%} of the video falls inside the GPX time range. "
            "Check camera.utc_offset_hours in the manifest."
        )
    video_moving = vd > STILL_DIFF
    lags = np.arange(-MAX_LAG_S, MAX_LAG_S + 1)
    agree = np.array([np.mean((np.interp(vt + lag, gt, gv) > MOVING_MPS) == video_moving) for lag in lags])
    best = int(lags[int(np.argmax(agree))])
    stopped_s = int(np.sum(np.interp(vt + best, gt, gv) <= MOVING_MPS))
    if stopped_s < MIN_STOPPED_S or (~video_moving).sum() < MIN_STOPPED_S:
        status = "unverified"
    elif abs(best) > MAX_RESIDUAL_S:
        status = "failed"
    else:
        status = "verified"
    return {"status": status, "residual_s": best, "agreement": round(float(agree.max()), 3),
            "agreement_at_zero": round(float(agree[MAX_LAG_S]), 3), "stopped_s_in_video": stopped_s,
            "video_inside_gpx": round(float(overlap.mean()), 3)}


def clips_report(clips: list[Clip]) -> list[dict]:
    """Clips as plain dicts with ISO start times, for sync.json."""
    out = []
    for c in clips:
        d = asdict(c)
        d["start_iso"] = datetime.fromtimestamp(c.start_utc, timezone.utc).isoformat()
        out.append(d)
    return out
