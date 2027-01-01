"""Check: failed vision calls stay unassessed and never become a default rating.

Run: venv/bin/python -m pytest video/test_vision_fallback.py
"""
import json
from types import SimpleNamespace

from video.vision_assess import assess_road

GOOD = {"condition_class": "good", "iri_estimate": 3, "surface_type": "paved", "distress_types": ["none"]}


class FakeClient:
    """Returns canned texts in order, mimicking anthropic_client.messages.create."""

    def __init__(self, texts: list[str]) -> None:
        self.texts = iter(texts)
        self.messages = self

    def create(self, **_: object) -> SimpleNamespace:
        return SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=next(self.texts))])


def test_failed_frames_stay_unassessed() -> None:
    """One bad frame of ten is dropped; mostly-bad runs raise."""
    frames = [{"image_base64": ""} for _ in range(10)]
    texts = ["not json", "still not json"] + [json.dumps(GOOD)] * 9  # frame 0 fails both attempts
    r = assess_road(frames, FakeClient(texts), delay=0)
    assert r["summary"]["total_frames_assessed"] == 9 and r["summary"]["frames_unassessed"] == 1, r["summary"]
    assert all(f["assessment"]["condition_class"] == "good" for f in r["frames"])

    try:
        assess_road([{"image_base64": ""} for _ in range(5)], FakeClient(["{}"] * 10), delay=0)
    except RuntimeError:
        pass
    else:
        raise AssertionError("all-failed run should raise")
