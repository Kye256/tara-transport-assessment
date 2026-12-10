"""Synthetic speed, GPS and video for the clock tests.

Convention used everywhere in this stage: a camera whose clock is ``e`` seconds fast names a clip
``e`` seconds later than it was really recorded. The offset to add to filename time to get GPS
time is then ``-e``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

LAT0, LON0, M_PER_DEG = 0.35, 32.50, 111_194.9
T0 = datetime(2026, 12, 10, 7, 0, 0, tzinfo=timezone.utc)
UTC_OFFSET = 3
FPS, W, H = 10, 320, 180
PATCH = (slice(0, H // 3), slice(0, W // 4))      # top-left block painted with the chainage code
CODECS = (("mp4v", "mp4"), ("avc1", "mp4"), ("MJPG", "avi"))


def speeds(seconds: int, seed: int = 7, stop: tuple[int, int] | None = (100, 125), floor: float = 0.0) -> np.ndarray:
    """Speed in m/s at each whole second: smooth, irregular, about 9 m/s, with an optional stop."""
    rng = np.random.default_rng(seed)
    kernel = np.exp(-0.5 * (np.arange(-12, 13) / 4.0) ** 2)
    v = np.convolve(rng.normal(0, 1, seconds + 1 + 24), kernel / kernel.sum(), mode="valid")
    v = 9.0 + 3.5 * v / v.std()
    if stop is not None:
        t = np.arange(seconds + 1)
        v = v * np.clip(np.maximum(stop[0] - t, t - stop[1]) / 5.0, 0, 1)
    return np.clip(v, floor, None)


def constant(seconds: int, value: float = 10.0) -> np.ndarray:
    """A pass driven at one speed: nothing for the clock check to hold on to."""
    return np.full(seconds + 1, value)


def distance(v: np.ndarray) -> np.ndarray:
    """Metres driven by each whole second."""
    return np.concatenate([[0.0], np.cumsum((v[:-1] + v[1:]) / 2.0)])


def track(v: np.ndarray, start: datetime = T0, drop: range | None = None) -> list[dict]:
    """Trackpoints, one a second, heading north. ``drop`` removes seconds, like a GPS dropout."""
    d = distance(v)
    return [{"lat": LAT0 + d[s] / M_PER_DEG, "lon": LON0, "time": start + timedelta(seconds=s)}
            for s in range(len(v)) if drop is None or s not in drop]


def motion(v: np.ndarray, clock_fast_s: float, start: datetime = T0, hz: float = 2.0, power: float = 0.6,
           gain: float = 40.0, noise: float = 0.15, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """What a camera sees: (filename-clock epoch times, motion strength), for a clock ``clock_fast_s`` fast.

    Motion rises with speed but not in proportion, has its own scale, and is noisy.
    """
    true_t = np.arange(0, len(v) - 1, 1.0 / hz)
    m = gain * np.interp(true_t, np.arange(len(v)), v) ** power
    m = m + np.random.default_rng(seed).normal(0, noise * m.std() if m.std() > 0 else 1.0, len(m))
    return start.timestamp() + true_t + clock_fast_s, m


def write_gpx(path: Path, v: np.ndarray, start: datetime = T0) -> Path:
    """The track as a GPX file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pts = "".join(f'<trkpt lat="{p["lat"]:.8f}" lon="{p["lon"]:.8f}"><time>{p["time"]:%Y-%m-%dT%H:%M:%SZ}</time></trkpt>'
                  for p in track(v, start))
    path.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">'
                    f'<trk><trkseg>{pts}</trkseg></trk></gpx>')
    return path


def grey_for(chainage_m: float, length_m: float) -> int:
    """Grey level of the corner block, so a frame says where it was taken."""
    return int(round(20 + chainage_m / length_m * 200))


def chainage_from(frame: np.ndarray, length_m: float) -> float:
    """Read the corner block back into metres."""
    return (float(frame[PATCH].mean()) - 20) / 200 * length_m


def write_video(folder: Path, v: np.ndarray, clock_fast_s: int, start: datetime = T0) -> Path:
    """One clip covering the whole pass. The picture scrolls at a rate that follows the speed.

    The clip is named in camera-local time by a clock ``clock_fast_s`` seconds fast.
    """
    folder.mkdir(parents=True, exist_ok=True)
    local = start + timedelta(hours=UTC_OFFSET, seconds=clock_fast_s)
    d, length = distance(v), float(distance(v)[-1])
    rng = np.random.default_rng(3)
    texture = cv2.GaussianBlur(rng.integers(0, 255, (4 * H, W), dtype=np.uint8), (0, 0), 3)
    texture = cv2.normalize(texture, None, 0, 255, cv2.NORM_MINMAX)
    for codec, ext in CODECS:
        path = folder / f"{local:%Y_%m_%d_%H%M%S}_00.{ext}"
        out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*codec), FPS, (W, H))
        if out.isOpened():
            break
        out.release()
        path.unlink(missing_ok=True)
    else:
        pytest.skip("this OpenCV build cannot write test video (tried mp4v, avc1, MJPG)")
    seconds = len(v) - 1
    for i in range(seconds * FPS):
        t = i / FPS
        here = float(np.interp(t, np.arange(len(v)), d))
        rows = (np.arange(H) - int(round(here * 4.0))) % texture.shape[0]     # 4 px per metre
        frame = cv2.cvtColor(texture[rows], cv2.COLOR_GRAY2BGR)
        frame[PATCH] = grey_for(here, length)
        out.write(frame)
    out.release()
    return path


def write_survey(root: Path, v: np.ndarray, clock_fast_s: int) -> Path:
    """A one-pass survey folder with video, GPX and a filled manifest. Returns the manifest path."""
    write_gpx(root / "pass.gpx", v)
    write_video(root / "clips", v, clock_fast_s)
    manifest = {
        "survey_id": "clock-test", "road_name": "Test road", "surface_type": "paved_asphalt",
        "chainage_origin": {"lat": LAT0, "lon": LON0},
        "camera": {"utc_offset_hours": UTC_OFFSET},
        "passes": [{"id": "only", "clips_dir": "clips", "gpx": "pass.gpx", "primary": True}],
        "out_dir": "out", "section_length_m": 100, "frame_spacing_m": 10,
    }
    path = root / "survey.yaml"
    path.write_text(yaml.safe_dump(manifest))
    return path
