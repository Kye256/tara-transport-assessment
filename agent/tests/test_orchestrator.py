"""The agent loop with a current model: thinking blocks, unchanged history, refusals. No call is made."""

import copy
from types import SimpleNamespace as NS

import anthropic
import pytest

from agent import orchestrator
from config.parameters import AGENT_MAX_TOKENS, AGENT_MODEL

THINKING = NS(type="thinking", thinking="", signature="s")


def _text(text):
    return NS(type="text", text=text)


@pytest.fixture
def claude(monkeypatch):
    """A stand-in for the API that keeps a copy of each request as it was sent."""
    fake = NS(replies=[], requests=[])

    def create(**request):
        fake.requests.append(copy.deepcopy(request))
        return fake.replies.pop(0)

    monkeypatch.setattr(anthropic, "Anthropic", lambda **_: NS(messages=NS(create=create)))
    return fake


def _ask(state):
    return orchestrator.process_message_sync(state, "Appraise it", api_key="test")[0]


def test_model_and_limit_come_from_config(claude):
    claude.replies = [NS(stop_reason="end_turn", content=[THINKING, _text("Viable.")])]
    assert _ask(orchestrator.create_agent()) == "Viable."
    assert (claude.requests[0]["model"], claude.requests[0]["max_tokens"]) == (AGENT_MODEL, AGENT_MAX_TOKENS)


def test_the_models_turn_goes_back_unchanged_after_a_report(claude, monkeypatch):
    given = {}
    monkeypatch.setattr(orchestrator, "execute_tool", lambda name, tool_input: given.update(tool_input) or {"summary": "ok"})
    call = NS(type="tool_use", id="t1", name="generate_report", input={"format": "pdf"})
    claude.replies = [NS(stop_reason="tool_use", content=[THINKING, call]),
                      NS(stop_reason="end_turn", content=[_text("Done.")])]
    state = orchestrator.create_agent() | {"road_data": {"name": "R"}}
    assert _ask(state) == "Done."
    assert given["_road_data"] == {"name": "R"}
    sent_back = claude.requests[1]["messages"][1]["content"]
    assert sent_back[0].type == "thinking" and sent_back[1].input == {"format": "pdf"}


def test_a_refusal_is_said_and_left_out_of_the_history(claude):
    claude.replies = [NS(stop_reason="refusal", content=[])]
    state = orchestrator.create_agent()
    assert "declined" in _ask(state)
    assert [m["role"] for m in state["messages"]] == ["user"]


def test_running_out_of_tokens_while_thinking_is_said(claude):
    claude.replies = [NS(stop_reason="max_tokens", content=[THINKING])]
    assert "max_tokens" in _ask(orchestrator.create_agent())


@pytest.mark.parametrize("tool", ["create_map", "count_facilities"])
def test_a_tool_about_the_found_road_gets_the_whole_road(claude, monkeypatch, tool):
    """Claude sees a shortened copy, so the road and facilities it sends back have no coordinates."""
    given = {}
    monkeypatch.setattr(orchestrator, "execute_tool", lambda name, tool_input: given.update(tool_input) or {"summary": "ok"})
    call = NS(type="tool_use", id="t1", name=tool, input={"road_data": {"name": "R"}, "facilities_data": {"total_count": 2}})
    claude.replies = [NS(stop_reason="tool_use", content=[call]), NS(stop_reason="end_turn", content=[_text("Done.")])]
    road, facilities = {"name": "R", "coordinates_all": [[32.5, 0.4]]}, {"total_count": 2, "facilities": {"health": [{}]}}
    _ask(orchestrator.create_agent() | {"road_data": road, "facilities_data": facilities})
    assert given["road_data"] == road
    assert given["facilities_data"] == facilities
    assert call.input["road_data"] == {"name": "R"}


def test_a_new_road_drops_the_last_roads_facilities(claude, monkeypatch):
    monkeypatch.setattr(orchestrator, "execute_tool", lambda name, tool_input: {"summary": "ok", "_road_data": {"name": "New"}})
    call = NS(type="tool_use", id="t1", name="search_road", input={"road_name": "New"})
    claude.replies = [NS(stop_reason="tool_use", content=[call]), NS(stop_reason="end_turn", content=[_text("Done.")])]
    state = orchestrator.create_agent() | {"road_data": {"name": "Old"}, "facilities_data": {"total_count": 2}}
    _ask(state)
    assert state["road_data"] == {"name": "New"}
    assert state["facilities_data"] is None
