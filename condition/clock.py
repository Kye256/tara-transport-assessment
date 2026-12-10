"""Clock sync: measure how far the camera clock is from the GPS clock.

Video motion rises and falls with vehicle speed. Sliding the motion series
against GPS speed and finding where they agree best gives the clock offset.
``offset_s`` is the number of seconds to add to a time taken from a clip
filename to get GPS time: a camera clock 7 s fast gives ``offset_s = -7``.

An offset is only reported when it can be trusted. Otherwise the result is
``unverified``, ``offset_s`` is None and ``reason`` says why.
"""

from __future__ import annotations

import cv2
import numpy as np

from condition.sync import Clip, SyncError
from config.parameters import (
    CLOCK_AGREE_S,
    CLOCK_FLOW_PAIRS_PER_S,
    CLOCK_MAX_GPS_GAP_S,
    CLOCK_MIN_CORRELATION,
    CLOCK_MIN_OVERLAP_S,
    CLOCK_MIN_PIECES,
    CLOCK_MIN_SPEED_SD_MPS,
    CLOCK_MOTION_WIDTH_PX,
    CLOCK_SAMPLE_HZ,
    CLOCK_SEARCH_S,
    CLOCK_WINDOW_S,
)
from video.gps_utils import haversine


def _small_grey(frame: np.ndarray) -> np.ndarray:
    """A small grey copy of a frame, for measuring motion only. Never used to judge condition."""
    h = max(2, int(round(frame.shape[0] * CLOCK_MOTION_WIDTH_PX / frame.shape[1])))
    return cv2.cvtColor(cv2.resize(frame, (CLOCK_MOTION_WIDTH_PX, h)), cv2.COLOR_BGR2GRAY)


def _road_motion(a: np.ndarray, b: np.ndarray) -> float:
    """Mean optical-flow magnitude (pixels) between two small grey frames, in the lower middle where the road is."""
    flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 21, 3, 5, 1.1, 0)
    h, w = a.shape
    return float(np.linalg.norm(flow[int(0.45 * h): int(0.9 * h), w // 4: 3 * w // 4], axis=2).mean())


def motion_series(clips: list[Clip]) -> tuple[np.ndarray, np.ndarray]:
    """Filename-clock epoch times and motion strength (pixels per second), CLOCK_SAMPLE_HZ times a second.

    Motion is measured between pairs of consecutive frames, about
    CLOCK_FLOW_PAIRS_PER_S pairs a second, and averaged over each sample
    period. Frames are shrunk to small grey copies here on purpose: this
    measures motion only and is never used to judge condition.
    """
    times: list[float] = []
    motion: list[float] = []
    for clip in clips:
        cap = cv2.VideoCapture(clip.path)
        period = max(2, int(round(clip.fps / CLOCK_SAMPLE_HZ)))       # frames per sample
        every = max(1, int(round(clip.fps / CLOCK_FLOW_PAIRS_PER_S)))  # a pair starts every this many frames
        i, previous, bucket = 0, None, []
        try:
            while cap.grab():
                starts, ends = i % every == 0, previous is not None
                if starts or ends:
                    ok, frame = cap.retrieve()
                    if not ok:
                        break
                    grey = _small_grey(frame)
                    if ends:
                        bucket.append(_road_motion(previous, grey))
                    previous = grey if starts else None
                i += 1
                if i % period == 0 and bucket:
                    times.append(clip.start_utc + (i - period / 2.0) / clip.fps)
                    motion.append(float(np.mean(bucket)) * clip.fps)
                    bucket = []
        finally:
            cap.release()
    return np.array(times), np.array(motion)


def gps_speed(trackpoints: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Speed (m/s) between consecutive fixes, timed at the middle of each interval.

    Intervals longer than CLOCK_MAX_GPS_GAP_S are left out, so a dropout shows
    as a hole in the times and is never bridged.
    """
    tps = [tp for tp in trackpoints if tp.get("time") is not None]
    t = np.array([tp["time"].timestamp() for tp in tps])
    if len(t) < 2:
        raise SyncError("sync: GPX has fewer than 2 timed trackpoints")
    d = np.array([haversine(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(tps, tps[1:])])
    dt = np.diff(t)
    ok = (dt > 0) & (dt <= CLOCK_MAX_GPS_GAP_S)
    return ((t[:-1] + t[1:]) / 2.0)[ok], d[ok] / dt[ok]


def _rank(x: np.ndarray) -> np.ndarray:
    """Ranks of the values, for a rank correlation."""
    r = np.empty(len(x))
    r[np.argsort(x, kind="stable")] = np.arange(len(x))
    return r


def _best_offset(t: np.ndarray, m: np.ndarray, gt: np.ndarray, gv: np.ndarray) -> dict | None:
    """The offset at which motion follows GPS speed best, or None when no offset can be scored.

    Returns offset_s, correlation, speed_sd and at_edge (the best offset is the
    first or last one searched).
    """
    if len(t) < 4 or len(gt) < 2:
        return None
    step = float(np.median(np.diff(t)))
    lags = np.arange(-CLOCK_SEARCH_S, CLOCK_SEARCH_S + 1e-9, 1.0 / CLOCK_SAMPLE_HZ)
    cors = np.full(len(lags), np.nan)
    sds = np.zeros(len(lags))
    for k, lag in enumerate(lags):
        q = t + lag
        idx = np.clip(np.searchsorted(gt, q), 1, len(gt) - 1)
        valid = ((q >= gt[0]) & (q <= gt[-1])
                 & (np.minimum(np.abs(q - gt[idx - 1]), np.abs(gt[idx] - q)) <= CLOCK_MAX_GPS_GAP_S))
        if valid.sum() * step < CLOCK_MIN_OVERLAP_S:
            continue
        speed, seen = np.interp(q[valid], gt, gv), m[valid]
        if speed.std() < 1e-6 or seen.std() < 1e-9:
            continue
        cors[k] = np.corrcoef(_rank(seen), _rank(speed))[0, 1]
        sds[k] = speed.std()
    if np.all(np.isnan(cors)):
        return None
    k = int(np.nanargmax(cors))
    offset = float(lags[k])
    at_edge = k in (0, len(lags) - 1)
    if not at_edge and not np.isnan(cors[k - 1]) and not np.isnan(cors[k + 1]):
        a, b, c = cors[k - 1], cors[k], cors[k + 1]
        if a - 2 * b + c < 0:  # refine below the search step with a parabola through the peak
            offset += 0.5 * (a - c) / (a - 2 * b + c) / CLOCK_SAMPLE_HZ
    return {"offset_s": offset, "correlation": float(cors[k]), "speed_sd": float(sds[k]), "at_edge": at_edge}


def _answers(best: dict | None) -> bool:
    """A piece gives an answer when its match is strong, its speed varies, and it is inside the search range."""
    return (best is not None and best["correlation"] >= CLOCK_MIN_CORRELATION
            and best["speed_sd"] >= CLOCK_MIN_SPEED_SD_MPS and not best["at_edge"])


def estimate_offset(times: np.ndarray, motion: np.ndarray, trackpoints: list[dict]) -> dict:
    """Measure the clock offset of one pass.

    ``times`` are filename-clock epoch seconds and ``motion`` a strength that
    rises with speed. Returns status ('verified' or 'unverified'), offset_s
    (None unless verified), correlation, windows (the pass in pieces, each with
    start_utc, offset_s and correlation) and reason.
    """
    times, motion = np.asarray(times, dtype=float), np.asarray(motion, dtype=float)
    gt, gv = gps_speed(trackpoints)
    result = {"status": "unverified", "offset_s": None, "correlation": None, "windows": [], "reason": ""}
    whole = _best_offset(times, motion, gt, gv)
    if whole is None:
        result["reason"] = (f"Under {CLOCK_MIN_OVERLAP_S:.0f} s of video overlaps GPS speed within "
                            f"{CLOCK_SEARCH_S:.0f} s either way, or speed or motion does not vary at all.")
        return result
    result["correlation"] = round(whole["correlation"], 3)

    n = max(1, int((times[-1] - times[0]) // CLOCK_WINDOW_S))
    edges = np.linspace(times[0], np.nextafter(times[-1], np.inf), n + 1)
    for a, b in zip(edges, edges[1:]):
        piece = (times >= a) & (times < b)
        best = _best_offset(times[piece], motion[piece], gt, gv)
        result["windows"].append({
            "start_utc": float(a),
            "offset_s": round(best["offset_s"], 2) if _answers(best) else None,
            "correlation": round(best["correlation"], 3) if best is not None else None,
        })
    got = [w["offset_s"] for w in result["windows"] if w["offset_s"] is not None]

    if whole["speed_sd"] < CLOCK_MIN_SPEED_SD_MPS:
        result["reason"] = (f"Speed varies too little to tell one offset from another "
                            f"(sd {whole['speed_sd']:.2f} m/s). Check the clock by eye at a landmark.")
    elif whole["correlation"] < CLOCK_MIN_CORRELATION:
        result["reason"] = (f"Video motion does not follow GPS speed at any offset within {CLOCK_SEARCH_S:.0f} s "
                            f"(best correlation {whole['correlation']:.2f}). The clips and GPX may not belong together.")
    elif whole["at_edge"]:
        result["reason"] = (f"The best offset is at the edge of the {CLOCK_SEARCH_S:.0f} s search range, "
                            "so the true offset may be larger. Check camera.utc_offset_hours.")
    elif len(got) < min(CLOCK_MIN_PIECES, n):
        result["reason"] = (f"Only {len(got)} of {n} parts of the pass give an answer; "
                            f"{min(CLOCK_MIN_PIECES, n)} are needed.")
    elif max(abs(g - whole["offset_s"]) for g in got) > CLOCK_AGREE_S:
        result["reason"] = (f"Parts of the pass disagree by more than {CLOCK_AGREE_S} s "
                            f"(whole pass {whole['offset_s']:.1f} s, parts {got}). The clock may have jumped or drifted.")
    else:
        result.update(status="verified", offset_s=round(whole["offset_s"], 2))
    return result
