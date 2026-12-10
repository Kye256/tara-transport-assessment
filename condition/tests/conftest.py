"""Synthetic survey: a straight 500 m road driven out and back, with a stop, plus matching video."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

LAT0, LON0 = 0.35, 32.50
M_PER_DEG = 111_194.9
LENGTH_M, SPEED, STOP_AT_S, STOP_S, FPS = 500.0, 10.0, 25, 30, 10
W, H = 320, 180
CODECS = (("mp4v", "mp4"), ("avc1", "mp4"), ("MJPG", "avi"))
T_OUT = datetime(2026, 12, 1, 7, 0, 0, tzinfo=timezone.utc)
T_BACK = datetime(2026, 12, 1, 7, 10, 0, tzinfo=timezone.utc)
CAMERA_UTC_OFFSET = 8  # camera left on the wrong zone, as in the real survey


def distance_at(t: float) -> float:
    """Metres driven t seconds into a pass: constant speed with one stop."""
    if t <= STOP_AT_S:
        return SPEED * t
    return SPEED * max(STOP_AT_S, t - STOP_S)


DURATION_S = int(LENGTH_M / SPEED) + STOP_S


def chainage_at(t: float, reverse: bool) -> float:
    d = min(distance_at(t), LENGTH_M)
    return LENGTH_M - d if reverse else d


def write_gpx(path: Path, start: datetime, reverse: bool, drop: range | None = None) -> None:
    pts = []
    for s in range(DURATION_S + 1):
        if drop is not None and s in drop:
            continue
        lat = LAT0 + chainage_at(s, reverse) / M_PER_DEG
        t = (start + timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")
        pts.append(f'<trkpt lat="{lat:.8f}" lon="{LON0:.8f}"><time>{t}</time></trkpt>')
    path.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">'
                    f'<trk><trkseg>{"".join(pts)}</trkseg></trk></gpx>')


def grey_for(chainage: float) -> int:
    """Grey level painted on the left of each frame, so a frame says where it was taken."""
    return int(round(20 + chainage / LENGTH_M * 200))


def write_video(folder: Path, start: datetime, reverse: bool, clock_error_s: int = 0) -> Path:
    """One clip named in camera-local time. ``clock_error_s`` shifts the name only."""
    folder.mkdir(parents=True, exist_ok=True)
    local = start + timedelta(hours=CAMERA_UTC_OFFSET, seconds=clock_error_s)
    out = path = None
    for codec, ext in CODECS:  # OpenCV builds differ in which encoders they ship
        path = folder / f"{local:%Y%m%d_%H%M%S}.{ext}"
        out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), FPS, (W, H))
        if out.isOpened():
            break
        out.release()
        path.unlink(missing_ok=True)
    else:
        pytest.skip("this OpenCV build cannot write test video (tried mp4v, avc1, MJPG)")
    rng = np.random.default_rng(1)
    texture = None
    for i in range(DURATION_S * FPS):
        t = i / FPS
        frame = np.zeros((H, W, 3), np.uint8)
        frame[:, : W // 2] = grey_for(chainage_at(t, reverse))
        moving = not (STOP_AT_S <= t <= STOP_AT_S + STOP_S)
        if moving or texture is None:
            texture = rng.integers(0, 255, (H // 10, W // 20, 1), dtype=np.uint8)
        frame[:, W // 2:] = cv2.resize(np.repeat(texture, 3, 2), (W - W // 2, H), interpolation=cv2.INTER_NEAREST)
        out.write(frame)
    out.release()
    return path


@pytest.fixture(scope="session")
def survey(tmp_path_factory) -> Path:
    """A complete synthetic survey folder; returns the manifest path."""
    root = tmp_path_factory.mktemp("survey")
    write_gpx(root / "return.gpx", T_OUT, reverse=False)
    write_gpx(root / "outbound.gpx", T_BACK, reverse=True, drop=range(10, 20))  # 10 s GPS gap
    write_video(root / "clips_return", T_OUT, reverse=False)
    write_video(root / "clips_outbound", T_BACK, reverse=True)
    manifest = {
        "survey_id": "synthetic", "road_name": "Test road", "surface_type": "paved_asphalt",
        "chainage_origin": {"lat": LAT0, "lon": LON0},
        "camera": {"utc_offset_hours": CAMERA_UTC_OFFSET, "crop": {"x": 0, "y": 60, "width": W, "height": 120}},
        "passes": [
            {"id": "return", "clips_dir": "clips_return", "gpx": "return.gpx", "primary": True},
            {"id": "outbound", "clips_dir": "clips_outbound", "gpx": "outbound.gpx"},
        ],
        "out_dir": "out", "section_length_m": 100, "frame_spacing_m": 10,
    }
    path = root / "survey.yaml"
    path.write_text(yaml.safe_dump(manifest))
    return path
