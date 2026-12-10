"""A synthetic survey folder shaped like the real one: two passes in one clips folder, plus clutter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from acceptance.stage01.helpers import T_A, T_B, write_clip, write_gpx


@pytest.fixture
def survey_folder(tmp_path) -> dict:
    """Clips for two passes in one folder, three clips from another month, and two GPX files."""
    clips = tmp_path / "clips"
    names = {"a": [], "b": [], "other": []}
    for k in range(2):
        names["a"].append(write_clip(clips, T_A + timedelta(seconds=30 * k), 30).name)
    for k in range(3):
        names["b"].append(write_clip(clips, T_B + timedelta(seconds=30 * k), 30).name)
    for k in range(3):
        old = datetime(2026, 3, 1, 9, 0, 0, tzinfo=timezone.utc) + timedelta(minutes=k)
        names["other"].append(write_clip(clips, old, 5).name)
    gpx_a = write_gpx(tmp_path / "gpx" / "2026-12-10 10_00_00.gpx", T_A, 60)
    gpx_b = write_gpx(tmp_path / "gpx" / "2026-12-10 10_02_00.gpx", T_B, 90)
    return {"root": tmp_path, "clips": clips, "gpx": [gpx_a, gpx_b], "names": names}
