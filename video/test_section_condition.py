"""A section's condition is the most common rating of its frames; a tie goes to the worse one.

All positions here are made up.
"""
import pytest

from video.video_map import frames_to_condition_geojson
from video.vision_assess import most_common_condition

STEP = 1e-3  # degrees of longitude a frame, about 111 m


def sections(ratings):
    frames = [{"frame_index": i, "timestamp_sec": i * 5, "lat": 0.0, "lon": 10 + i * STEP, "image_base64": f"picture {i}",
               "assessment": {"condition_class": rating, "surface_type": "paved", "iri_estimate": 4, "distress_types": [],
                              "notes": f"{rating} {i}"}}
              for i, rating in enumerate(ratings)]
    return [f["properties"] for f in frames_to_condition_geojson(frames)["features"]]


def found(ratings):
    return [s["condition_class"] for s in sections(ratings)]


@pytest.mark.parametrize("ratings, expected", [
    (["fair"] * 3 + ["poor"] * 7, "poor"),
    (["good", "fair", "fair"], "fair"),
    (["bad", "good", "good"], "good"),
    (["good", "poor"], "poor"),
    (["bad", "good", "bad", "good"], "bad"),
    (["fair", "fair", "poor", "poor", "good"], "poor"),
])
def test_the_most_common_rating_wins_and_a_tie_goes_to_the_worse(ratings, expected):
    assert most_common_condition(ratings) == expected


def test_one_odd_first_frame_does_not_set_the_section():
    assert found(["good"] + ["poor"] * 4) == ["poor"]


def test_one_odd_first_frame_does_not_split_a_road_in_one_condition():
    assert found(["good"] + ["poor"] * 11) == ["poor"]


def test_a_lasting_change_still_starts_a_new_section():
    assert found(["good"] * 8 + ["poor"] * 8) == ["good", "poor"]


def test_the_picture_and_note_shown_have_the_sections_rating():
    section = sections(["poor", "poor", "good", "poor", "poor"])[0]
    assert section["condition_class"] == "poor"
    assert section["notes"].startswith("poor")
    assert section["representative_image"] == f"picture {section['representative_frame_index']}"
    assert section["representative_frame_index"] in (1, 3)
