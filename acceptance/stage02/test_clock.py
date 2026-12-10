"""Stage 2: the camera clock is measured against GPS speed, applied when trusted, and never assumed."""

from __future__ import annotations

import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from condition import cli, clock, frames
from condition.manifest import load_manifest

from acceptance.stage02 import helpers as h

LONG = 600  # seconds: long enough for several windows


@pytest.mark.parametrize("fast_s", [0, 7, -12, 60])
def test_a_known_clock_error_is_measured(fast_s):
    v = h.speeds(LONG)
    r = clock.estimate_offset(*h.motion(v, fast_s), h.track(v))
    assert r["status"] == "verified", r
    assert r["offset_s"] == pytest.approx(-fast_s, abs=0.5)
    assert 0 < r["correlation"] <= 1
    assert len(r["windows"]) >= 3                             # the pass is checked piece by piece
    assert all(w["offset_s"] == pytest.approx(-fast_s, abs=1.5) for w in r["windows"] if w["offset_s"] is not None)
    assert all({"start_utc", "offset_s", "correlation"} <= set(w) for w in r["windows"])


@pytest.mark.parametrize("power,gain", [(1.0, 1.0), (0.4, 300.0), (1.6, 0.05)])
def test_motion_need_not_be_proportional_to_speed(power, gain):
    v = h.speeds(LONG)
    r = clock.estimate_offset(*h.motion(v, 5, power=power, gain=gain), h.track(v))
    assert r["status"] == "verified" and r["offset_s"] == pytest.approx(-5, abs=0.5)


def test_a_gps_dropout_does_not_spoil_the_measurement():
    v = h.speeds(LONG)
    r = clock.estimate_offset(*h.motion(v, -4), h.track(v, drop=range(200, 230)))
    assert r["status"] == "verified" and r["offset_s"] == pytest.approx(4, abs=0.5)


def _unverified(r: dict) -> None:
    assert r["status"] == "unverified", r
    assert r["offset_s"] is None                              # no number that could be mistaken for a measurement
    assert isinstance(r["reason"], str) and r["reason"]


def test_steady_speed_gives_no_answer():
    v = h.constant(LONG)
    _unverified(clock.estimate_offset(*h.motion(v, 0), h.track(v)))


def test_video_from_another_drive_gives_no_answer():
    _unverified(clock.estimate_offset(*h.motion(h.speeds(LONG, seed=99, stop=(300, 340)), 0), h.track(h.speeds(LONG))))


def test_an_error_beyond_the_search_range_gives_no_answer():
    v = h.speeds(LONG)
    _unverified(clock.estimate_offset(*h.motion(v, 300), h.track(v)))


def test_a_pass_whose_halves_disagree_gives_no_answer():
    v = h.speeds(LONG)
    t, m = h.motion(v, 0)
    t = np.where(t - t[0] >= LONG / 2, t + 15, t)             # the clock jumps 15 s half way through
    _unverified(clock.estimate_offset(t, m, h.track(v)))


def test_too_little_video_gives_no_answer():
    v = h.speeds(LONG)
    t, m = h.motion(v, 0)
    _unverified(clock.estimate_offset(t[:40], m[:40], h.track(v)))   # 20 seconds


def _clock(out: Path) -> dict:
    return json.loads((out / "sync.json").read_text())["passes"]["only"]["clock"]


def test_the_measured_offset_is_applied_when_frames_are_cut(tmp_path):
    v = h.speeds(150, stop=None, floor=2.0)
    manifest = h.write_survey(tmp_path, v, clock_fast_s=10)
    assert cli.main(["all", str(manifest)]) == 0
    c = _clock(tmp_path / "out")
    assert c["status"] == "verified" and c["offset_s"] == pytest.approx(-10, abs=0.5)
    rows = frames.read_frames_csv(tmp_path / "out" / "frames.csv")
    ok = [r for r in rows if r["status"] == "ok"]
    assert len(ok) >= 0.95 * len(rows)
    length = float(h.distance(v)[-1])
    for r in ok:
        frame = cv2.imread(str(tmp_path / "out" / r["frame_path"]))
        assert frame.shape[:2] == (h.H, h.W)
        # Uncorrected, a 10 s error puts frames about 90 m from their target.
        assert abs(h.chainage_from(frame, length) - float(r["target_chainage_m"])) <= 25, r


def test_an_unverified_clock_stops_the_run_unless_a_person_accepts_it(tmp_path, capsys):
    manifest = h.write_survey(tmp_path, h.constant(90), clock_fast_s=0)
    assert cli.main(["all", str(manifest)]) != 0
    assert "--accept-unverified-sync" in capsys.readouterr().err
    assert _clock(tmp_path / "out")["status"] == "unverified"          # the finding is still written down
    assert not (tmp_path / "out" / "frames.csv").exists()
    assert cli.main(["all", str(manifest), "--accept-unverified-sync"]) == 0
    c = _clock(tmp_path / "out")
    assert c["status"] == "unverified" and c["offset_s"] is None and c["accepted_unverified"] is True
    assert (tmp_path / "out" / "frames.csv").exists()


def test_frames_refuse_to_run_without_a_clock_result(tmp_path, capsys):
    manifest = h.write_survey(tmp_path, h.speeds(150, stop=None, floor=2.0), clock_fast_s=0)
    assert cli.main(["reference", str(manifest)]) == 0
    assert cli.main(["frames", str(manifest)]) != 0
    assert "sync" in capsys.readouterr().err
    assert not (tmp_path / "out" / "frames.csv").exists()


def test_the_old_stop_check_and_its_switch_are_gone(tmp_path):
    from condition import sync
    assert not hasattr(sync, "stop_check")
    with pytest.raises(SystemExit):
        cli.main(["sync", str(tmp_path / "survey.yaml"), "--skip-stop-check"])


@pytest.mark.skipif(not os.environ.get("TARA_SURVEY_DIR"), reason="TARA_SURVEY_DIR is not set: real-footage check skipped")
def test_real_survey_clock(tmp_path):
    """Namungoona-Kakiri, 10 Dec 2026. A check by eye at the Kakiri turnaround put the clock within 3 s."""
    root = Path(os.environ["TARA_SURVEY_DIR"])
    gpx = sorted((root / "gpx").glob("*.gpx"))
    assert len(gpx) == 2
    from video.gps_utils import parse_gpx_folder
    from condition import ingest
    for g in gpx:
        tps = parse_gpx_folder(str(g))
        clips = ingest.pass_clips(root / "clips", 3, tps)
        r = clock.estimate_offset(*clock.motion_series(clips), tps)
        print(g.name, {k: r[k] for k in ("status", "offset_s", "correlation", "reason")})
        assert r["status"] == "verified", r
        assert abs(r["offset_s"]) <= 3.0
