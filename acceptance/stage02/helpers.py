"""Synthetic speed, heading, GPS and video for the clock tests.

Convention used everywhere in this stage: a camera whose clock is ``e`` seconds fast names a clip
``e`` seconds later than it was really recorded. The offset to add to filename time to get GPS
time is then ``-e``.

The clock is found from bends: when the vehicle turns, the picture slides sideways and the GPS
heading changes at the same moment. So the synthetic road bends, and the synthetic picture slides.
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


def distance(v: np.ndarray) -> np.ndarray:
    """Metres driven by each whole second."""
    return np.concatenate([[0.0], np.cumsum((v[:-1] + v[1:]) / 2.0)])


def heading(seconds: int, seed: int = 11, swing_deg: float = 30.0) -> np.ndarray:
    """Heading in radians, clockwise from north, at each whole second: a road that bends both ways.

    The heading wanders about north and never turns back on itself, so the road does not cross itself.
    """
    rng = np.random.default_rng(seed)
    kernel = np.exp(-0.5 * (np.arange(-12, 13) / 3.0) ** 2)
    psi = np.convolve(rng.normal(0, 1, seconds + 1 + 24), kernel / kernel.sum(), mode="valid")
    return np.radians(swing_deg) * psi / psi.std()


def straight(seconds: int) -> np.ndarray:
    """A road with no bends: nothing for the clock check to hold on to."""
    return np.zeros(seconds + 1)


def positions(v: np.ndarray, psi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Metres east and north of the start at each whole second."""
    mid_v, mid_psi = (v[:-1] + v[1:]) / 2.0, (psi[:-1] + psi[1:]) / 2.0
    return (np.concatenate([[0.0], np.cumsum(mid_v * np.sin(mid_psi))]),
            np.concatenate([[0.0], np.cumsum(mid_v * np.cos(mid_psi))]))


def track(v: np.ndarray, psi: np.ndarray, start: datetime = T0, drop: range | None = None) -> list[dict]:
    """Trackpoints, one a second, along the bending road. ``drop`` removes seconds, like a GPS dropout."""
    east, north = positions(v, psi)
    return [{"lat": LAT0 + north[s] / M_PER_DEG, "lon": LON0 + east[s] / (M_PER_DEG * np.cos(np.radians(LAT0))),
             "time": start + timedelta(seconds=s)}
            for s in range(len(v)) if drop is None or s not in drop]


def yaw(v: np.ndarray, psi: np.ndarray, clock_fast_s: float, start: datetime = T0, hz: float = 10.0,
        gain: float = 1.0, noise: float = 1.5, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """What a camera sees: (filename-clock epoch times, yaw signal), for a clock ``clock_fast_s`` fast.

    The yaw signal is the turn rate on the camera's own scale (``gain``), present whether or not
    the vehicle is moving fast, plus slow noise of ``noise`` times its strength. On the real survey
    the match between picture and GPS was no better than 0.4 to 0.6, so the default noise is heavy.
    """
    true_t = np.arange(0, len(v) - 1, 1.0 / hz)
    rate = np.gradient(np.interp(true_t, np.arange(len(psi)), psi), 1.0 / hz)
    rng = np.random.default_rng(seed)
    kernel = np.ones(int(2 * hz)) / int(2 * hz)
    slow = np.convolve(rng.normal(0, 1, len(true_t) + len(kernel) - 1), kernel, mode="valid")
    scale = rate.std() if rate.std() > 0 else 1.0
    return start.timestamp() + true_t + clock_fast_s, gain * (rate + noise * scale * slow / slow.std())


def write_gpx(path: Path, v: np.ndarray, psi: np.ndarray, start: datetime = T0) -> Path:
    """The track as a GPX file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pts = "".join(f'<trkpt lat="{p["lat"]:.8f}" lon="{p["lon"]:.8f}"><time>{p["time"]:%Y-%m-%dT%H:%M:%SZ}</time></trkpt>'
                  for p in track(v, psi, start))
    path.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">'
                    f'<trk><trkseg>{pts}</trkseg></trk></gpx>')
    return path


def grey_for(chainage_m: float, length_m: float) -> int:
    """Grey level of the corner block, so a frame says where it was taken."""
    return int(round(20 + chainage_m / length_m * 200))


def chainage_from(frame: np.ndarray, length_m: float) -> float:
    """Read the corner block back into metres."""
    return (float(frame[PATCH].mean()) - 20) / 200 * length_m


PX_PER_RAD = 150.0   # how far the picture slides for a turn; about right for a 320 px wide dashcam view
PX_PER_M = 4.0


def write_video(folder: Path, v: np.ndarray, psi: np.ndarray, clock_fast_s: int, start: datetime = T0) -> Path:
    """One clip covering the whole pass. The picture scrolls with distance and slides sideways with heading.

    A turn to the right (heading rising) slides the picture to the left, as through a windscreen.
    The clip is named in camera-local time by a clock ``clock_fast_s`` seconds fast.
    """
    folder.mkdir(parents=True, exist_ok=True)
    local = start + timedelta(hours=UTC_OFFSET, seconds=clock_fast_s)
    d, length = distance(v), float(distance(v)[-1])
    rng = np.random.default_rng(3)
    texture = cv2.GaussianBlur(rng.integers(0, 255, (4 * H, 4 * W), dtype=np.uint8), (0, 0), 3, borderType=cv2.BORDER_WRAP)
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
    cols, rows = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    for i in range(seconds * FPS):
        t = i / FPS
        here = float(np.interp(t, np.arange(len(v)), d))
        turned = float(np.interp(t, np.arange(len(psi)), psi))
        # Sub-pixel sampling, wrapping round the texture, so slow motion is not lost to rounding.
        map_x = (cols + turned * PX_PER_RAD) % texture.shape[1]
        map_y = (rows - here * PX_PER_M) % texture.shape[0]
        frame = cv2.cvtColor(cv2.remap(texture, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP), cv2.COLOR_GRAY2BGR)
        frame[PATCH] = grey_for(here, length)
        out.write(frame)
    out.release()
    return path


def write_survey(root: Path, v: np.ndarray, psi: np.ndarray, clock_fast_s: int) -> Path:
    """A one-pass survey folder with video, GPX and a filled manifest. Returns the manifest path."""
    write_gpx(root / "pass.gpx", v, psi)
    write_video(root / "clips", v, psi, clock_fast_s)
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
