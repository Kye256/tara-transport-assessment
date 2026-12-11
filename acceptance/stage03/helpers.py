"""Synthetic roads for the referencing tests: a bending track, driven once or twice.

The track is longer than the road. A person marks where the road starts and ends, and the track
outside those marks (an approach, a turning place, another road) is not part of it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import yaml

from acceptance.stage02 import helpers as s2

LAT0, LON0, M_PER_DEG, T0 = s2.LAT0, s2.LON0, s2.M_PER_DEG, s2.T0


def road(seconds: int = 300, seed: int = 11) -> tuple[np.ndarray, np.ndarray]:
    """Speed and heading at each whole second of a drive of about 9 m/s that never stops."""
    return s2.speeds(seconds, stop=None, floor=4.0), s2.heading(seconds, seed=seed)


def latlon(east: float, north: float) -> tuple[float, float]:
    """Metres east and north of the track's first point, as latitude and longitude."""
    return LAT0 + north / M_PER_DEG, LON0 + east / (M_PER_DEG * np.cos(np.radians(LAT0)))


def point_at(v: np.ndarray, psi: np.ndarray, along_m: float, right_m: float = 0.0) -> tuple[float, float]:
    """The place ``along_m`` metres along the drive and ``right_m`` metres to its right."""
    d = s2.distance(v)
    east, north = s2.positions(v, psi)
    turned = float(np.interp(along_m, d, psi))
    return latlon(float(np.interp(along_m, d, east)) + right_m * np.cos(turned),
                  float(np.interp(along_m, d, north)) - right_m * np.sin(turned))


def drive(v: np.ndarray, psi: np.ndarray, right_m: float = 0.0, backwards: bool = False, start: datetime = T0,
          from_m: float | None = None, to_m: float | None = None, drop: range | None = None) -> list[dict]:
    """Trackpoints of a pass over the same road, one a second.

    ``right_m`` puts the vehicle that far to the right of the first drive's line, facing the way
    the first drive went. ``backwards`` drives it from the far end. ``from_m`` and ``to_m`` keep
    only part of the road. ``drop`` removes seconds, like a GPS dropout.
    """
    d = s2.distance(v)
    order = range(len(v) - 1, -1, -1) if backwards else range(len(v))
    out = []
    for n, s in enumerate(order):
        if (from_m is not None and d[s] < from_m) or (to_m is not None and d[s] > to_m):
            continue
        lat, lon = point_at(v, psi, float(d[s]), right_m)
        out.append({"lat": lat, "lon": lon, "time": start + timedelta(seconds=n)})
    return [p for k, p in enumerate(out) if drop is None or k not in drop]


def write_gpx(path: Path, trackpoints: list[dict]) -> Path:
    """Trackpoints as a GPX file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pts = "".join(f'<trkpt lat="{p["lat"]:.8f}" lon="{p["lon"]:.8f}"><time>{p["time"]:%Y-%m-%dT%H:%M:%SZ}</time></trkpt>'
                  for p in trackpoints)
    path.write_text('<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1" version="1.1">'
                    f'<trk><trkseg>{pts}</trkseg></trk></gpx>')
    return path


def write_survey(root: Path, v: np.ndarray, psi: np.ndarray, start_m: float, end_m: float | None,
                 second_pass: list[dict] | None = None) -> Path:
    """A survey whose road starts ``start_m`` along the filmed drive and ends at ``end_m``.

    The first pass has video (its corner block says how far along the drive each frame was taken).
    ``second_pass``, if given, is a GPS track with no clips of its own in ``clips2``.
    """
    s2.write_gpx(root / "pass.gpx", v, psi)
    s2.write_video(root / "clips", v, psi, 0)
    lat, lon = point_at(v, psi, start_m)
    manifest = {
        "survey_id": "limits-test", "road_name": "Test road", "surface_type": "paved_asphalt",
        "chainage_origin": {"lat": float(lat), "lon": float(lon)},
        "camera": {"utc_offset_hours": s2.UTC_OFFSET},
        "passes": [{"id": "first", "clips_dir": "clips", "gpx": "pass.gpx", "primary": True}],
        "out_dir": "out", "section_length_m": 100, "frame_spacing_m": 10,
    }
    if end_m is not None:
        lat, lon = point_at(v, psi, end_m)
        manifest["road_end"] = {"lat": float(lat), "lon": float(lon)}
    if second_pass is not None:
        write_gpx(root / "second.gpx", second_pass)
        manifest["passes"].append({"id": "second", "clips_dir": "clips", "gpx": "second.gpx"})
    path = root / "survey.yaml"
    path.write_text(yaml.safe_dump(manifest))
    return path
