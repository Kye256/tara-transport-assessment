"""Stage 3: the road is cut out of the track at the limits a person gives, and every pass is checked against it."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from condition import cli, frames, reference
from condition.manifest import load_manifest

from acceptance.stage02 import helpers as s2
from acceptance.stage03 import helpers as h

V, PSI = h.road()
TRACK = h.drive(V, PSI)
DRIVEN = float(s2.distance(V)[-1])           # metres in the whole filmed drive, about 2.7 km
START, END = 210.0, DRIVEN - 340.0           # where the road really starts and ends along it


def _line(start_m: float = START, end_m: float | None = END, track=TRACK, right_m: float = 0.0):
    args = h.point_at(V, PSI, start_m, right_m) + (h.point_at(V, PSI, end_m, right_m) if end_m is not None else ())
    return reference.build_centreline(track, *args)


def _where(line, along_m: float) -> float:
    """Chainage the line gives to the place ``along_m`` metres along the drive."""
    ch, off = line.project(*h.point_at(V, PSI, along_m))
    assert off[0] < 1.0
    return float(ch[0])


# --- the road's limits ---------------------------------------------------------------------------

def test_chainage_zero_is_at_the_start_point_not_at_the_end_of_the_track():
    line = _line()
    assert line.length_m == pytest.approx(END - START, abs=2.0)
    assert _where(line, START) == pytest.approx(0.0, abs=2.0)
    assert _where(line, START + 1000) == pytest.approx(1000.0, abs=2.0)
    assert _where(line, END) == pytest.approx(END - START, abs=2.0)


def test_the_cut_is_written_down():
    info = _line().limits
    assert info["track_length_m"] == pytest.approx(DRIVEN, abs=2.0)
    assert info["length_m"] == pytest.approx(END - START, abs=2.0)
    assert info["trimmed_before_start_m"] == pytest.approx(START, abs=2.0)
    assert info["trimmed_after_end_m"] == pytest.approx(DRIVEN - END, abs=2.0)
    assert info["start_point_to_track_m"] < 1.0 and info["end_point_to_track_m"] < 1.0
    assert info["end"] == "road_end"


def test_a_point_marked_beside_the_road_cuts_at_the_nearest_place_on_it():
    line = _line(right_m=20.0)                               # marked on a map, 20 m off the wheel track
    assert _where(line, START + 50) == pytest.approx(50.0, abs=5.0)
    assert line.length_m == pytest.approx(END - START, abs=10.0)
    assert line.limits["start_point_to_track_m"] == pytest.approx(20.0, abs=2.0)


def test_the_track_may_have_been_driven_from_the_far_end():
    line = _line(track=h.drive(V, PSI, backwards=True))
    assert _where(line, START) == pytest.approx(0.0, abs=2.0)
    assert _where(line, START + 1000) == pytest.approx(1000.0, abs=2.0)
    assert line.limits["trimmed_before_start_m"] == pytest.approx(START, abs=2.0)


def test_without_an_end_point_the_road_runs_to_the_end_of_the_track_and_says_so():
    line = _line(end_m=None)
    assert line.length_m == pytest.approx(DRIVEN - START, abs=2.0)
    assert line.limits["end"] == "end of track"
    assert line.limits["end_point_to_track_m"] is None and line.limits["trimmed_after_end_m"] == pytest.approx(0, abs=1)


@pytest.mark.parametrize("which, word", [("start", "chainage_origin"), ("end", "road_end")])
def test_a_limit_far_from_the_track_is_an_error(which, word):
    start, end = h.point_at(V, PSI, START), h.point_at(V, PSI, END)
    far = h.point_at(V, PSI, START if which == "start" else END, right_m=400.0)
    with pytest.raises(ValueError, match=word) as e:
        reference.build_centreline(TRACK, *(far if which == "start" else start), *(far if which == "end" else end))
    assert " m " in str(e.value)                              # the message says how far off it is


def test_start_and_end_at_the_same_place_is_an_error():
    with pytest.raises(ValueError):
        reference.build_centreline(TRACK, *h.point_at(V, PSI, START), *h.point_at(V, PSI, START + 1))


def test_the_limits_survive_saving_and_loading(tmp_path):
    line = _line()
    reference.save_centreline(line, tmp_path / "centreline.json")
    assert reference.load_centreline(tmp_path / "centreline.json").limits == line.limits


def test_the_manifest_takes_an_optional_road_end(tmp_path):
    path = h.write_survey(tmp_path, *h.road(20), start_m=20, end_m=120)
    m = load_manifest(path)
    assert m.end_lat is not None and m.end_lon is not None
    text = path.read_text()
    path.write_text(text[:text.index("road_end:")] + "road_end:\n  lat: 0.35\n" + text[text.index("road_name:"):])
    with pytest.raises(ValueError, match="lon"):
        load_manifest(path)
    path.write_text(text[:text.index("road_end:")] + text[text.index("road_name:"):])
    m = load_manifest(path)
    assert m.end_lat is None and m.end_lon is None


# --- how each pass sits on the line ------------------------------------------------------------------

def _rows(track, line=None):
    line = line or _line()
    rows = reference.pass_agreement(line, track, 100)
    assert [r["section_index"] for r in rows] == list(range(int(np.ceil(line.length_m / 100))))
    assert all(set(r) == {"section_index", "section_id", "status", "coverage", "direction", "lateral_m", "points"}
               for r in rows)
    return rows


def test_the_pass_that_made_the_line_agrees_with_it():
    rows = _rows(TRACK)
    assert rows[0]["section_id"] == "0+000" and rows[12]["section_id"] == "1+200"
    full = rows[:-1]                                          # the last section is shorter than 100 m
    assert all(r["status"] == "ok" and r["direction"] == "increasing" for r in full)
    assert all(abs(r["lateral_m"]) <= 0.5 and r["coverage"] >= 0.9 and r["points"] >= 5 for r in full)


def test_track_outside_the_limits_is_not_counted_in_the_end_sections():
    # The approach before the start bends away; if it were folded into 0+000 its points would pile up there.
    rows = _rows(TRACK)
    typical = np.median([r["points"] for r in rows[1:-1]])
    assert rows[0]["points"] <= 2 * typical
    assert abs(rows[0]["lateral_m"]) <= 0.5


def test_a_second_pass_in_the_other_lane_going_the_other_way():
    rows = _rows(h.drive(V, PSI, right_m=-3.5, backwards=True))
    full = rows[:-1]
    assert all(r["status"] == "ok" and r["direction"] == "decreasing" for r in full)
    assert all(r["lateral_m"] == pytest.approx(-3.5, abs=1.0) for r in full)      # negative is left of the line


def test_a_pass_that_covers_part_of_the_road_is_not_covered_elsewhere():
    rows = _rows(h.drive(V, PSI, from_m=START + 1000))
    assert all(r["status"] == "not_covered" and r["lateral_m"] is None and r["direction"] is None
               for r in rows[:9])
    assert all(r["coverage"] == 0 for r in rows[:9])
    assert all(r["status"] == "ok" for r in rows[11:-1])


def test_a_gps_dropout_is_not_bridged():
    d = s2.distance(V)
    inside = [k for k in range(len(V)) if START + 500 < d[k] < START + 900]
    rows = _rows(h.drive(V, PSI, drop=range(inside[0], inside[-1] + 1)))
    assert all(r["status"] == "not_covered" for r in rows[6:8])                   # 0+600 and 0+700 lie wholly inside
    assert all(r["status"] == "ok" for r in rows[:4] + rows[10:-1])


def test_a_pass_that_leaves_the_line_is_flagged_where_it_does():
    d = s2.distance(V)
    track = [dict(p) for p in TRACK]
    for k, p in enumerate(track):
        if START + 1000 <= d[k] < START + 1300:                                   # a diversion 25 m to the right
            p["lat"], p["lon"] = h.point_at(V, PSI, float(d[k]), right_m=25.0)
    rows = _rows(track, _line())                                                  # the line itself came from TRACK
    assert [r["status"] for r in rows[10:13]] == ["off_line"] * 3
    assert all(r["lateral_m"] == pytest.approx(25.0, abs=3.0) for r in rows[10:13])
    assert all(r["status"] == "ok" for r in rows[:9] + rows[14:-1])


def test_a_pass_on_another_road_covers_nothing():
    v, psi = h.road(seed=5)
    east = [dict(p, lon=p["lon"] + 0.05) for p in h.drive(v, psi)]                # about 5.5 km away
    assert all(r["status"] == "not_covered" and r["points"] == 0 for r in _rows(east))


# --- the whole run ----------------------------------------------------------------------------------

def _survey(tmp_path, with_second: bool):
    v, psi = h.road(150)
    driven = float(s2.distance(v)[-1])
    start, end = 200.0, driven - 150.0
    second = h.drive(v, psi, right_m=-3.5, backwards=True, start=h.T0.replace(hour=9), from_m=start + 300)
    return h.write_survey(tmp_path, v, psi, start, end, second_pass=second if with_second else None), driven, start, end


def test_the_reference_stage_writes_the_cut_and_a_row_for_every_pass_and_section(tmp_path):
    manifest, driven, start, end = _survey(tmp_path, with_second=True)
    assert cli.main(["reference", str(manifest)]) == 0        # GPS only: the second pass needs no clips here
    out = tmp_path / "out"

    info = json.loads((out / "reference.json").read_text())
    assert info["length_m"] == pytest.approx(end - start, abs=2.0)
    assert info["trimmed_before_start_m"] == pytest.approx(start, abs=2.0)
    assert info["trimmed_after_end_m"] == pytest.approx(driven - end, abs=2.0)
    assert info["primary_pass"] == "first" and info["sections"] == int(np.ceil((end - start) / 100))
    assert set(info["passes"]) == {"first", "second"}
    assert set(info["passes"]["second"]) == {"ok", "off_line", "not_covered"}
    assert info["passes"]["second"]["not_covered"] >= 2

    table = list(csv.DictReader(open(out / "pass_agreement.csv")))
    assert {r["pass_id"] for r in table} == {"first", "second"}
    assert len(table) == 2 * info["sections"]
    blank = [r for r in table if r["pass_id"] == "second" and r["status"] == "not_covered"]
    assert blank and all(r["lateral_m"] == "" and r["direction"] == "" for r in blank)      # empty, not zero
    assert len(json.loads((out / "sections.geojson").read_text())["features"]) == info["sections"]


def test_frames_are_cut_only_inside_the_limits_and_numbered_from_the_start(tmp_path):
    manifest, driven, start, end = _survey(tmp_path, with_second=False)
    assert cli.main(["all", str(manifest)]) == 0
    out = tmp_path / "out"
    rows = frames.read_frames_csv(out / "frames.csv")
    assert all(0 <= float(r["target_chainage_m"]) <= end - start for r in rows)
    ok = [r for r in rows if r["status"] == "ok"]
    assert len(ok) >= 0.95 * len(rows)
    for r in ok:
        frame = cv2.imread(str(out / r["frame_path"]))
        taken_at = s2.chainage_from(frame, driven)                                # metres along the filmed drive
        assert abs(taken_at - (start + float(r["target_chainage_m"]))) <= 25, r


def test_a_limit_far_from_the_track_stops_the_run(tmp_path, capsys):
    v, psi = h.road(60)
    manifest = h.write_survey(tmp_path, v, psi, 50, 300)
    text = manifest.read_text()
    lat, lon = h.point_at(v, psi, 300, right_m=500.0)
    manifest.write_text(text[:text.index("road_end:")] + f"road_end:\n  lat: {lat}\n  lon: {lon}\n"
                        + text[text.index("road_name:"):])
    assert cli.main(["reference", str(manifest)]) != 0
    assert "road_end" in capsys.readouterr().err
    assert not (tmp_path / "out" / "centreline.json").exists()


@pytest.mark.skipif(not os.environ.get("TARA_SURVEY_DIR"), reason="TARA_SURVEY_DIR is not set: real-survey check skipped")
def test_real_survey_reference():
    """Namungoona-Kakiri, 10 Dec 2026. GPS only: no clip is read, so this takes seconds.

    The road's real limits are private and are not in this repository. The limits used here are
    places on the track itself, found by distance.
    """
    from video.gps_utils import parse_gpx_folder
    root = Path(os.environ["TARA_SURVEY_DIR"])
    outbound, ret = (parse_gpx_folder(str(g)) for g in sorted((root / "gpx").glob("*.gpx")))
    last = ret[-1]                                            # the return pass ends at the Namungoona end
    whole = reference.build_centreline(ret, last["lat"], last["lon"])
    assert whole.length_m == pytest.approx(32_470, abs=100)
    assert whole.limits["trimmed_before_start_m"] <= 5

    (lat0,), (lon0,) = whole.locate(210.0)
    (lat1,), (lon1,) = whole.locate(30_810.0)
    line = reference.build_centreline(ret, lat0, lon0, lat1, lon1)
    assert line.length_m == pytest.approx(30_600, abs=10)
    assert line.limits["trimmed_before_start_m"] == pytest.approx(210, abs=10)

    own = reference.pass_agreement(line, ret, 100)
    assert len(own) == 306
    assert all(r["status"] == "ok" and r["direction"] == "decreasing" and abs(r["lateral_m"]) <= 1 for r in own)

    other = reference.pass_agreement(line, outbound, 100)
    covered = [r for r in other if r["status"] != "not_covered"]
    off = [r for r in covered if r["status"] == "off_line"]
    lateral = np.array([r["lateral_m"] for r in covered])
    print(f"outbound: {len(covered)} of {len(other)} sections covered, {len(off)} off the line; lateral median "
          f"{np.median(lateral):+.1f} m, 5th to 95th percentile {np.percentile(lateral, 5):+.1f} to "
          f"{np.percentile(lateral, 95):+.1f} m; off the line at {[r['section_id'] for r in off]}")
    assert len(covered) >= 200                                # it covers about 26 of the 30.6 km
    assert all(r["direction"] == "increasing" for r in covered)
