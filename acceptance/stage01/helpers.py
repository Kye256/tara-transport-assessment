"""Builders for a synthetic survey folder shaped like the real one."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest

UTC_OFFSET = 3
LAT0, LON0, M_PER_DEG = 0.35, 32.50, 111_194.9
T_A = datetime(2026, 12, 10, 7, 0, 0, tzinfo=timezone.utc)   # pass A: 60 s, 600 m
T_B = datetime(2026, 12, 10, 7, 2, 0, tzinfo=timezone.utc)   # pass B: 90 s, 900 m (the longer one)
CODECS = (("mp4v", "mp4"), ("avc1", "mp4"), ("MJPG", "avi"))


def clip_name(start_utc: datetime, ext: str = "mp4") -> str:
    """Name a clip the way the camera does: local time, YYYY_MM_DD_HHMMSS_00."""
    return f"{start_utc + timedelta(hours=UTC_OFFSET):%Y_%m_%d_%H%M%S}_00.{ext}"


def write_clip(folder: Path, start_utc: datetime, seconds: int) -> Path:
    """A small readable clip, 2 frames a second."""
    folder.mkdir(parents=True, exist_ok=True)
    for codec, ext in CODECS:
        path = folder / clip_name(start_utc, ext)
        out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), 2, (64, 36))
        if out.isOpened():
            for i in range(seconds * 2):
                out.write(np.full((36, 64, 3), (i * 7) % 255, np.uint8))
            out.release()
            return path
        out.release()
        path.unlink(missing_ok=True)
    pytest.skip("this OpenCV build cannot write test video (tried mp4v, avc1, MJPG)")


def write_truncated(folder: Path, start_utc: datetime) -> Path:
    """A file with a clip's name and no usable video in it, like a recording cut off by power loss."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / clip_name(start_utc)
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 2048)
    return path


def write_gpx(path: Path, start_utc: datetime, seconds: int, name: str | None = None) -> Path:
    """A straight track north at 10 m/s, one point a second."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pts = "".join(
        f'<trkpt lat="{LAT0 + 10.0 * s / M_PER_DEG:.8f}" lon="{LON0:.8f}">'
        f'<time>{(start_utc + timedelta(seconds=s)):%Y-%m-%dT%H:%M:%SZ}</time></trkpt>'
        for s in range(seconds + 1))
    path.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">'
                    f'<trk><trkseg>{pts}</trkseg></trk></gpx>')
    return path
