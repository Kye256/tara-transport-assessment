"""GPX parsing and GPS-to-frame matching utilities."""

import math
import os
import xml.etree.ElementTree as ET
from bisect import bisect_left
from datetime import datetime, timedelta, timezone

from config.parameters import VIDEO_GPS_MAX_GAP_S, VIDEO_GPS_TOLERANCE_S


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return distance in metres between two GPS coordinates."""
    R = 6_371_000  # Earth radius in metres
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_gpx(gpx_path: str) -> list[dict]:
    """Parse a GPX file of any version: trackpoints with lat, lon, elevation, time.

    A time with no zone is UTC, as the GPX standard says: https://www.topografix.com/GPX/1/1/

    Raises:
        ValueError: the file has no trackpoints.
    """
    tree = ET.parse(gpx_path)
    root = tree.getroot()

    trackpoints = []
    for trkpt in root.iterfind(".//{*}trkpt"):
        lat = float(trkpt.attrib["lat"])
        lon = float(trkpt.attrib["lon"])

        ele_el = trkpt.find("{*}ele")
        elevation = float(ele_el.text) if ele_el is not None else None

        time_el = trkpt.find("{*}time")
        time_obj = None
        if time_el is not None:
            ts = time_el.text.replace("Z", "+00:00")
            time_obj = datetime.fromisoformat(ts)
            if time_obj.tzinfo is None:
                time_obj = time_obj.replace(tzinfo=timezone.utc)

        trackpoints.append({
            "lat": lat,
            "lon": lon,
            "elevation": elevation,
            "time": time_obj,
        })

    if not trackpoints:
        raise ValueError(f"no trackpoints in {gpx_path}")
    return trackpoints


def parse_gpx_folder(gpx_path: str) -> list[dict]:
    """Parse all GPX files in a directory, combine trackpoints chronologically.

    Args:
        gpx_path: path to a single .gpx file or a directory containing .gpx files.

    Returns: combined list of trackpoints sorted by time.
    """
    if os.path.isfile(gpx_path):
        return parse_gpx(gpx_path)

    if not os.path.isdir(gpx_path):
        raise FileNotFoundError(f"GPX path not found: {gpx_path}")

    gpx_files = sorted(
        f for f in os.listdir(gpx_path)
        if f.lower().endswith(".gpx")
    )

    if not gpx_files:
        raise FileNotFoundError(f"No GPX files found in: {gpx_path}")

    print(f"  Found {len(gpx_files)} GPX files in {gpx_path}")

    all_trackpoints = []
    for gpx_file in gpx_files:
        full_path = os.path.join(gpx_path, gpx_file)
        tps = parse_gpx(full_path)
        all_trackpoints.extend(tps)
        print(f"    {gpx_file}: {len(tps)} trackpoints")

    # Sort by time (None times go to end)
    all_trackpoints.sort(key=lambda tp: tp["time"].timestamp() if tp["time"] else float("inf"))
    return all_trackpoints


def get_trackpoints_between(
    trackpoints: list[dict],
    start_epoch: float,
    end_epoch: float,
) -> list[list[float]]:
    """Get all GPX trackpoints between two timestamps as [lon, lat] coordinates.

    Returns all trackpoints whose time falls between start_epoch and end_epoch
    (inclusive), as [lon, lat] pairs suitable for GeoJSON coordinates.

    This is critical for building dense LineStrings that follow the actual road
    rather than drawing straight lines between frame GPS points.

    Args:
        trackpoints: list of trackpoint dicts from parse_gpx / parse_gpx_folder,
            each containing 'lat', 'lon', and 'time' (datetime) keys.
        start_epoch: start of the time window (seconds since Unix epoch, inclusive).
        end_epoch: end of the time window (seconds since Unix epoch, inclusive).

    Returns:
        List of [lon, lat] pairs (GeoJSON coordinate order) for every trackpoint
        whose timestamp falls within the window.  Empty list if none match.
    """
    coords: list[list[float]] = []
    for tp in trackpoints:
        t = tp.get("time")
        if t is None:
            continue
        ts = t.timestamp()
        if start_epoch <= ts <= end_epoch:
            coords.append([tp["lon"], tp["lat"]])
    return coords


def match_frames_to_gps(
    frames: list[dict],
    trackpoints: list[dict],
    video_start_time: str = None,
    utc_offset_hours: int = 3,
) -> list[dict]:
    """Match each frame to a GPS coordinate by timestamp interpolation.

    Args:
        frames: output from extract_frames()
        trackpoints: output from parse_gpx()
        video_start_time: local time string "2026-02-12 14:18:00" (optional)
        utc_offset_hours: local timezone offset from UTC (Uganda = 3)

    Returns: frames list with added lat, lon, elevation keys. All three are None for a frame
        taken when the track has no position (see position_at).
    """
    timed = [tp for tp in trackpoints if tp["time"] is not None]
    if not timed:
        for frame in frames:
            frame["lat"] = frame["lon"] = frame["elevation"] = None
        return frames

    tz_local = timezone(timedelta(hours=utc_offset_hours))

    # Determine video start in UTC
    if video_start_time:
        local_dt = datetime.strptime(video_start_time, "%Y-%m-%d %H:%M:%S")
        local_dt = local_dt.replace(tzinfo=tz_local)
        start_utc = local_dt.astimezone(timezone.utc)
    else:
        # Use first trackpoint time (already UTC) + offset as approximate start
        start_utc = timed[0]["time"]

    start_epoch = start_utc.timestamp()

    for frame in frames:
        frame_epoch = start_epoch + frame["timestamp_sec"]
        frame["lat"], frame["lon"], frame["elevation"] = position_at(frame_epoch, timed) or (None, None, None)

    return frames


def position_at(
    target_epoch: float,
    trackpoints: list[dict],
) -> tuple[float, float, float | None] | None:
    """Position on the track at a moment, or None where the track does not cover it.

    Args:
        target_epoch: seconds since the Unix epoch.
        trackpoints: parse_gpx output that all carry a time, sorted by time.

    Returns:
        (lat, lon, elevation), or None when the moment is outside the track, or inside a hole in it, by
        more than VIDEO_GPS_TOLERANCE_S.
    """
    after = bisect_left(trackpoints, target_epoch, key=lambda tp: tp["time"].timestamp())
    sides = trackpoints[max(after - 1, 0):after + 1]
    if not sides:
        return None
    nearest = min(sides, key=lambda tp: abs(tp["time"].timestamp() - target_epoch))
    start, end = sides[0]["time"].timestamp(), sides[-1]["time"].timestamp()

    if start <= target_epoch <= end and end - start <= VIDEO_GPS_MAX_GAP_S:
        frac = (target_epoch - start) / (end - start) if end > start else 0.0
        before, later = sides[0], sides[-1]
        ele = None
        if before["elevation"] is not None and later["elevation"] is not None:
            ele = before["elevation"] + frac * (later["elevation"] - before["elevation"])
        return (before["lat"] + frac * (later["lat"] - before["lat"]),
                before["lon"] + frac * (later["lon"] - before["lon"]), ele)

    if abs(nearest["time"].timestamp() - target_epoch) <= VIDEO_GPS_TOLERANCE_S:
        return nearest["lat"], nearest["lon"], nearest["elevation"]
    return None
