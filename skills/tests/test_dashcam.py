"""Photo analysis: a current model, native-size pictures, real errors and no made-up scores. No call is made."""

import io
import json
import re
from types import SimpleNamespace as NS

import anthropic
import httpx
import numpy as np
import pytest
from PIL import Image

from agent import tools
from skills import dashcam

GOOD = {"road_visible": True, "condition_score": 60, "surface_type": "asphalt", "defects": ["potholes"],
        "iri_estimate": {"min": 4, "max": 6}, "drainage_condition": "poor", "notes": "n"}


def _reply(answer, stop_reason="end_turn"):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return NS(stop_reason=stop_reason, content=[NS(type="thinking", thinking=""), NS(type="text", text=text)])


def _status_error(cls, code, message):
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(message, response=httpx.Response(code, request=request), body=None)


@pytest.fixture
def claude(monkeypatch):
    """A stand-in for the API: give it replies or errors, read back the requests."""
    fake = NS(replies=[], requests=[])

    def create(**request):
        fake.requests.append(request)
        reply = fake.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(anthropic, "Anthropic", lambda **_: NS(messages=NS(create=create)))
    return fake


def _photo(tmp_path, size=(1920, 1080), fmt="JPEG"):
    path = tmp_path / "photo"
    Image.new("RGB", size, "grey").save(path, fmt)
    return str(path)


def _frames(monkeypatch, n):
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64)).save(buffer, "JPEG")
    monkeypatch.setattr(dashcam, "_extract_video_frames", lambda *_: [buffer.getvalue()] * n)


def _run(path="v.mp4", media_type="image"):
    return dashcam.analyze_dashcam_media(path, media_type=media_type, api_key="test")


def test_model_comes_from_config_and_is_not_the_retired_one(tmp_path, claude):
    claude.replies = [_reply(GOOD)]
    result = _run(_photo(tmp_path))
    assert claude.requests[0]["model"] == result["model"] == dashcam.PHOTO_VISION_MODEL
    source = open(dashcam.__file__, encoding="utf-8").read()
    assert not re.search(r"claude-(opus|sonnet|haiku|fable)-", source)


def test_answer_is_read_after_a_thinking_block(tmp_path, claude):
    claude.replies = [_reply(GOOD)]
    result = _run(_photo(tmp_path))
    assert result["found"] and result["overall_condition"] == 60 and result["drainage_condition"] == "poor"
    assert "1 image(s), 0 could not be assessed" in result["summary"]
    assert "| Frames Analysed | 1 |" in dashcam.get_dashcam_summary(result)


@pytest.mark.parametrize("error, said", [
    (_status_error(anthropic.NotFoundError, 404, "model: gone"), "may have been retired"),
    (_status_error(anthropic.AuthenticationError, 401, "invalid x-api-key"), "key was not accepted"),
    (_status_error(anthropic.BadRequestError, 400, "credit balance is too low"), "credit balance is too low"),
    (anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")), "APIConnectionError"),
])
def test_a_failed_call_says_why_and_stops(monkeypatch, claude, error, said):
    _frames(monkeypatch, 5)
    claude.replies = [error]
    result = _run(media_type="video")
    assert result["found"] is False and said in result["error"]
    assert len(claude.requests) == 1


@pytest.mark.parametrize("answer, said", [
    ({k: v for k, v in GOOD.items() if k != "condition_score"}, "condition_score"),
    ({k: v for k, v in GOOD.items() if k != "drainage_condition"}, "drainage_condition"),
    (GOOD | {"condition_score": 140}, "140"),
    (GOOD | {"iri_estimate": {"min": 9, "max": 4}}, "IRI"),
    (GOOD | {"iri_estimate": {}}, "could not be read"),
    (GOOD | {"road_visible": False}, "cannot be seen"),
    ("not json", "could not be read"),
])
def test_an_unusable_answer_is_never_given_a_default(tmp_path, claude, answer, said):
    claude.replies = [_reply(answer)]
    result = _run(_photo(tmp_path))
    assert result["found"] is False and said in result["error"]
    assert "overall_condition" not in result


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_an_unfinished_answer_is_not_used(tmp_path, claude, stop_reason):
    claude.replies = [_reply(GOOD, stop_reason)]
    assert stop_reason in _run(_photo(tmp_path))["error"]


def test_one_bad_frame_in_ten_is_counted_and_left_out(monkeypatch, claude):
    _frames(monkeypatch, 10)
    claude.replies = [_reply("not json")] + [_reply(GOOD)] * 9
    result = _run(media_type="video")
    assert result["overall_condition"] == 60 and result["segments_analyzed"] == 9
    assert [u["frame"] for u in result["unassessed"]] == [1]


def test_too_many_bad_frames_give_no_result(monkeypatch, claude):
    _frames(monkeypatch, 10)
    claude.replies = [_reply("not json")] * 3 + [_reply(GOOD)] * 7
    assert "3 of 10" in _run(media_type="video")["error"]


def test_picture_that_would_be_shrunk_is_refused_before_any_call(tmp_path, claude):
    result = _run(_photo(tmp_path, (4000, 3000)))
    assert "4000 x 3000" in result["error"] and "crop" in result["error"]
    assert claude.requests == []


def test_photo_is_sent_byte_for_byte_with_its_real_type(tmp_path, claude):
    claude.replies = [_reply(GOOD)]
    path = _photo(tmp_path, fmt="WEBP")
    _run(path)
    image = claude.requests[0]["messages"][0]["content"][0]
    assert image["source"]["media_type"] == "image/webp"
    assert dashcam.base64.b64decode(image["source"]["data"]) == open(path, "rb").read()
    assert image["transformations"] == {"oversized_image": "error"}


def test_phone_jpeg_holding_a_second_picture_is_sent_as_jpeg(tmp_path, claude):
    path = tmp_path / "phone.jpg"
    picture = Image.new("RGB", (640, 480), "grey")
    picture.save(path, "MPO", save_all=True, append_images=[picture.copy()])
    assert Image.open(path).format == "MPO"  # what Pillow calls such a JPEG
    claude.replies = [_reply(GOOD)]
    assert _run(str(path))["found"]
    assert claude.requests[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"


def test_unreadable_files_are_named(tmp_path, claude):
    bad = tmp_path / "bad"
    bad.write_bytes(b"nothing")
    assert "not a picture" in _run(str(bad))["error"]
    assert "could not be opened" in _run(str(bad), "video")["error"]


def test_video_frames_keep_their_native_size(tmp_path):
    import cv2

    path = str(tmp_path / "v.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (1920, 1080))
    for _ in range(3):
        writer.write(np.zeros((1080, 1920, 3), np.uint8))
    writer.release()
    frames = dashcam._extract_video_frames(path, 0.1)
    assert frames and all(Image.open(io.BytesIO(f)).size == (1920, 1080) for f in frames)


def test_agent_tool_reports_the_error_and_keeps_earlier_condition_data(tmp_path, claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    claude.replies = [_status_error(anthropic.NotFoundError, 404, "model: gone")]
    result = tools.execute_tool("analyze_dashcam", {"file_path": _photo(tmp_path)})
    assert "may have been retired" in result["error"]
    assert "_condition_data" not in result
