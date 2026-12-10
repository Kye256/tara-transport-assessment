"""Clips on the camera clock: read each clip and place it in time from its filename.

Measuring the camera clock against GPS is in ``condition/clock.py``.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2

VIDEO_EXT = (".mp4", ".mov", ".avi")
FILENAME_TIME = re.compile(r"(\d{4})_?(\d{2})_?(\d{2})_?(\d{2})(\d{2})(\d{2})")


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


def clips_report(clips: list[Clip]) -> list[dict]:
    """Clips as plain dicts with ISO start times, for sync.json."""
    out = []
    for c in clips:
        d = asdict(c)
        d["start_iso"] = datetime.fromtimestamp(c.start_utc, timezone.utc).isoformat()
        out.append(d)
    return out
