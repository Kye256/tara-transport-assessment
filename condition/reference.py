"""Linear referencing: reference centreline, chainage and fixed-length sections."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

import numpy as np

EARTH_R = 6_371_000.0
MIN_STEP_M = 2.0       # trackpoints closer than this to the last kept point are GPS jitter
VERTEX_SPACING_M = 5.0  # resampled centreline vertex spacing


def to_xy(lat, lon, lat0: float, lon0: float):
    """Project lat/lon (degrees) to local metres around (lat0, lon0). Fine for one road."""
    x = np.radians(np.asarray(lon, dtype=float) - lon0) * EARTH_R * math.cos(math.radians(lat0))
    y = np.radians(np.asarray(lat, dtype=float) - lat0) * EARTH_R
    return x, y


@dataclass
class Centreline:
    """A polyline in local metres with cumulative chainage at each vertex."""

    lat0: float
    lon0: float
    x: np.ndarray
    y: np.ndarray
    ch: np.ndarray  # chainage (m) at each vertex, starting at 0

    @property
    def length_m(self) -> float:
        """Total length of the reference line."""
        return float(self.ch[-1])

    def project(self, lat, lon) -> tuple[np.ndarray, np.ndarray]:
        """Chainage (m) and offset distance (m) of points projected onto the line."""
        px, py = to_xy(np.atleast_1d(lat), np.atleast_1d(lon), self.lat0, self.lon0)
        ax, ay, bx, by = self.x[:-1], self.y[:-1], self.x[1:], self.y[1:]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        ch_out, off_out = np.empty(len(px)), np.empty(len(px))
        for i, (qx, qy) in enumerate(zip(px, py)):
            t = np.clip(((qx - ax) * dx + (qy - ay) * dy) / seg2, 0.0, 1.0)
            d2 = (ax + t * dx - qx) ** 2 + (ay + t * dy - qy) ** 2
            j = int(np.argmin(d2))
            ch_out[i] = self.ch[j] + t[j] * math.sqrt(seg2[j])
            off_out[i] = math.sqrt(d2[j])
        return ch_out, off_out

    def locate(self, chainage) -> tuple[np.ndarray, np.ndarray]:
        """Lat/lon of points at the given chainage(s)."""
        c = np.atleast_1d(np.asarray(chainage, dtype=float))
        x, y = np.interp(c, self.ch, self.x), np.interp(c, self.ch, self.y)
        lat = self.lat0 + np.degrees(y / EARTH_R)
        lon = self.lon0 + np.degrees(x / (EARTH_R * math.cos(math.radians(self.lat0))))
        return lat, lon


def build_centreline(trackpoints: list[dict], origin_lat: float, origin_lon: float) -> Centreline:
    """Build the reference line from one pass's GPS track.

    Drops stationary jitter, resamples to even vertices, and orients the line so
    chainage 0 is at the end nearest the manifest's origin.
    """
    lat = np.array([tp["lat"] for tp in trackpoints])
    lon = np.array([tp["lon"] for tp in trackpoints])
    if len(lat) < 2:
        raise ValueError("reference: need at least 2 trackpoints to build a centreline")
    x, y = to_xy(lat, lon, origin_lat, origin_lon)
    keep = [0]
    for i in range(1, len(x)):
        if math.hypot(x[i] - x[keep[-1]], y[i] - y[keep[-1]]) >= MIN_STEP_M:
            keep.append(i)
    x, y = x[keep], y[keep]
    if len(x) < 2:
        raise ValueError("reference: track never moves; cannot build a centreline")
    if math.hypot(x[-1], y[-1]) < math.hypot(x[0], y[0]):  # end is nearer the origin
        x, y = x[::-1], y[::-1]
    d = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    ch = np.arange(0.0, d[-1], VERTEX_SPACING_M)
    ch = np.append(ch, d[-1]) if d[-1] - ch[-1] > 0.01 else ch
    return Centreline(origin_lat, origin_lon, np.interp(ch, d, x), np.interp(ch, d, y), ch)


def section_id(index: int, section_length_m: float) -> str:
    """Chainage label of a section start, e.g. index 12 at 100 m -> '1+200'."""
    start = int(round(index * section_length_m))
    return f"{start // 1000}+{start % 1000:03d}"


def sections_geojson(line: Centreline, section_length_m: float) -> dict:
    """Fixed-length sections along the line as a GeoJSON FeatureCollection."""
    features = []
    n = int(math.ceil(line.length_m / section_length_m))
    for i in range(n):
        start, end = i * section_length_m, min((i + 1) * section_length_m, line.length_m)
        chs = np.unique(np.concatenate([[start], line.ch[(line.ch > start) & (line.ch < end)], [end]]))
        lat, lon = line.locate(chs)
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[round(a, 7), round(b, 7)] for a, b in zip(lon, lat)]},
            "properties": {
                "section_index": i, "section_id": section_id(i, section_length_m),
                "start_m": round(start, 1), "end_m": round(end, 1), "length_m": round(end - start, 1),
            },
        })
    return {"type": "FeatureCollection", "features": features}


def save_centreline(line: Centreline, path) -> None:
    """Write the centreline so later stages reuse exactly the same reference."""
    json.dump({"lat0": line.lat0, "lon0": line.lon0, "x": line.x.tolist(), "y": line.y.tolist(), "ch": line.ch.tolist()},
              open(path, "w"))


def load_centreline(path) -> Centreline:
    """Read a centreline written by ``save_centreline``."""
    d = json.load(open(path))
    return Centreline(d["lat0"], d["lon0"], np.array(d["x"]), np.array(d["y"]), np.array(d["ch"]))
