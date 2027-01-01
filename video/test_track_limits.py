"""Rated length stops at the rated frames, and only frames on the GPS track get a position.

All positions here are made up.
"""
from datetime import datetime, timedelta, timezone

import pytest

from video import video_pipeline
from video.gps_utils import haversine, match_frames_to_gps
from video.video_map import frames_to_condition_geojson

EAT = timezone(timedelta(hours=3))
START = datetime(2030, 1, 1, 9, 0, tzinfo=EAT)
STEP = 1e-4  # degrees of longitude a second, about 11 m


def track(seconds, first=0, every=1):
    """A straight eastward track, one point every `every` seconds, starting `first` seconds after START."""
    return [{"lat": 0.0, "lon": 10 + s * STEP, "elevation": None,
             "time": (START + timedelta(seconds=s)).astimezone(timezone.utc)}
            for s in range(first, first + seconds + 1, every)]


def km(seconds):
    return haversine(0.0, 10.0, 0.0, 10.0 + seconds * STEP) / 1000


def rated(seconds, condition="good"):
    return {"frame_index": seconds, "timestamp_sec": seconds, "lat": 0.0, "lon": 10 + seconds * STEP,
            "assessment": {"condition_class": condition, "surface_type": "paved", "iri_estimate": 4,
                           "distress_types": []}}


def lengths(frames, points):
    found = frames_to_condition_geojson(frames, trackpoints=points, video_start_time="2030-01-01 09:00:00")
    return [f["properties"]["length_km"] for f in found["features"]]


# --- Length ---

def test_length_stops_at_the_first_and_last_rated_frame():
    frames = [rated(s) for s in range(100, 141, 5)]
    assert sum(lengths(frames, track(300))) == pytest.approx(km(40), abs=0.011)


def test_length_reaches_rated_frames_that_fall_between_sparse_track_points():
    frames = [rated(s) for s in range(104, 137, 4)]
    assert sum(lengths(frames, track(300, every=10))) == pytest.approx(km(32), abs=0.011)


def test_neighbouring_sections_meet_without_a_hole_or_overlap():
    frames = [rated(s, "good" if s < 160 else "poor") for s in range(100, 221, 5)]
    found = lengths(frames, track(400, every=7))
    assert len(found) == 2
    assert sum(found) == pytest.approx(km(120), abs=0.021)


def test_road_not_filmed_between_two_sections_is_not_counted():
    frames = [rated(s, "good") for s in range(100, 161, 5)] + [rated(s, "poor") for s in range(460, 521, 5)]
    assert sum(lengths(frames, track(700))) == pytest.approx(km(120), abs=0.021)


# --- Position ---

def frames_at(*seconds):
    return [{"frame_index": i, "timestamp_sec": s} for i, s in enumerate(seconds)]


def test_frames_before_and_after_the_track_get_no_position():
    frames = match_frames_to_gps(frames_at(0, 100, 150, 300), track(100, first=80), "2030-01-01 09:00:00")
    assert [f["lat"] is None for f in frames] == [True, False, False, True]
    assert [f["lon"] is None for f in frames] == [True, False, False, True]


def test_a_frame_a_moment_outside_the_track_keeps_the_end_position():
    frames = match_frames_to_gps(frames_at(78, 181), track(100, first=80), "2030-01-01 09:00:00")
    assert [f["lon"] for f in frames] == pytest.approx([10 + 80 * STEP, 10 + 180 * STEP])


def test_a_frame_in_a_long_hole_in_the_track_gets_no_position():
    points = track(100) + track(100, first=3600)
    frames = match_frames_to_gps(frames_at(50, 1800, 3650), points, "2030-01-01 09:00:00")
    assert [f["lat"] is None for f in frames] == [False, True, False]


def test_position_between_unevenly_spaced_points_is_interpolated():
    points = [p for p in track(12) if round((p["lon"] - 10) / STEP) in (0, 10, 12)]
    frame, = match_frames_to_gps(frames_at(8), points, "2030-01-01 09:00:00")
    assert frame["lon"] == pytest.approx(10 + 8 * STEP)


# --- The whole run ---

@pytest.fixture
def run(monkeypatch, tmp_path):
    def go(points, clips, **options):
        frames = []
        for name, start in clips:
            for s in range(0, 41, 5):
                frames.append({"frame_index": len(frames), "timestamp_sec": len(frames) * 5, "clip_time_sec": s,
                               "clip_filename": name, "video_start_time": start, "image_base64": ""})
        for name, _ in clips:
            (tmp_path / name).write_bytes(b"")
        monkeypatch.setattr(video_pipeline, "extract_frames", lambda *a, **k: frames)
        monkeypatch.setattr(video_pipeline, "parse_gpx_folder", lambda *a: points)
        path = tmp_path if len(clips) > 1 else tmp_path / clips[0][0]
        return video_pipeline.run_pipeline(str(path), "track.gpx", use_mock=True, **options)
    return go


ON = ("2030_01_01_090140_00.MP4", "2030-01-01 09:01:40")
OFF = ("2030_01_01_120000_00.MP4", "2030-01-01 12:00:00")


@pytest.mark.parametrize("options", [{"frame_interval_meters": 25}, {}])
def test_a_clip_off_the_track_stops_before_any_frame_is_rated(run, monkeypatch, options):
    monkeypatch.setattr(video_pipeline, "assess_road", lambda *a, **k: pytest.fail("frames were sent for rating"))
    result = run(track(300), [OFF], **options)
    assert result["error"] is True
    assert "GPS track" in result["message"]


@pytest.mark.parametrize("options", [{"frame_interval_meters": 25}, {}])
def test_when_one_clip_is_off_the_track_it_is_left_out_and_named(run, options):
    result = run(track(300), [ON, OFF], **options)
    assert {f["clip_filename"] for f in result["frames"]} == {ON[0]}
    assert any(OFF[0] in w and "9 of 9" in w for w in result["warnings"])
    assert not any(ON[0] in w for w in result["warnings"])


def test_a_clip_with_no_start_time_is_reported_as_assumed(run):
    result = run(track(300), [("clip.mp4", None)], frame_interval_meters=25)
    assert any("start time" in w for w in result["warnings"])


def test_a_later_clip_with_no_start_time_is_reported_as_assumed(run):
    result = run(track(300), [ON, ("clip.mp4", None)], frame_interval_meters=25)
    assert [w for w in result["warnings"] if "start time" in w and "clip.mp4" in w]


def test_reported_distance_is_the_rated_length_not_the_whole_track(run):
    result = run(track(3000), [ON], frame_interval_meters=25)
    assert "warnings" not in result
    assert result["metadata"]["total_distance_km"] == pytest.approx(km(40), abs=0.02)
    assert result["panel_data"]["total_distance_km"] == pytest.approx(km(40), abs=0.02)
    assert result["metadata"]["gps_track_km"] == pytest.approx(km(3000), abs=0.02)


@pytest.mark.parametrize("metadata, warned", [({}, True), ({"length_basis": "rated_frames"}, False)])
def test_a_saved_result_from_before_the_length_fix_says_so(monkeypatch, tmp_path, metadata, warned):
    saved = tmp_path / "saved.json"
    saved.write_text(video_pipeline.json.dumps({"metadata": metadata, "equity_narrative": ""}))
    monkeypatch.setattr(video_pipeline, "_get_cache_path", lambda *a: str(saved))
    result = video_pipeline.run_pipeline("clip.mp4", "track.gpx")
    assert any("too high" in w for w in result.get("warnings", [])) is warned
