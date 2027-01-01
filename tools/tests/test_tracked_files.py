"""Tests for the guard that keeps survey material out of the public repository."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools import tracked_files

REPO = Path(__file__).resolve().parents[2]


def _repo(tmp_path: Path, names: list[str]) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", "--", *names], check=True)
    return tmp_path


@pytest.mark.parametrize("name", [
    "clip.mp4", "data/NamungoonaKakiri/norm/2026_12_10_143842_00.MP4", "a/b/track.gpx",
    "Track.GPX", "frames/f_0001.jpg", "x.JPEG", "work/ingest.json", "work/sync.json",
    "store-manifest.json", "survey.yaml", "survey.draft.yaml", "gps_pass_1.csv",
    "video_pass_2.csv", "condition-signals/readme.txt", "out/sheet.png", ".env",
    ".env.local", "data/surveys/notes.txt", "route.kml",
    "data/uganda_roads_unra.geojson", "data/uganda_schools.geojson",
    "data/subcounty_population.json", "data/GoU_Data/ShapeFiles/x.shp",
    # Engine outputs copied out of out/: the first five carry real coordinates.
    "centreline.json", "work/sections.geojson", "frames.csv", "section_frames.csv", "track.csv",
    "reference.json", "pass_agreement.csv", "coverage.json", "ratings.jsonl", "run.json",
    "checksums.sha256", "sheets/sections/0_100.html",
    # Survey files under another name, and other formats.
    "kakiri.yaml", "condition/kakiri.yml", "docs/0_100.html", "docs/Centreline.JSON", "data/new_road.geojson",
    "data/videos/new_survey/cache/pipeline_1.json",
    "data/videos/matugga_kiteezi/cache/pipeline_e92d8a5ab54a.json", "points.xlsx", "track.gpkg", "survey.zip",
    "clip.webm", "clip.m4v", "frames/0001.png", "frame.webp", "frame.heic",
    # Keys.
    "key.pem", "service-account.json", "id.key", "cert.p12",
])
def test_survey_material_is_refused(tmp_path: Path, name: str) -> None:
    found = tracked_files.violations(_repo(tmp_path, [name]))
    assert len(found) == 1 and found[0].startswith(name + ": ")


def test_ordinary_files_pass(tmp_path: Path) -> None:
    names = ["app.py", "condition/survey.example.yaml", "docs/screenshots/CBA.png",
             "data/uganda_main_roads.geojson", "condition/method/recap_flexible.yaml",
             "condition/consensus_rules.yaml", ".claude/settings.json", ".github/workflows/ci.yml",
             "docs/build/built.txt", "output/report.py"]
    assert tracked_files.violations(_repo(tmp_path, names)) == []


def test_large_file_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tracked_files, "MAX_BYTES", 0)
    assert tracked_files.violations(_repo(tmp_path, ["notes.txt"])) == ["notes.txt: larger than 0 MB"]


def test_untracked_files_are_not_reported(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ["app.py"])
    (repo / "clip.mp4").write_bytes(b"x")
    assert tracked_files.violations(repo) == []


def test_outside_a_git_repository_it_raises(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        tracked_files.tracked_files(tmp_path)


def test_this_repository_is_clean() -> None:
    assert tracked_files.violations(REPO) == []
