"""Clock check: confirm that the camera clock agrees with the GPS clock.

The camera clock is used as it is. This module only checks it. When the
vehicle turns, the picture slides sideways and the GPS heading changes at the
same moment; sliding the picture's yaw signal against the GPS heading rate and
finding where they agree best measures how far apart the two clocks are.
``measured_offset_s`` is the number of seconds that would have to be added to
clip times to match GPS time: a camera clock 7 s fast gives -7.

The measurement is never applied. A clear measurement near zero confirms the
clock, a clear measurement away from zero is a disagreement for a person to
resolve, and anything else is unconfirmed.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from condition.sync import Clip, SyncError
from config.parameters import (
    CLOCK_CLIPS_AT_ONCE,
    CLOCK_FLOW_PAIRS_PER_S,
    CLOCK_HZ,
    CLOCK_MAX_GPS_GAP_S,
    CLOCK_MIN_CORRELATION,
    CLOCK_MIN_GPS_SPEED_MPS,
    CLOCK_MIN_MARGIN,
    CLOCK_MIN_OVERLAP_S,
    CLOCK_MOTION_WIDTH_PX,
    CLOCK_PEAK_GUARD_S,
    CLOCK_SEARCH_S,
    CLOCK_SMOOTH_S,
    CLOCK_STEP_S,
    CLOCK_TOLERANCE_S,
    CLOCK_YAW_ROWS,
)

EARTH_RADIUS_M = 6_371_000.0


def _small_grey(frame: np.ndarray) -> np.ndarray:
    """A small grey copy of a frame, for measuring motion only. Never used to judge condition."""
    h = max(2, int(round(frame.shape[0] * CLOCK_MOTION_WIDTH_PX / frame.shape[1])))
    return cv2.cvtColor(cv2.resize(frame, (CLOCK_MOTION_WIDTH_PX, h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def _yaw(a: np.ndarray, b: np.ndarray) -> float:
    """Sideways slide of the picture between two small grey frames, in pixels; positive for a turn to the right."""
    flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.2, 0)
    h = a.shape[0]
    return -float(np.median(flow[int(CLOCK_YAW_ROWS[0] * h): int(CLOCK_YAW_ROWS[1] * h), :, 0]))


def yaw_series(clips: list[Clip]) -> tuple[np.ndarray, np.ndarray]:
    """Filename-clock epoch times and yaw (pixels per second, positive turning right), about CLOCK_FLOW_PAIRS_PER_S a second.

    Yaw is read between pairs of consecutive frames. Frames are shrunk to small
    grey copies here on purpose: this measures motion only and is never used to
    judge condition. Several clips are read at once, as OpenCV works outside
    Python's lock; the result is in clip order whatever finishes first.
    """
    with ThreadPoolExecutor(CLOCK_CLIPS_AT_ONCE) as pool:
        series = list(pool.map(_clip_yaw, clips))
    return (np.array([t for times, _ in series for t in times]), np.array([y for _, yaw in series for y in yaw]))


def _clip_yaw(clip: Clip) -> tuple[list[float], list[float]]:
    """Times and yaw for one clip, as yaw_series gives them."""
    times: list[float] = []
    yaw: list[float] = []
    cap = cv2.VideoCapture(clip.path)
    every = max(1, int(round(clip.fps / CLOCK_FLOW_PAIRS_PER_S)))  # a pair starts every this many frames
    i, previous = 0, None
    try:
        while cap.grab():
            starts, ends = i % every == 0, previous is not None
            if starts or ends:
                ok, frame = cap.retrieve()
                if not ok:
                    break
                grey = _small_grey(frame)
                if ends:
                    times.append(clip.start_utc + (i - 0.5) / clip.fps)
                    yaw.append(_yaw(previous, grey) * clip.fps)
                previous = grey if starts else None
            i += 1
    finally:
        cap.release()
    return times, yaw


def _on_grid(t: np.ndarray, x: np.ndarray, grid: np.ndarray, max_gap: float) -> np.ndarray:
    """Values at the grid times; NaN outside the data and inside any gap longer than ``max_gap``."""
    out = np.interp(grid, t, x, left=np.nan, right=np.nan)
    i = np.clip(np.searchsorted(t, grid), 1, len(t) - 1)
    out[(t[i] - t[i - 1]) > max_gap] = np.nan
    return out


def _smooth(x: np.ndarray) -> np.ndarray:
    """Centred average over CLOCK_SMOOTH_S, ignoring NaN; NaN where under 60 % of the span has data."""
    n = int(round(CLOCK_SMOOTH_S * CLOCK_HZ)) | 1
    k = np.ones(n) / n
    ok = np.isfinite(x)
    have = np.convolve(ok.astype(float), k, "same")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(have > 0.6, np.convolve(np.where(ok, x, 0.0), k, "same") / have, np.nan)


def gps_heading_rate(trackpoints: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """GPS times on a CLOCK_HZ grid and heading rate (radians per second, positive turning right).

    Positions are not interpolated across a dropout longer than
    CLOCK_MAX_GPS_GAP_S, and the rate is NaN where the vehicle is slower than
    CLOCK_MIN_GPS_SPEED_MPS, because heading means nothing there.
    """
    tps = [tp for tp in trackpoints if tp.get("time") is not None]
    if len(tps) < 2:
        raise SyncError("sync: GPX has fewer than 2 timed trackpoints")
    t = np.array([tp["time"].timestamp() for tp in tps])
    lat, lon = np.radians([tp["lat"] for tp in tps]), np.radians([tp["lon"] for tp in tps])
    east = EARTH_RADIUS_M * (lon - lon[0]) * math.cos(float(lat.mean()))
    north = EARTH_RADIUS_M * (lat - lat[0])
    grid = np.arange(math.ceil(t[0]), t[-1], 1.0 / CLOCK_HZ)
    ve = np.gradient(_smooth(_on_grid(t, east, grid, CLOCK_MAX_GPS_GAP_S))) * CLOCK_HZ
    vn = np.gradient(_smooth(_on_grid(t, north, grid, CLOCK_MAX_GPS_GAP_S))) * CLOCK_HZ
    turn = np.diff(np.arctan2(ve, vn))
    rate = np.concatenate([[np.nan], (turn + np.pi) % (2 * np.pi) - np.pi]) * CLOCK_HZ
    rate[np.hypot(ve, vn) < CLOCK_MIN_GPS_SPEED_MPS] = np.nan
    return grid, rate


def _match(vt: np.ndarray, vy: np.ndarray, gt: np.ndarray, gr: np.ndarray) -> dict | None:
    """The offset at which yaw follows GPS heading rate best, or None when no offset can be scored.

    Returns offset_s, correlation, margin (how far the best correlation stands
    above the best one more than CLOCK_PEAK_GUARD_S away) and at_edge.
    """
    lags = np.arange(-CLOCK_SEARCH_S, CLOCK_SEARCH_S + 1e-9, CLOCK_STEP_S)
    cors = np.full(len(lags), np.nan)
    need = int(CLOCK_MIN_OVERLAP_S * CLOCK_HZ)
    seen_ok = np.isfinite(vy)
    for k, lag in enumerate(lags):
        g = np.interp(vt + lag, gt, gr, left=np.nan, right=np.nan)
        ok = seen_ok & np.isfinite(g)
        if ok.sum() < need:
            continue
        a, b = vy[ok] - vy[ok].mean(), g[ok] - g[ok].mean()
        d = math.sqrt(float((a * a).sum() * (b * b).sum()))
        if d > 0:
            cors[k] = float((a * b).sum()) / d
    if np.all(np.isnan(cors)):
        return None
    k = int(np.nanargmax(cors))
    offset, at_edge = float(lags[k]), k in (0, len(lags) - 1)
    if not at_edge and np.isfinite(cors[k - 1]) and np.isfinite(cors[k + 1]):
        a, b, c = cors[k - 1], cors[k], cors[k + 1]
        if a - 2 * b + c < 0:  # refine below the search step with a parabola through the peak
            offset += 0.5 * (a - c) / (a - 2 * b + c) * CLOCK_STEP_S
    away = cors[np.abs(lags - lags[k]) > CLOCK_PEAK_GUARD_S]
    rival = float(np.nanmax(away)) if np.any(np.isfinite(away)) else 0.0
    return {"offset_s": offset, "correlation": float(cors[k]), "margin": float(cors[k]) - max(rival, 0.0), "at_edge": at_edge}


def check_clock(times: np.ndarray, yaw: np.ndarray, trackpoints: list[dict]) -> dict:
    """Check one pass's camera clock against its GPS track.

    ``times`` are clip-clock epoch seconds and ``yaw`` the sideways slide of the
    picture, positive turning right, on any scale. Returns status ('confirmed',
    'disagrees' or 'unconfirmed'), measured_offset_s (None when unconfirmed),
    correlation, margin and reason (empty when confirmed).
    """
    times, yaw = np.asarray(times, dtype=float), np.asarray(yaw, dtype=float)
    result = {"status": "unconfirmed", "measured_offset_s": None, "correlation": None, "margin": None, "reason": ""}
    gt, gr = gps_heading_rate(trackpoints)
    if len(times) < 2:
        result["reason"] = "There is no video to compare with the GPS track."
        return result
    vt = np.arange(times[0], times[-1], 1.0 / CLOCK_HZ)
    best = _match(vt, _smooth(_on_grid(times, yaw, vt, 1.0)), gt, gr)
    if best is None:
        result["reason"] = (f"Under {CLOCK_MIN_OVERLAP_S:.0f} s of video overlaps GPS heading within "
                            f"{CLOCK_SEARCH_S:.0f} s either way, or the road has no bends in it: the heading never changes.")
        return result
    result["correlation"], result["margin"] = round(best["correlation"], 3), round(best["margin"], 3)
    if best["at_edge"]:
        result["reason"] = (f"The best match is at the edge of the {CLOCK_SEARCH_S:.0f} s search range, so the clocks "
                            "may be further apart than that. Check camera.utc_offset_hours.")
    elif best["correlation"] < CLOCK_MIN_CORRELATION:
        result["reason"] = (f"The picture's sideways motion does not follow the GPS heading at any offset within "
                            f"{CLOCK_SEARCH_S:.0f} s (best correlation {best['correlation']:.2f}). The road may be too "
                            "straight, or the clips and GPX may not belong together.")
    elif best["margin"] < CLOCK_MIN_MARGIN:
        result["reason"] = (f"No offset stands clear of the others (margin {best['margin']:.2f}, {CLOCK_MIN_MARGIN} "
                            "needed). The pass may have too few bends, or the clock may have jumped during it.")
    else:
        result["measured_offset_s"] = round(float(best["offset_s"]), 2)
        if abs(best["offset_s"]) <= CLOCK_TOLERANCE_S:
            result["status"] = "confirmed"
        else:
            result["status"] = "disagrees"
            result["reason"] = (f"The bends say the camera clock is {abs(best['offset_s']):.1f} s "
                                f"{'fast' if best['offset_s'] < 0 else 'slow'} against GPS (measured offset "
                                f"{best['offset_s']:+.1f} s, correlation {best['correlation']:.2f}). Find out why. If the "
                                f"camera clock really was wrong, set camera.clock_correction_s to {best['offset_s']:+.1f} "
                                "in the manifest and run again.")
    return result
