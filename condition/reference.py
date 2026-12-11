"""Linear referencing: reference centreline, chainage and fixed-length sections."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import numpy as np

from config.parameters import (
    PASS_MAX_GPS_GAP_S,
    PASS_MAX_LATERAL_M,
    PASS_MIN_COVERAGE,
    PASS_SEARCH_M,
    ROAD_LIMIT_MAX_DISTANCE_M,
)

EARTH_R = 6_371_000.0
MIN_STEP_M = 2.0       # trackpoints closer than this to the last kept point are GPS jitter
VERTEX_SPACING_M = 5.0  # resampled centreline vertex spacing
COVERAGE_CELL_M = 10.0  # coverage of a section is counted in cells this long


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
    limits: dict = field(default_factory=dict)  # how the road was cut out of the track

    @property
    def length_m(self) -> float:
        """Total length of the reference line."""
        return float(self.ch[-1])

    def project(self, lat, lon) -> tuple[np.ndarray, np.ndarray]:
        """Chainage (m) and offset distance (m) of points projected onto the line."""
        ch, side, _ = self.project_signed(lat, lon)
        return np.clip(ch, 0.0, self.length_m), np.abs(side)

    def project_signed(self, lat, lon) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Chainage (m), signed offset (m) and whether each point lies beyond an end of the line.

        The offset is positive to the right when facing increasing chainage. A point is beyond
        an end when its nearest place on the line is an end and it lies past it, not beside it.
        For such a point the chainage runs on past the end (below 0 or above the length),
        measured along the end segment's direction, and the offset is its distance from the end.
        """
        px, py = to_xy(np.atleast_1d(lat), np.atleast_1d(lon), self.lat0, self.lon0)
        ax, ay, bx, by = self.x[:-1], self.y[:-1], self.x[1:], self.y[1:]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        n = len(px)
        ch_out, side_out, beyond = np.empty(n), np.empty(n), np.zeros(n, dtype=bool)
        for i, (qx, qy) in enumerate(zip(px, py)):
            raw = ((qx - ax) * dx + (qy - ay) * dy) / seg2
            t = np.clip(raw, 0.0, 1.0)
            d2 = (ax + t * dx - qx) ** 2 + (ay + t * dy - qy) ** 2
            j = int(np.argmin(d2))
            beyond[i] = (j == 0 and raw[0] < 0.0) or (j == len(ax) - 1 and raw[-1] > 1.0)
            ch_out[i] = self.ch[j] + (raw[j] if beyond[i] else t[j]) * math.sqrt(seg2[j])
            left = dx[j] * (qy - ay[j]) - dy[j] * (qx - ax[j]) > 0
            side_out[i] = -math.sqrt(d2[j]) if left else math.sqrt(d2[j])
        return ch_out, side_out, beyond

    def locate(self, chainage) -> tuple[np.ndarray, np.ndarray]:
        """Lat/lon of points at the given chainage(s)."""
        c = np.atleast_1d(np.asarray(chainage, dtype=float))
        x, y = np.interp(c, self.ch, self.x), np.interp(c, self.ch, self.y)
        lat = self.lat0 + np.degrees(y / EARTH_R)
        lon = self.lon0 + np.degrees(x / (EARTH_R * math.cos(math.radians(self.lat0))))
        return lat, lon


def _nearest(x: np.ndarray, y: np.ndarray, d: np.ndarray, qx: float, qy: float) -> tuple[float, float]:
    """Distance along a polyline of the point nearest (qx, qy), and how far away that point is."""
    ax, ay, dx, dy = x[:-1], y[:-1], np.diff(x), np.diff(y)
    seg2 = dx * dx + dy * dy
    t = np.clip(((qx - ax) * dx + (qy - ay) * dy) / seg2, 0.0, 1.0)
    d2 = (ax + t * dx - qx) ** 2 + (ay + t * dy - qy) ** 2
    j = int(np.argmin(d2))
    return float(d[j] + t[j] * math.sqrt(seg2[j])), float(math.sqrt(d2[j]))


def build_centreline(trackpoints: list[dict], origin_lat: float, origin_lon: float,
                     end_lat: float | None = None, end_lon: float | None = None) -> Centreline:
    """Build the reference line from one pass's GPS track, cut to the road's limits.

    Chainage 0 is the point of the track nearest the origin. The line ends at the
    point nearest the end, or at the end of the track when no end is given.
    Track outside the limits is not part of the road. A limit further than
    ROAD_LIMIT_MAX_DISTANCE_M from the track is an error.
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
    d = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    d0, gap0 = _nearest(x, y, d, 0.0, 0.0)
    if gap0 > ROAD_LIMIT_MAX_DISTANCE_M:
        raise ValueError(f"reference: chainage_origin is {gap0:.0f} m from the primary pass's track "
                         f"(limit {ROAD_LIMIT_MAX_DISTANCE_M:.0f} m). Check the point, or which pass is primary.")
    if end_lat is None or end_lon is None:
        d1, gap1 = (float(d[-1]) if d0 <= d[-1] - d0 else 0.0), None
    else:
        ex, ey = to_xy(end_lat, end_lon, origin_lat, origin_lon)
        d1, gap1 = _nearest(x, y, d, float(ex), float(ey))
        if gap1 > ROAD_LIMIT_MAX_DISTANCE_M:
            raise ValueError(f"reference: road_end is {gap1:.0f} m from the primary pass's track "
                             f"(limit {ROAD_LIMIT_MAX_DISTANCE_M:.0f} m). Check the point, or which pass is primary.")
    if abs(d1 - d0) < VERTEX_SPACING_M:
        raise ValueError("reference: the road's start and end fall on the same place on the track.")
    length = abs(d1 - d0)
    ch = np.arange(0.0, length, VERTEX_SPACING_M)
    ch = np.append(ch, length) if length - ch[-1] > 0.01 else ch
    along = d0 + ch * (1 if d1 > d0 else -1)
    limits = {"track_length_m": round(float(d[-1]), 1), "length_m": round(length, 1),
              "start_point_to_track_m": round(gap0, 1), "end_point_to_track_m": None if gap1 is None else round(gap1, 1),
              "end": "end of track" if gap1 is None else "road_end",
              "trimmed_before_start_m": round(d0 if d1 > d0 else float(d[-1]) - d0, 1),
              "trimmed_after_end_m": round(float(d[-1]) - d1 if d1 > d0 else d1, 1)}
    return Centreline(origin_lat, origin_lon, np.interp(along, d, x), np.interp(along, d, y), ch, limits)


def pass_agreement(line: Centreline, trackpoints: list[dict], section_length_m: float) -> list[dict]:
    """How one pass's GPS track sits on the reference line, one row per section.

    ``coverage`` is the share of the section spanned by consecutive trackpoints at most
    PASS_MAX_GPS_GAP_S apart (measured in 10 m cells). ``lateral_m`` is the median signed
    distance of the pass's trackpoints in the section from the line, positive to the right
    when facing increasing chainage. Trackpoints beyond either end of the road, or further
    than PASS_SEARCH_M from the line, are left out. A section covered less than
    PASS_MIN_COVERAGE is ``not_covered`` and its direction and lateral distance are None.
    """
    tps = [tp for tp in trackpoints if tp.get("time") is not None]
    t = np.array([tp["time"].timestamp() for tp in tps])
    if len(tps):
        ch, lat_m, beyond = line.project_signed([tp["lat"] for tp in tps], [tp["lon"] for tp in tps])
    else:
        ch, lat_m, beyond = np.empty(0), np.empty(0), np.empty(0, dtype=bool)
    on = ~beyond & (np.abs(lat_m) <= PASS_SEARCH_M)
    # Steps between consecutive usable trackpoints: these, and only these, cover road.
    steps = [(min(ch[i], ch[i + 1]), max(ch[i], ch[i + 1]), ch[i + 1] - ch[i])
             for i in np.flatnonzero(on[:-1] & on[1:]) if 0 < t[i + 1] - t[i] <= PASS_MAX_GPS_GAP_S]
    n = int(math.ceil(line.length_m / section_length_m))
    rows = []
    for s in range(n):
        start, end = s * section_length_m, min((s + 1) * section_length_m, line.length_m)
        inside = on & (ch >= start) & (ch < end if s < n - 1 else ch <= end)
        cells = np.zeros(max(1, int(math.ceil((end - start) / COVERAGE_CELL_M))), dtype=bool)
        moves = []
        for lo, hi, move in steps:
            if hi <= start or lo >= end:
                continue
            a = int(max(lo - start, 0.0) // COVERAGE_CELL_M)
            b = int(min(hi - start, end - start - 1e-6) // COVERAGE_CELL_M)
            cells[a:b + 1] = True
            moves.append(move)
        coverage = float(cells.mean())
        row = {"section_index": s, "section_id": section_id(s, section_length_m), "status": "not_covered",
               "coverage": round(coverage, 2), "direction": None, "lateral_m": None, "points": int(inside.sum())}
        if coverage >= PASS_MIN_COVERAGE and inside.any():
            lateral = float(np.median(lat_m[inside]))
            row.update(status="ok" if abs(lateral) <= PASS_MAX_LATERAL_M else "off_line",
                       direction="increasing" if float(np.sum(moves)) > 0 else "decreasing",
                       lateral_m=round(lateral, 1))
        rows.append(row)
    return rows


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
    json.dump({"lat0": line.lat0, "lon0": line.lon0, "x": line.x.tolist(), "y": line.y.tolist(), "ch": line.ch.tolist(),
               "limits": line.limits}, open(path, "w"))


def load_centreline(path) -> Centreline:
    """Read a centreline written by ``save_centreline``."""
    d = json.load(open(path))
    return Centreline(d["lat0"], d["lon0"], np.array(d["x"]), np.array(d["y"]), np.array(d["ch"]), d.get("limits", {}))
