"""Phase 0: failures are stated, never replaced by plausible defaults."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from config.parameters import NARRATIVE_UNAVAILABLE
from video.equity import generate_equity_narrative
from video.intervention import recommend_intervention, recommend_interventions_for_route
from video.video_map import generate_condition_narrative, narrative_text


class _Client:
    def __init__(self, response=None, error=None):
        self.messages = SimpleNamespace(create=self._create)
        self._response, self._error = response, error

    def _create(self, **kwargs):
        if self._error:
            raise self._error
        return self._response


def _resp(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(**b) for b in blocks], stop_reason=stop_reason)


def test_unknown_surface_gets_no_recommendation_and_no_cost():
    r = recommend_intervention({"surface_type": None, "condition_class": "poor", "length_km": 2.0})
    assert r["code"] == "NONE" and r["section_cost"] == 0 and r["alternatives"] == []
    route = recommend_interventions_for_route([
        {"surface_type": "", "condition_class": "bad", "length_km": 1.0, "section_index": 0},
        {"surface_type": "asphalt", "condition_class": "fair", "length_km": 1.0, "section_index": 1},
    ])
    assert route["route_summary"]["total_cost"] == route["sections"][1]["intervention"]["section_cost"]


def test_narrative_failure_is_reported_not_replaced():
    failing = _Client(error=RuntimeError("401 invalid x-api-key"))
    for text in (generate_condition_narrative({"average_iri": 4.0}, failing),
                 generate_equity_narrative([{"equity": {"activity_level": "high"}}], failing)):
        assert text.startswith(NARRATIVE_UNAVAILABLE) and "401" in text
    assert generate_equity_narrative([], failing).startswith(NARRATIVE_UNAVAILABLE)
    refused = _Client(_resp(stop_reason="refusal"))
    assert generate_condition_narrative({}, refused).startswith(NARRATIVE_UNAVAILABLE)


def test_narrative_text_skips_thinking_blocks():
    r = _resp({"type": "thinking", "thinking": ""}, {"type": "text", "text": " The road was fair. "})
    assert narrative_text(r) == "The road was fair."
    with pytest.raises(RuntimeError):
        narrative_text(_resp({"type": "thinking", "thinking": ""}))


def test_the_condition_write_up_gets_the_scale_the_frames_were_rated_on():
    from video.vision_assess import IRI_SCALE, VISION_PROMPT
    sent = {}
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **request: sent.update(request) or _resp({"type": "text", "text": "ok"})))
    generate_condition_narrative({"average_iri": 4.2, "dominant_surface": "paved"}, client)
    prompt = sent["messages"][0]["content"]
    assert IRI_SCALE in VISION_PROMPT and IRI_SCALE in prompt
    assert "estimated from pictures" in prompt and "Do not add causes" in prompt
