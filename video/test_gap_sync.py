"""Check: section geometry follows each clip's own start time across recording gaps.

Run: venv/bin/python -m video.test_gap_sync
"""
from datetime import datetime, timedelta, timezone

from video.video_map import frames_to_condition_geojson


def main() -> None:
    """Two clips 30 min apart; the second clip's section must sit on 14:30 trackpoints."""
    t0 = datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc)  # 14:00 EAT
    # 1 trackpoint/s for an hour, lon advances 0.0001 deg/s (~11 m/s)
    tps = [{"lat": 0.4, "lon": 32.0 + i * 1e-4, "ele": 0, "time": t0 + timedelta(seconds=i)} for i in range(3600)]
    frames = []
    for start, cond, cum in (("2026-12-10 14:00:00", "good", 0), ("2026-12-10 14:30:00", "poor", 60)):
        for k in (0, 30):
            i = int((datetime.strptime(start, "%Y-%m-%d %H:%M:%S") - datetime(2026, 12, 10, 14)).total_seconds()) + k
            frames.append({"frame_index": len(frames), "timestamp_sec": cum + k, "clip_time_sec": k, "video_start_time": start,
                           "lat": 0.4, "lon": 32.0 + i * 1e-4,
                           "assessment": {"condition_class": cond, "surface_type": "paved", "iri_estimate": 5}})
    gj = frames_to_condition_geojson(frames, trackpoints=tps, video_start_time="2026-12-10 14:00:00")
    poor = [f for f in gj["features"] if f["properties"].get("condition_class") == "poor"]
    assert poor, gj
    lons = [c[0] for c in poor[0]["geometry"]["coordinates"]]
    # 14:30 -> index 1800 -> lon 32.18; cumulative bug would put it at ~32.006
    assert min(lons) > 32.17, lons[:5]
    print("OK: gap-sync check passed")


if __name__ == "__main__":
    main()
