"""Phase 0 and 1 checks on a synthetic survey. No API calls."""

from __future__ import annotations

import json
import shutil

import cv2
import numpy as np
import pytest
import yaml

from condition import cli, clock, frames, reference, sync, views
from condition.manifest import Crop, load_manifest
from condition.tests import conftest as syn
from video.gps_utils import parse_gpx_folder


def test_manifest_rejects_missing_and_ambiguous(tmp_path, survey):
    good = yaml.safe_load(survey.read_text())
    for mutate, word in [
        (lambda d: d.pop("surface_type"), "surface_type"),
        (lambda d: d["camera"].pop("utc_offset_hours"), "utc_offset_hours"),
        (lambda d: d["passes"][1].update(primary=True), "primary"),
        (lambda d: d["passes"][1].update(id="return"), "unique"),
    ]:
        d = yaml.safe_load(yaml.safe_dump(good))
        mutate(d)
        p = tmp_path / "bad.yaml"
        p.write_text(yaml.safe_dump(d))
        with pytest.raises(ValueError, match=word):
            load_manifest(p)


def test_sections_are_fixed_length_and_shared(survey):
    m = load_manifest(survey)
    line = reference.build_centreline(parse_gpx_folder(str(m.primary_pass.gpx)), m.origin_lat, m.origin_lon)
    assert line.length_m == pytest.approx(syn.LENGTH_M, abs=1.0)
    feats = reference.sections_geojson(line, 100)["features"]
    assert [f["properties"]["section_id"] for f in feats] == ["0+000", "0+100", "0+200", "0+300", "0+400"]
    assert all(f["properties"]["length_m"] == pytest.approx(100, abs=1.0) for f in feats)
    # A line built from the pass driven the other way gets the same chainage, because of the origin.
    other = reference.build_centreline(parse_gpx_folder(str(m.passes[1].gpx)), m.origin_lat, m.origin_lon)
    ch, off = other.project(syn.LAT0 + 250 / syn.M_PER_DEG, syn.LON0)
    assert ch[0] == pytest.approx(250, abs=1.0) and off[0] < 1.0


def test_clock_is_measured_on_good_and_late_clips(survey, tmp_path):
    m = load_manifest(survey)
    p = m.primary_pass
    tps = parse_gpx_folder(str(p.gpx))
    good = clock.estimate_offset(*clock.motion_series(sync.probe_clips(p.clips_dir, m.camera.utc_offset_hours)), tps)
    assert good["status"] == "verified" and abs(good["offset_s"]) <= 1
    # A clip named 10 s late: the camera clock is 10 s fast, so 10 s must be taken off.
    syn.write_video(tmp_path / "late", syn.T_OUT, reverse=False, clock_error_s=10)
    late = clock.estimate_offset(*clock.motion_series(sync.probe_clips(tmp_path / "late", m.camera.utc_offset_hours)), tps)
    assert late["status"] == "verified" and late["offset_s"] == pytest.approx(-10, abs=1)
    # Wrong time zone in the manifest: the video is nowhere near the GPX, which is an error, not a guess.
    with pytest.raises(sync.SyncError, match="utc_offset_hours"):
        sync.clips_for_pass(sync.probe_clips(p.clips_dir, 3), tps)


def test_passes_can_share_one_clips_folder(survey, tmp_path):
    root = survey.parent
    both = tmp_path / "both"
    both.mkdir()
    for d in ("clips_return", "clips_outbound"):
        for f in (root / d).iterdir():
            shutil.copy(f, both / f.name)
    d = yaml.safe_load(survey.read_text())
    for ps in d["passes"]:
        ps["clips_dir"], ps["gpx"] = str(both), str(root / ps["gpx"])
    d["out_dir"] = str(tmp_path / "out")
    p = tmp_path / "survey.yaml"
    p.write_text(yaml.safe_dump(d))
    assert cli.main(["all", str(p)]) == 0
    cov = json.load(open(tmp_path / "out" / "coverage.json"))
    assert cov["return"]["ok"] == 50 and cov["outbound"]["ok"] == 39
    rep = json.load(open(tmp_path / "out" / "sync.json"))["passes"]
    assert all(len(v["clips"]) == 1 and v["clock"]["status"] == "verified" for v in rep.values())


def test_views_never_resample_and_enforce_budget():
    frame = np.arange(2160 * 3840 * 3, dtype=np.uint8).reshape(2160, 3840, 3)
    crop = Crop(x=632, y=700, width=2576, height=1456)
    v = views.carriageway_view(frame, crop)
    assert v.shape == (1456, 2576, 3) and np.array_equal(v, frame[700:2156, 632:3208])
    assert views.visual_tokens(2576, 1456) == 4784
    with pytest.raises(views.OversizedView):
        views.carriageway_view(frame, None)  # a whole 4K frame would be downscaled by the API
    with pytest.raises(views.OversizedView):
        views.carriageway_view(frame, Crop(0, 0, 2576, 1500))
    with pytest.raises(ValueError):
        views.carriageway_view(frame, Crop(3000, 0, 2576, 1456))
    assert views.carriageway_view(frame[:1080, :1920], None).shape == (1080, 1920, 3)


def test_full_run_extracts_right_frames_and_reports_gaps(survey):
    m = load_manifest(survey)
    shutil.rmtree(m.out_dir, ignore_errors=True)
    assert cli.main(["all", str(survey)]) == 0
    rows = frames.read_frames_csv(m.out_dir / "frames.csv")
    assert len(rows) == 2 * 50  # one target per 10 m, per pass
    ret = [r for r in rows if r["pass_id"] == "return"]
    out = [r for r in rows if r["pass_id"] == "outbound"]
    assert all(r["status"] == "ok" for r in ret)
    # The outbound GPS dropped out for 10 s (100 m of driving): those targets are reported, not interpolated.
    gap = [r for r in out if r["status"] == "no_gps"]
    assert len(gap) == 11 and all(300 <= float(r["target_chainage_m"]) <= 410 for r in gap)  # fixes at 410 m and 300 m
    assert {r["section_id"] for r in ret} == {r["section_id"] for r in out}
    for r in ret + [r for r in out if r["status"] == "ok"]:
        full = cv2.imread(str(m.out_dir / r["frame_path"]))
        view = cv2.imread(str(m.out_dir / r["view_path"]))
        assert full.shape[:2] == (syn.H, syn.W) and view.shape[:2] == (120, syn.W)  # native size, cropped only
        # The grey patch says where the frame was really taken: within 15 m of the target
        # (the measured clock offset carries a small error).
        got_m = (float(full[:, : syn.W // 4].mean()) - 20) / 200 * syn.LENGTH_M
        assert abs(got_m - float(r["target_chainage_m"])) <= 15, r
    cov = json.load(open(m.out_dir / "coverage.json"))
    assert cov["return"]["ok"] == 50 and cov["outbound"]["no_gps"] == len(gap)
    assert json.load(open(m.out_dir / "sync.json"))["passes"]["return"]["clock"]["status"] == "verified"
    assert (m.out_dir / "sheets" / "index.html").exists()
    assert (m.out_dir / "sheets" / "return" / "0_200.jpg").exists()


def test_late_clip_is_corrected_and_frames_land_in_place(survey, tmp_path):
    d = yaml.safe_load(survey.read_text())
    late = syn.write_video(tmp_path / "late", syn.T_OUT, reverse=False, clock_error_s=10).parent
    d["passes"] = [{"id": "return", "clips_dir": str(late), "gpx": str(survey.parent / "return.gpx"), "primary": True}]
    d["out_dir"] = str(tmp_path / "out")
    p = tmp_path / "survey.yaml"
    p.write_text(yaml.safe_dump(d))
    assert cli.main(["all", str(p)]) == 0
    c = json.load(open(tmp_path / "out" / "sync.json"))["passes"]["return"]["clock"]
    assert c["status"] == "verified" and c["offset_s"] == pytest.approx(-10, abs=1)
    rows = frames.read_frames_csv(tmp_path / "out" / "frames.csv")
    assert len(rows) == 50 and all(r["status"] == "ok" for r in rows)
    for r in rows:
        full = cv2.imread(str(tmp_path / "out" / r["frame_path"]))
        got_m = (float(full[:, : syn.W // 4].mean()) - 20) / 200 * syn.LENGTH_M
        assert abs(got_m - float(r["target_chainage_m"])) <= 15, r
