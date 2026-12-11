"""Stage 2: the camera clock is used as it is, once the bends in the road have confirmed it against GPS."""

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

LONG = 1800  # seconds: a half-hour pass


def _pass(seconds: int = LONG, **kw):
    return h.speeds(seconds, **kw), h.heading(seconds)


@pytest.mark.parametrize("fast_s", [0, 1, -1])
def test_a_clock_that_agrees_with_gps_is_confirmed(fast_s):
    v, psi = _pass()
    r = clock.check_clock(*h.yaw(v, psi, fast_s), h.track(v, psi))
    assert r["status"] == "confirmed", r
    assert r["measured_offset_s"] == pytest.approx(-fast_s, abs=0.5)   # reported, never applied
    assert 0 < r["correlation"] <= 1
    assert 0 < r["margin"] <= 1                               # how far the best match stands above the next best
    assert r["reason"] == ""


@pytest.mark.parametrize("fast_s", [7, -12, 60])
def test_a_clear_disagreement_is_reported_with_its_size(fast_s):
    v, psi = _pass()
    r = clock.check_clock(*h.yaw(v, psi, fast_s), h.track(v, psi))
    assert r["status"] == "disagrees", r
    assert r["measured_offset_s"] == pytest.approx(-fast_s, abs=0.5)
    assert "clock_correction_s" in r["reason"]                # the message says what a person can do about it


@pytest.mark.parametrize("gain", [0.01, 1.0, 300.0])
def test_the_scale_of_the_camera_signal_does_not_matter(gain):
    v, psi = _pass()
    r = clock.check_clock(*h.yaw(v, psi, 0.5, gain=gain), h.track(v, psi))
    assert r["status"] == "confirmed" and r["measured_offset_s"] == pytest.approx(-0.5, abs=0.5)


def test_a_gps_dropout_does_not_spoil_the_check():
    v, psi = _pass()
    r = clock.check_clock(*h.yaw(v, psi, 0), h.track(v, psi, drop=range(200, 230)))
    assert r["status"] == "confirmed" and r["measured_offset_s"] == pytest.approx(0, abs=0.5)


def test_a_short_clean_pass_is_confirmed():
    v, psi = _pass(240)
    r = clock.check_clock(*h.yaw(v, psi, 0, noise=0.5), h.track(v, psi))
    assert r["status"] == "confirmed", r


def _unconfirmed(r: dict) -> None:
    assert r["status"] == "unconfirmed", r
    assert r["measured_offset_s"] is None                     # no number that could be mistaken for a measurement
    assert isinstance(r["reason"], str) and r["reason"]


def test_a_short_noisy_pass_is_unconfirmed():
    v, psi = _pass(120)
    _unconfirmed(clock.check_clock(*h.yaw(v, psi, 0, noise=3.0), h.track(v, psi)))


def test_a_straight_road_is_unconfirmed():
    v, psi = h.speeds(LONG), h.straight(LONG)
    _unconfirmed(clock.check_clock(*h.yaw(v, psi, 0), h.track(v, psi)))


def test_video_from_another_drive_is_unconfirmed():
    v = h.speeds(LONG)
    _unconfirmed(clock.check_clock(*h.yaw(v, h.heading(LONG, seed=99), 0), h.track(v, h.heading(LONG))))


def test_an_error_beyond_the_search_range_is_unconfirmed():
    v, psi = _pass()
    _unconfirmed(clock.check_clock(*h.yaw(v, psi, 300), h.track(v, psi)))


def test_too_little_video_is_unconfirmed():
    v, psi = _pass()
    t, y = h.yaw(v, psi, 0)
    _unconfirmed(clock.check_clock(t[:200], y[:200], h.track(v, psi)))   # 20 seconds


def test_a_clock_that_jumps_during_the_pass_is_not_confirmed():
    v, psi = _pass()
    t, y = h.yaw(v, psi, 0)
    t = np.where(t - t[0] >= LONG / 2, t + 15, t)             # the clock jumps 15 s half way through
    assert clock.check_clock(t, y, h.track(v, psi))["status"] != "confirmed"


def _clock(out: Path) -> dict:
    return json.loads((out / "sync.json").read_text())["passes"]["only"]["clock"]


def _frames_in_place(out: Path, v, tolerance_m: float) -> None:
    rows = frames.read_frames_csv(out / "frames.csv")
    ok = [r for r in rows if r["status"] == "ok"]
    assert len(ok) >= 0.95 * len(rows)
    length = float(h.distance(v)[-1])
    for r in ok:
        frame = cv2.imread(str(out / r["frame_path"]))
        assert frame.shape[:2] == (h.H, h.W)
        assert abs(h.chainage_from(frame, length) - float(r["target_chainage_m"])) <= tolerance_m, r


def test_a_confirmed_clock_is_used_as_it_is(tmp_path):
    v, psi = h.speeds(150, stop=None, floor=2.0), h.heading(150)
    manifest = h.write_survey(tmp_path, v, psi, clock_fast_s=0)
    assert cli.main(["all", str(manifest)]) == 0
    assert _clock(tmp_path / "out")["status"] == "confirmed"
    _frames_in_place(tmp_path / "out", v, 25)


def test_a_disagreement_stops_the_run_until_a_person_enters_a_correction(tmp_path, capsys):
    v, psi = h.speeds(150, stop=None, floor=2.0), h.heading(150)
    manifest = h.write_survey(tmp_path, v, psi, clock_fast_s=10)
    assert cli.main(["all", str(manifest)]) != 0
    assert "clock_correction_s" in capsys.readouterr().err
    c = _clock(tmp_path / "out")
    assert c["status"] == "disagrees" and c["measured_offset_s"] == pytest.approx(-10, abs=0.5)
    assert not (tmp_path / "out" / "frames.csv").exists()
    # Accepting an unconfirmed clock is not a way round a clear disagreement.
    assert cli.main(["all", str(manifest), "--accept-unconfirmed-clock"]) != 0
    assert not (tmp_path / "out" / "frames.csv").exists()
    # A person who has found out why writes the correction into the manifest. The software never does.
    text = manifest.read_text()
    assert "clock_correction_s" not in text
    manifest.write_text(text.replace("camera:\n", "camera:\n  clock_correction_s: -10\n", 1))
    assert cli.main(["all", str(manifest)]) == 0
    report = json.loads((tmp_path / "out" / "sync.json").read_text())
    assert report["clock_correction_s"] == -10
    c = _clock(tmp_path / "out")
    assert c["status"] == "confirmed" and c["measured_offset_s"] == pytest.approx(0, abs=0.5)
    # Uncorrected, a 10 s error puts frames about 90 m from their target.
    _frames_in_place(tmp_path / "out", v, 25)


def test_an_unconfirmed_clock_stops_the_run_unless_a_person_accepts_it(tmp_path, capsys):
    manifest = h.write_survey(tmp_path, h.speeds(90, stop=None, floor=2.0), h.straight(90), clock_fast_s=0)
    assert cli.main(["all", str(manifest)]) != 0
    assert "--accept-unconfirmed-clock" in capsys.readouterr().err
    assert _clock(tmp_path / "out")["status"] == "unconfirmed"         # the finding is still written down
    assert not (tmp_path / "out" / "frames.csv").exists()
    assert cli.main(["all", str(manifest), "--accept-unconfirmed-clock"]) == 0
    c = _clock(tmp_path / "out")
    assert c["status"] == "unconfirmed" and c["measured_offset_s"] is None and c["accepted_unconfirmed"] is True
    assert (tmp_path / "out" / "frames.csv").exists()


def test_frames_refuse_to_run_without_a_clock_result(tmp_path, capsys):
    manifest = h.write_survey(tmp_path, h.speeds(150, stop=None, floor=2.0), h.heading(150), clock_fast_s=0)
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
    """Namungoona-Kakiri, 10 Dec 2026. The camera takes its time from the phone, and a check by eye agreed."""
    root = Path(os.environ["TARA_SURVEY_DIR"])
    gpx = sorted((root / "gpx").glob("*.gpx"))
    assert len(gpx) == 2
    from video.gps_utils import parse_gpx_folder
    from condition import ingest
    for g in gpx:
        tps = parse_gpx_folder(str(g))
        clips = ingest.pass_clips(root / "clips", 3, tps)
        r = clock.check_clock(*clock.yaw_series(clips), tps)
        print(g.name, r)
        assert r["status"] == "confirmed", r
