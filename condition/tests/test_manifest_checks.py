"""A survey file with an impossible value or a misspelt key is refused, and the message names the field."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from condition.manifest import load_manifest

GOOD = {
    "survey_id": "s", "road_name": "R", "surface_type": "paved_asphalt",
    "chainage_origin": {"lat": 0.5, "lon": 32.5}, "road_end": {"lat": 0.6, "lon": 32.6},
    "camera": {"utc_offset_hours": 3, "crop": {"x": 0, "y": 0, "width": 100, "height": 50}, "view_ahead_m": 11},
    "passes": [{"id": "out-1", "clips_dir": "a", "gpx": "a.gpx", "primary": True},
               {"id": "back", "clips_dir": "a", "gpx": "b.gpx"}],
}


def _load(tmp_path: Path, where: tuple = (), value: object = None, data: object = GOOD):
    data = copy.deepcopy(data)
    if where:
        inner = data
        for key in where[:-1]:
            inner = inner[key]
        inner[where[-1]] = value
    path = tmp_path / "survey.yaml"
    path.write_text(yaml.safe_dump(data))
    return load_manifest(path)


def test_a_good_file_loads(tmp_path: Path) -> None:
    m = _load(tmp_path)
    assert m.section_length_m == 100.0 and m.primary_pass.id == "out-1"
    assert _load(tmp_path, ("frame_spacing_m",), 25).frame_spacing_m == 25.0


@pytest.mark.parametrize("where, value, word", [
    (("chainage_origin", "lat"), 91000, "lat"), (("chainage_origin", "lon"), -181, "lon"),
    (("road_end", "lat"), float("nan"), "lat"),
    (("section_length_m",), 0, "section_length_m"), (("section_length_m",), -100, "section_length_m"),
    (("frame_spacing_m",), -10, "frame_spacing_m"), (("frame_spacing_m",), 0, "frame_spacing_m"),
    (("frame_spacing_m",), 200, "frame_spacing_m"),
    (("carriageway_width_m",), 0, "carriageway_width_m"),
    (("camera", "utc_offset_hours"), 180, "utc_offset_hours"),
    (("camera", "clock_correction_s"), float("inf"), "clock_correction_s"),
    (("camera", "view_ahead_m"), -5, "view_ahead_m"),
    (("camera", "crop", "width"), 0, "width"), (("camera", "crop", "x"), -1, "x"),
    (("passes", 1, "primary"), "false", "primary"),
    (("passes", 1, "id"), "../../x", "id"),
    (("road_name",), ["R"], "road_name"),
    (("section_length_m",), "long", "section_length_m"),
])
def test_an_impossible_value_is_refused(tmp_path: Path, where: tuple, value: object, word: str) -> None:
    with pytest.raises(ValueError, match=word):
        _load(tmp_path, where, value)


@pytest.mark.parametrize("where", [
    ("road_ends",), ("camera", "view_ahead"), ("camera", "crop", "w"), ("passes", 0, "primry"),
    ("chainage_origin", "latitude"), ("road_end", "chainage"),
])
def test_an_unknown_key_is_refused(tmp_path: Path, where: tuple) -> None:
    with pytest.raises(ValueError, match=str(where[-1])):
        _load(tmp_path, where, 1)


@pytest.mark.parametrize("data", [None, [], "text", GOOD | {"camera": "x"}, GOOD | {"passes": {}}, GOOD | {"passes": []}])
def test_a_file_of_the_wrong_shape_is_refused(tmp_path: Path, data: object) -> None:
    with pytest.raises(ValueError):
        _load(tmp_path, data=data)


def test_the_example_file_has_no_unknown_key() -> None:
    example = Path(__file__).resolve().parents[1] / "survey.example.yaml"
    with pytest.raises(ValueError, match="'lat' is missing"):  # left empty for a person, and nothing else is wrong
        load_manifest(example)
