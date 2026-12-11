"""Stage 4: frames are placed by the road they show, extreme frames are flagged, and sheets put the passes side by side."""

from __future__ import annotations

import csv
import json
import os
import re
from pathlib import Path

import cv2
import numpy as np
import pytest

from condition import cli, contact, frames, reference
from condition.manifest import load_manifest

from acceptance.stage02 import helpers as s2
from acceptance.stage03 import helpers as h

V, PSI = h.road()
D = s2.distance(V)
START, END = 210.0, float(D[-1]) - 340.0
AHEAD = 12.0


def _line():
    return reference.build_centreline(h.drive(V, PSI), *h.point_at(V, PSI, START), *h.point_at(V, PSI, END))


def _second_when_at(along_m: float, backwards: bool = False) -> float:
    """Seconds after the pass began at which the vehicle was ``along_m`` metres along the first drive."""
    s = float(np.interp(along_m, D, np.arange(len(V))))
    return (len(V) - 1 - s) if backwards else s


# --- where a frame is taken -------------------------------------------------------------------------

@pytest.mark.parametrize("backwards", [False, True])
def test_a_frame_is_taken_when_the_camera_shows_the_target_not_when_the_vehicle_is_on_it(backwards):
    track = h.drive(V, PSI, right_m=-3.5 if backwards else 0.0, backwards=backwards)
    targets = frames.passing_times(_line(), track, 10, 100, view_ahead_m=AHEAD)
    assert all(t.time_utc is not None for t in targets)       # the track runs on past both ends, so none is lost
    for t in targets[::7]:
        vehicle = t.chainage_m + AHEAD if backwards else t.chainage_m - AHEAD     # behind the target, the way it drives
        assert t.vehicle_chainage_m == pytest.approx(vehicle, abs=0.1)
        assert t.direction == ("decreasing" if backwards else "increasing")
        assert t.time_utc - h.T0.timestamp() == pytest.approx(_second_when_at(START + vehicle, backwards), abs=0.4)


def test_with_no_view_ahead_the_vehicle_is_on_the_target():
    targets = frames.passing_times(_line(), h.drive(V, PSI), 10, 100)
    assert all(t.vehicle_chainage_m == pytest.approx(t.chainage_m, abs=0.01) for t in targets)
    t = targets[40]
    assert t.time_utc - h.T0.timestamp() == pytest.approx(_second_when_at(START + t.chainage_m), abs=0.4)


def test_the_manifest_takes_an_optional_view_ahead(tmp_path):
    path = h.write_survey(tmp_path, *h.road(20), start_m=20, end_m=120)
    assert load_manifest(path).camera.view_ahead_m is None    # absent is absent, not zero
    path.write_text(path.read_text().replace("camera:\n", f"camera:\n  view_ahead_m: {AHEAD}\n", 1))
    assert load_manifest(path).camera.view_ahead_m == AHEAD


# --- flags ------------------------------------------------------------------------------------------

def _picture(kind: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    grey = cv2.GaussianBlur(rng.integers(40, 215, (270, 480), dtype=np.uint8), (0, 0), 1.2).astype(np.float32)
    grey = (grey - 127) * rng.uniform(0.7, 1.3) + 127 + rng.uniform(-25, 25)      # clean frames differ too
    if kind == "blurred":
        grey = cv2.GaussianBlur(grey, (0, 0), 9)
    elif kind == "dark":
        grey = grey * 0.08
    elif kind == "washed_out":
        grey = grey * 0.3 + 215
    return cv2.cvtColor(np.clip(grey, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def _labelled_rows() -> list[dict]:
    kinds = ["clean"] * 28 + ["blurred"] * 4 + ["dark"] * 4 + ["washed_out"] * 4
    rows = []
    for k, kind in enumerate(kinds):
        m = frames.view_metrics(_picture(kind, k))
        assert set(m) == {"sharpness", "brightness", "bright_share"}
        rows.append({"pass_id": "a", "status": "ok", "kind": kind, **m})
    return rows


def test_extreme_frames_are_flagged_and_clean_ones_are_not():
    rows = _labelled_rows()
    frames.flag_rows(rows)
    wrong = [r for r in rows if (r["flags"] != "") != (r["kind"] != "clean")
             or (r["kind"] != "clean" and r["kind"] not in r["flags"].split(";"))]
    assert len(rows) == 40 and len(wrong) <= 2, wrong
    assert all(set(r["flags"].split(";")) <= {"", "blurred", "dark", "washed_out"} for r in rows)


def test_rows_without_a_frame_get_no_flag_and_do_not_disturb_the_rest():
    rows = _labelled_rows()[:28] + [{"pass_id": "a", "status": s, "sharpness": "", "brightness": "", "bright_share": ""}
                                    for s in ("no_gps", "no_video", "unreadable")]
    frames.flag_rows(rows)
    assert all(r["flags"] == "" for r in rows)


def _section(pass_id: str, index: int, statuses: list[str], flags: list[str]) -> list[dict]:
    return [{"pass_id": pass_id, "section_index": index, "section_id": f"0+{index}00", "status": s, "flags": f}
            for s, f in zip(statuses, flags)]


def test_a_section_with_too_few_usable_frames_is_thin_and_says_why():
    rows = (_section("a", 0, ["ok"] * 10, [""] * 10)
            + _section("a", 1, ["ok"] * 7 + ["no_video"] * 3, ["", "", "", "", "", "dark", "dark;blurred"] + [""] * 3)
            + _section("a", 2, ["ok"] * 10, ["blurred"] * 4 + [""] * 6)
            + _section("b", 1, ["no_gps"] * 10, [""] * 10))
    table = {(r["pass_id"], r["section_index"]): r for r in frames.section_summary(rows)}
    assert len(table) == 4
    assert set(table["a", 0]) == {"pass_id", "section_index", "section_id", "targets", "ok", "flagged", "usable", "thin", "causes"}
    assert table["a", 0]["usable"] == 10 and table["a", 0]["thin"] is False and table["a", 0]["causes"] == ""
    one = table["a", 1]
    assert (one["targets"], one["ok"], one["flagged"], one["usable"], one["thin"]) == (10, 7, 2, 5, True)
    assert set(one["causes"].split(";")) == {"no_video:3", "dark:2", "blurred:1"}
    assert table["a", 2]["usable"] == 6 and table["a", 2]["thin"] is False        # 6 of 10 is enough
    assert table["b", 1]["usable"] == 0 and table["b", 1]["thin"] is True and table["b", 1]["causes"] == "no_gps:10"


# --- the whole run ----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def run(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage04")
    v, psi = h.road(150)
    driven = float(s2.distance(v)[-1])
    start, end = 200.0, driven - 150.0
    manifest = h.write_survey(root, v, psi, start, end)
    manifest.write_text(manifest.read_text().replace("camera:\n", f"camera:\n  view_ahead_m: {AHEAD}\n", 1))
    assert cli.main(["all", str(manifest)]) == 0
    return {"out": root / "out", "driven": driven, "start": start, "end": end,
            "rows": frames.read_frames_csv(root / "out" / "frames.csv")}


def test_the_frame_table_says_where_the_vehicle_was_and_what_was_measured(run):
    ok = [r for r in run["rows"] if r["status"] == "ok"]
    assert len(ok) >= 0.95 * len(run["rows"])
    for r in ok:
        assert float(r["vehicle_chainage_m"]) == pytest.approx(float(r["target_chainage_m"]) - AHEAD, abs=0.1)
        assert float(r["brightness"]) > 0 and 0 <= float(r["bright_share"]) <= 1 and r["flags"] == ""
        frame = cv2.imread(str(run["out"] / r["frame_path"]), cv2.IMREAD_UNCHANGED)
        assert frame.shape[:2] == (s2.H, s2.W) == (int(r["height"]), int(r["width"]))      # native, never resized
        taken_at = s2.chainage_from(frame, run["driven"])
        assert abs(taken_at - (run["start"] + float(r["vehicle_chainage_m"]))) <= 25, r


def test_the_run_writes_a_section_table_and_records_the_view_ahead(run):
    table = list(csv.DictReader(open(run["out"] / "section_frames.csv")))
    n = int(np.ceil((run["end"] - run["start"]) / 100))
    assert [int(r["section_index"]) for r in table] == list(range(n))
    assert all(r["pass_id"] == "first" and int(r["usable"]) <= int(r["ok"]) <= int(r["targets"]) for r in table)
    cov = json.loads((run["out"] / "coverage.json").read_text())["first"]
    assert cov["view_ahead_m"] == AHEAD and cov["flagged"] == 0
    assert cov["thin_sections"] == [r["section_id"] for r in table if r["thin"] == "True"]


def _links(page: Path) -> list[Path]:
    return [(page.parent / href).resolve() for href in re.findall(r"href='([^']+)'", page.read_text())]


def test_sheets_show_the_passes_side_by_side_with_flags_gaps_and_native_files(run, tmp_path):
    out = run["out"]
    rows = [dict(r) for r in run["rows"]]
    section = [r for r in rows if r["section_id"] == "0+200"]
    section[0]["flags"] = "dark"
    section[1].update(status="no_video", frame_path="", view_path="", flags="")
    for r in section[2:7]:
        r["flags"] = "blurred"                                 # with the two above, 0+200 is thin for this pass
    rows += [dict(r, pass_id="second") for r in run["rows"]]   # a second pass over the same road
    index = contact.build_sheets(rows, out)
    assert index == out / "sheets" / "index.html"

    page = out / "sheets" / "sections" / "0_200.html"
    text = page.read_text()
    assert "first" in text and "second" in text
    native = [p for p in _links(page) if out / "frames" in p.parents or out / "views" in p.parents]
    assert len(native) == 19 and all(p.exists() for p in native)                  # 10 targets, 2 passes, 1 gap
    assert "dark" in text and "blurred" in text and "no_video" in text
    for src in re.findall(r"src='([^']+)'", text):
        thumb = cv2.imread(str((page.parent / src).resolve()))
        assert thumb is not None and thumb.shape[1] <= 480                         # reduced copies are for people only
    assert cv2.imread(str(native[0])).shape[:2] == (s2.H, s2.W)                   # and the linked file is untouched

    front = index.read_text()
    sections = {r["section_id"] for r in rows}
    pages = {p.name for p in _links(index)}
    assert {s.replace("+", "_") + ".html" for s in sections} <= pages
    assert all((out / "sheets" / "sections" / p).exists() for p in pages if p.endswith(".html") and p != "index.html")
    thin = re.search(r"Thin sections(.*?)All sections", front, re.S).group(1)
    assert "0_200.html" in thin and "first" in thin and "blurred" in thin and "0_300.html" not in thin


def test_without_a_view_ahead_the_run_says_so_and_does_not_invent_one(tmp_path, capsys):
    v, psi = h.road(100)
    manifest = h.write_survey(tmp_path, v, psi, 50, 600)
    assert cli.main(["all", str(manifest)]) == 0
    assert "view_ahead_m" in capsys.readouterr().out
    assert json.loads((tmp_path / "out" / "coverage.json").read_text())["first"]["view_ahead_m"] is None
    rows = frames.read_frames_csv(tmp_path / "out" / "frames.csv")
    assert all(r["vehicle_chainage_m"] == r["target_chainage_m"] for r in rows if r["status"] == "ok")


@pytest.mark.skipif(not os.environ.get("TARA_SURVEY_DIR"), reason="TARA_SURVEY_DIR is not set: real-footage check skipped")
def test_real_survey_frames(tmp_path):
    """Namungoona-Kakiri, 10 Dec 2026: three sections from each pass, about 60 native frames.

    By eye, none of 420 sampled frames from this survey was blurred or badly exposed, so nearly
    none may be flagged. The limits are places on the track found by distance; the real ones are private.
    """
    from video.gps_utils import parse_gpx_folder
    from condition import ingest
    root = Path(os.environ["TARA_SURVEY_DIR"])
    tracks = [parse_gpx_folder(str(g)) for g in sorted((root / "gpx").glob("*.gpx"))]
    ret = tracks[1]
    whole = reference.build_centreline(ret, ret[-1]["lat"], ret[-1]["lon"])
    (lat0,), (lon0,) = whole.locate(210.0)
    (lat1,), (lon1,) = whole.locate(30_810.0)
    line = reference.build_centreline(ret, lat0, lon0, lat1, lon1)
    rows = []
    for pid, tps in zip(("outbound", "return"), tracks):
        clips = ingest.pass_clips(root / "clips", 3, tps)
        targets = [t for t in frames.passing_times(line, tps, 10, 100, view_ahead_m=11.0) if t.section_index in (120, 200, 280)]
        rows += frames.extract_pass(pid, clips, targets, None, tmp_path, 100, line)
    frames.flag_rows(rows)
    ok = [r for r in rows if r["status"] == "ok"]
    flagged = [r for r in ok if r["flags"]]
    print(f"{len(ok)} of {len(rows)} targets have a frame; {len(flagged)} flagged: "
          f"{[(r['pass_id'], r['section_id'], r['flags']) for r in flagged]}; sharpness "
          f"{min(float(r['sharpness']) for r in ok):.0f} to {max(float(r['sharpness']) for r in ok):.0f}; brightness "
          f"{min(float(r['brightness']) for r in ok):.0f} to {max(float(r['brightness']) for r in ok):.0f}")
    assert len(rows) == 60 and len(ok) >= 54
    assert all((int(r["width"]), int(r["height"])) == (1920, 1080) for r in ok)
    assert len(flagged) <= 3
    index = contact.build_sheets(rows, tmp_path)
    assert index.exists() and (tmp_path / "sheets" / "sections" / "20_000.html").exists()
