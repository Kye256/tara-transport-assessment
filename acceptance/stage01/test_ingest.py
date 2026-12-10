"""Stage 1: point the tool at a survey folder; get an inventory and a draft manifest; bad clips set aside."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from condition import cli, ingest
from condition.manifest import load_manifest
from condition.sync import SyncError

from acceptance.stage01.helpers import T_A, T_B, UTC_OFFSET, clip_name, write_clip, write_truncated


def _run(folder: dict, out: Path, extra: list[str] | None = None) -> int:
    return cli.main(["ingest", str(folder["clips"]), *map(str, folder["gpx"]),
                     "--utc-offset-hours", str(UTC_OFFSET), "--out", str(out), *(extra or [])])


def _report(out: Path) -> dict:
    return json.loads((out / "ingest.json").read_text())


def _files(report: dict) -> dict[str, dict]:
    return {f["name"]: f for f in report["files"]}


def test_clips_are_assigned_to_passes_and_clutter_is_listed_with_reasons(survey_folder, tmp_path):
    bad = write_truncated(survey_folder["clips"], T_B + timedelta(minutes=5)).name  # after both passes
    out = tmp_path / "out"
    assert _run(survey_folder, out) == 0
    rep = _report(out)
    assert rep["utc_offset_hours"] == UTC_OFFSET
    p1, p2 = rep["passes"]                                   # in time order
    assert (p1["id"], p2["id"]) == ("pass_1", "pass_2")
    assert p1["clips"] == sorted(survey_folder["names"]["a"])
    assert p2["clips"] == sorted(survey_folder["names"]["b"])
    assert Path(p1["gpx"]).name == "2026-12-10 10_00_00.gpx"
    assert p1["length_km"] == pytest.approx(0.6, abs=0.02) and p2["length_km"] == pytest.approx(0.9, abs=0.02)
    assert (p1["primary"], p2["primary"]) == (False, True)   # the longest pass defines chainage
    files = _files(rep)
    assert len(files) == 9                                    # every file in the folder is accounted for
    for n in survey_folder["names"]["a"]:
        assert files[n]["pass"] == "pass_1" and files[n]["readable"] is True
    for n in survey_folder["names"]["other"]:
        assert files[n]["pass"] is None and files[n]["readable"] is True and "outside" in files[n]["reason"]
    assert files[bad]["readable"] is False and files[bad]["pass"] is None and "unreadable" in files[bad]["reason"]
    assert files[survey_folder["names"]["a"][0]]["duration_s"] == pytest.approx(30, abs=1)
    assert files[bad]["duration_s"] is None


def test_unreadable_clip_inside_a_pass_stops_the_run(survey_folder, tmp_path, capsys):
    # Replace the middle clip of pass B with a truncated file of the same name.
    middle = survey_folder["clips"] / sorted(survey_folder["names"]["b"])[1]
    middle.unlink()
    bad = write_truncated(survey_folder["clips"], T_B + timedelta(seconds=30)).name
    assert _run(survey_folder, tmp_path / "out") != 0
    assert bad in capsys.readouterr().err
    assert not (tmp_path / "out" / "survey.draft.yaml").exists()


def test_gap_between_clips_inside_a_pass_is_reported(survey_folder, tmp_path):
    (survey_folder["clips"] / sorted(survey_folder["names"]["b"])[1]).unlink()   # 30 s of pass B has no video
    out = tmp_path / "out"
    assert _run(survey_folder, out) == 0                     # a gap is reported, not fatal
    p1, p2 = _report(out)["passes"]
    assert p1["gaps"] == []
    (gap,) = p2["gaps"]
    assert gap["after"] == sorted(survey_folder["names"]["b"])[0]
    assert gap["seconds"] == pytest.approx(30, abs=1.5)


def test_no_overlap_means_wrong_clock_offset_and_says_so(survey_folder, tmp_path, capsys):
    rc = cli.main(["ingest", str(survey_folder["clips"]), *map(str, survey_folder["gpx"]),
                   "--utc-offset-hours", "8", "--out", str(tmp_path / "out")])
    assert rc != 0 and "utc-offset-hours" in capsys.readouterr().err


def test_draft_manifest_needs_a_person_then_loads(survey_folder, tmp_path):
    out = tmp_path / "out"
    assert _run(survey_folder, out) == 0
    draft = out / "survey.draft.yaml"
    text = draft.read_text()
    for field in ("survey_id", "road_name", "surface_type", "chainage_origin"):
        assert field in text
    with pytest.raises(ValueError):
        load_manifest(draft)                                 # nothing is guessed for the person
    d = yaml.safe_load(text)
    assert d["camera"]["utc_offset_hours"] == UTC_OFFSET
    assert [p["id"] for p in d["passes"]] == ["pass_1", "pass_2"]
    d.update(survey_id="t", road_name="T", surface_type="paved_asphalt", chainage_origin={"lat": 0.35, "lon": 32.5})
    draft.write_text(yaml.safe_dump(d))
    m = load_manifest(draft)
    assert m.primary_pass.id == "pass_2"
    assert all(p.clips_dir == survey_folder["clips"].resolve() for p in m.passes)
    assert m.primary_pass.gpx == survey_folder["gpx"][1].resolve()


def test_pass_clips_skips_unreadable_outside_and_raises_inside(survey_folder):
    from video.gps_utils import parse_gpx_folder
    tps = parse_gpx_folder(str(survey_folder["gpx"][1]))
    write_truncated(survey_folder["clips"], T_B + timedelta(minutes=5))
    clips = ingest.pass_clips(survey_folder["clips"], UTC_OFFSET, tps)
    assert sorted(Path(c.path).name for c in clips) == sorted(survey_folder["names"]["b"])
    write_truncated(survey_folder["clips"], T_B + timedelta(seconds=45))   # starts inside pass B
    with pytest.raises(SyncError, match=clip_name(T_B + timedelta(seconds=45))):
        ingest.pass_clips(survey_folder["clips"], UTC_OFFSET, tps)


def test_a_file_with_no_time_in_its_name_is_listed_not_fatal(survey_folder, tmp_path):
    write_clip(survey_folder["clips"], T_A, 1).rename(survey_folder["clips"] / "holiday.mp4")
    write_clip(survey_folder["clips"], T_A, 30)              # put the pass A clip back
    out = tmp_path / "out"
    assert _run(survey_folder, out) == 0
    f = _files(_report(out))["holiday.mp4"]
    assert f["pass"] is None and "no time in filename" in f["reason"]


@pytest.mark.skipif(not os.environ.get("TARA_SURVEY_DIR"), reason="TARA_SURVEY_DIR is not set: real-footage check skipped")
def test_real_survey_inventory(tmp_path):
    """Namungoona-Kakiri, 10 Dec 2026. TARA_SURVEY_DIR holds clips/ and gpx/ (the two survey GPX files only)."""
    root = Path(os.environ["TARA_SURVEY_DIR"])
    gpx = sorted((root / "gpx").glob("*.gpx"))
    assert len(gpx) == 2, "gpx/ must hold exactly the outbound and return files"
    out = tmp_path / "out"
    assert cli.main(["ingest", str(root / "clips"), *map(str, gpx), "--utc-offset-hours", "3", "--out", str(out)]) == 0
    rep = _report(out)
    outbound, ret = rep["passes"]
    assert len(outbound["clips"]) + len(ret["clips"]) == 96
    assert ret["primary"] and ret["length_km"] == pytest.approx(32.5, abs=0.3)
    assert outbound["length_km"] == pytest.approx(26.1, abs=0.3)
    bad = _files(rep)["2026_12_10_160800_00.MP4"]
    assert bad["readable"] is False and bad["pass"] is None
    # The camera really stopped recording twice on the outbound pass (clip lengths checked with ffprobe):
    # 143842 runs 54.2 s and the next clip starts at 14:39:54; 144154 runs 36.9 s and the next at 14:43:01.
    assert ret["gaps"] == []
    assert [(g["after"], round(g["seconds"])) for g in outbound["gaps"]] == [
        ("2026_12_10_143842_00.MP4", 18), ("2026_12_10_144154_00.MP4", 30)]
