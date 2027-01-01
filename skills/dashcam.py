"""
TARA Dashcam Analysis
Analyses road condition from dashcam video or images using Claude Vision API.
Extracts frames from video, sends to Vision API, aggregates condition scores.

Pictures are sent at native resolution. A picture that could not be assessed is counted as
unassessed, never given a default score, and a failed call is reported with its reason.
For a survey, use the condition engine (``condition/``) instead.
"""

import base64
import hashlib
import io
import json
import os
from collections import Counter
from typing import Optional

import anthropic
from PIL import Image

from condition.views import check_budget
from config.parameters import PHOTO_MAX_FAILED_SHARE, PHOTO_MAX_TOKENS, PHOTO_VISION_MODEL

# MPO is Pillow's name for a JPEG that holds a second picture, as many phones write; its bytes are a JPEG
MEDIA_TYPES = {"JPEG": "image/jpeg", "MPO": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "road_visible": {"type": "boolean"},
        "condition_score": {"type": "number"},
        "surface_type": {"type": "string", "enum": ["asphalt", "gravel", "earth", "concrete", "mixed"]},
        "defects": {"type": "array", "items": {"type": "string"}},
        "iri_estimate": {
            "type": "object",
            "properties": {"min": {"type": "number"}, "max": {"type": "number"}},
            "required": ["min", "max"],
            "additionalProperties": False,
        },
        "drainage_condition": {"type": "string", "enum": ["good", "fair", "poor", "blocked", "unknown"]},
        "notes": {"type": "string"},
    },
    "required": ["road_visible", "condition_score", "surface_type", "defects", "iri_estimate",
                 "drainage_condition", "notes"],
    "additionalProperties": False,
}


class DashcamError(RuntimeError):
    """The analysis cannot go on; the message says why."""


class UnassessedFrame(DashcamError):
    """One picture got no usable answer; the others may still be assessed."""


def analyze_dashcam_media(
    file_path: str,
    media_type: str = "image",
    road_data: Optional[dict] = None,
    sample_interval_sec: float = 5.0,
    api_key: Optional[str] = None,
) -> dict:
    """
    Analyse road condition from a dashcam image or video.

    Args:
        file_path: Path to the image or video file
        media_type: "image" or "video"
        road_data: Optional road data for context
        sample_interval_sec: Seconds between frame samples (video only)
        api_key: Anthropic API key (defaults to env var)

    Returns:
        Dict with condition scores, surface type, defects, IRI estimate, the model used and the
        pictures left unassessed. On failure, ``found`` is False and ``error`` says why.
    """
    if api_key is None:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        return {"found": False, "error": "No API key provided"}

    road_context = ""
    if road_data and road_data.get("found"):
        road_context = (
            f"This is the {road_data.get('name', 'unknown')} road, "
            f"{road_data.get('total_length_km', 'unknown')} km long, "
            f"surface: {', '.join(road_data.get('attributes', {}).get('surface_types', ['unknown']))}."
        )

    segments: list[dict] = []
    unassessed: list[dict] = []
    try:
        if media_type == "video":
            frames = _extract_video_frames(file_path, sample_interval_sec)
        else:
            with open(file_path, "rb") as f:
                frames = [f.read()]
        for i, frame_bytes in enumerate(frames):
            try:
                segments.append(_analyze_frame_with_vision(frame_bytes, api_key, road_context, i, len(frames)))
            except UnassessedFrame as e:
                unassessed.append({"frame": i + 1, "reason": str(e)})
    except DashcamError as e:
        return {"found": False, "error": str(e)}

    if not segments or len(unassessed) / len(frames) > PHOTO_MAX_FAILED_SHARE:
        reasons = "; ".join(f"picture {u['frame']}: {u['reason']}" for u in unassessed)
        return {"found": False, "error": f"{len(unassessed)} of {len(frames)} pictures could not be assessed ({reasons})"}

    aggregated = _aggregate_results(segments)

    return {
        "found": True,
        "source": media_type,
        "frame_count": len(frames),
        "segments_analyzed": len(segments),
        "unassessed": unassessed,
        "model": PHOTO_VISION_MODEL,
        "overall_condition": aggregated["overall_condition"],
        "overall_iri_estimate": aggregated["iri_estimate"],
        "surface_type": aggregated["surface_type"],
        "defects": aggregated["defects"],
        "drainage_condition": aggregated["drainage_condition"],
        "segments": segments,
        "summary": _build_summary(aggregated, media_type, len(segments), len(unassessed)),
    }


def get_dashcam_summary(results: dict) -> str:
    """
    Generate a markdown summary of dashcam analysis results.

    Args:
        results: Output from analyze_dashcam_media()

    Returns:
        Markdown string
    """
    if not results.get("found"):
        return f"Dashcam analysis failed: {results.get('error', 'unknown error')}"

    score = results["overall_condition"]
    iri = results["overall_iri_estimate"]
    surface = results["surface_type"]
    defects = results.get("defects", [])
    drainage = results.get("drainage_condition", "unknown")

    condition_label = _condition_label(score)

    lines = [
        "## Road Condition Assessment (Dashcam)",
        "",
        f"**Overall Condition: {score}/100** ({condition_label})",
        "",
        f"| Metric | Value |",
        f"|--------|-------|",
        f"| Surface Type | {surface.title()} |",
        f"| IRI Estimate | {iri['min']}-{iri['max']} m/km |",
        f"| Drainage | {drainage.title()} |",
        f"| Frames Analysed | {results['segments_analyzed']} |",
        f"| Frames Not Assessed | {len(results['unassessed'])} |",
        "",
    ]

    if defects:
        lines.append(f"**Defects observed:** {', '.join(defects)}")
    else:
        lines.append("**No significant defects observed.**")

    return "\n".join(lines)


def _extract_video_frames(
    video_path: str,
    interval_sec: float = 5.0,
    max_frames: int = 20,
) -> list[bytes]:
    """
    Extract frames from a video at regular intervals.

    Args:
        video_path: Path to video file
        interval_sec: Seconds between frame samples
        max_frames: Maximum frames to extract

    Returns:
        List of JPEG-encoded frame bytes, at the video's own resolution

    Raises:
        DashcamError: the video cannot be opened or holds no readable frame
    """
    import cv2

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise DashcamError("The video could not be opened")

    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0

    frame_interval = int(fps * interval_sec)
    if frame_interval < 1:
        frame_interval = 1

    frames = []
    frame_idx = 0

    while len(frames) < max_frames:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret:
            break

        # Native size: condition is never rated from a resized picture
        _, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        frames.append(buffer.tobytes())

        frame_idx += frame_interval

    cap.release()
    if not frames:
        raise DashcamError("No frame could be read from the video")
    return frames


def _analyze_frame_with_vision(
    frame_bytes: bytes,
    api_key: str,
    road_context: str = "",
    frame_index: int = 0,
    total_frames: int = 1,
) -> dict:
    """
    Analyse a single picture using Claude Vision API.

    Returns dict with condition_score, surface_type, defects, iri_estimate, drainage_condition, notes
    and the picture's SHA-256.

    Raises UnassessedFrame when this picture got no usable answer, and DashcamError when the picture
    cannot be sent at native size or the call itself failed.
    """
    try:
        with Image.open(io.BytesIO(frame_bytes)) as image:
            media_type = MEDIA_TYPES.get(image.format or "")
            width, height = image.size
    except OSError as e:
        raise DashcamError("The file is not a picture that can be read") from e
    if media_type is None:
        raise DashcamError("The picture must be a JPEG, PNG, WebP or GIF file")
    try:
        check_budget(width, height)
    except ValueError as e:
        raise DashcamError(f"The picture is {width} x {height} pixels, so Claude would shrink it before looking at it. "
                           "Condition is never rated from a shrunken picture: crop it to the road, "
                           "at most 2576 x 1456 pixels, without resizing.") from e

    prompt = f"""Analyse this road image for condition assessment. {road_context}

You are an experienced road engineer assessing pavement condition.

- road_visible: false when the road surface cannot be seen well enough to judge its condition
- condition_score: 0 to 100, where 100 is perfect and 0 is impassable
- defects: those you can see (potholes, rutting, cracking, raveling, edge_break, etc.); empty when none
- iri_estimate: a range in m/km
- drainage_condition: unknown when the picture does not show it
- notes: one brief observation

IRI guidelines: new asphalt 2-3, good paved 3-5, fair paved 5-8, poor paved 8-12, gravel 8-16, earth 12-25.
Frame {frame_index + 1} of {total_frames}."""

    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model=PHOTO_VISION_MODEL,
            max_tokens=PHOTO_MAX_TOKENS,
            output_config={"format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": base64.standard_b64encode(frame_bytes).decode("ascii"),
                        },
                        "transformations": {"oversized_image": "error"},
                    },
                    {"type": "text", "text": prompt},
                ],
            }],
        )
    except anthropic.NotFoundError as e:
        raise DashcamError(f"Claude model {PHOTO_VISION_MODEL} is not available. It may have been retired: set "
                           f"PHOTO_VISION_MODEL in config/parameters.py to a current model. ({e.message})") from e
    except anthropic.AuthenticationError as e:
        raise DashcamError(f"The Anthropic API key was not accepted ({e.message})") from e
    except anthropic.APIError as e:
        raise DashcamError(f"The call to Claude failed ({type(e).__name__}: {e.message})") from e

    if response.stop_reason != "end_turn":
        raise UnassessedFrame(f"Claude stopped without a full answer ({response.stop_reason})")
    # Current models can put a thinking block before the answer
    text = "".join(block.text for block in response.content if block.type == "text")
    return _checked_answer(text) | {"image_sha256": hashlib.sha256(frame_bytes).hexdigest()}


def _checked_answer(text: str) -> dict:
    """Parse one answer. Raises UnassessedFrame for anything missing or out of range; fills nothing in."""
    try:
        answer = json.loads(text)
        missing = [k for k in ANSWER_SCHEMA["required"] if k not in answer]
        if missing:
            raise UnassessedFrame(f"the answer has no {', '.join(missing)}")
        if not answer["road_visible"]:
            raise UnassessedFrame("the road surface cannot be seen")
        low, high = answer["iri_estimate"]["min"], answer["iri_estimate"]["max"]
        if not 0 <= answer["condition_score"] <= 100:
            raise UnassessedFrame(f"condition score {answer['condition_score']} is not between 0 and 100")
        if not 0 < low <= high:
            raise UnassessedFrame(f"IRI range {low} to {high} is not possible")
    except (KeyError, TypeError, ValueError) as e:
        raise UnassessedFrame("the answer could not be read") from e
    return answer


def _aggregate_results(segments: list[dict]) -> dict:
    """Aggregate the assessed pictures (at least one) into an overall assessment."""
    def mean(values: list[float], digits: int | None = None) -> float:
        return round(sum(values) / len(values), digits)

    def most_common(key: str) -> str:
        return Counter(s[key] for s in segments).most_common(1)[0][0]

    return {
        "overall_condition": mean([s["condition_score"] for s in segments]),
        "surface_type": most_common("surface_type"),
        "defects": sorted({d for s in segments for d in s["defects"]}),
        "iri_estimate": {
            "min": mean([s["iri_estimate"]["min"] for s in segments], 1),
            "max": mean([s["iri_estimate"]["max"] for s in segments], 1),
        },
        "drainage_condition": most_common("drainage_condition"),
    }


def _condition_label(score: int) -> str:
    """Convert condition score to label."""
    if score >= 80:
        return "Good"
    elif score >= 60:
        return "Fair"
    elif score >= 40:
        return "Poor"
    elif score >= 20:
        return "Bad"
    else:
        return "Very Bad"


def _build_summary(aggregated: dict, media_type: str, assessed: int, unassessed: int) -> str:
    """Build a text summary for the agent."""
    condition = aggregated["overall_condition"]
    label = _condition_label(condition)
    iri = aggregated["iri_estimate"]

    return (
        f"Road condition: {condition}/100 ({label}). "
        f"Surface: {aggregated['surface_type']}. "
        f"IRI estimate: {iri['min']}-{iri['max']} m/km. "
        f"Defects: {', '.join(aggregated['defects']) or 'none observed'}. "
        f"Drainage: {aggregated['drainage_condition']}. "
        f"Analysed {assessed} {'frames' if media_type == 'video' else 'image(s)'}, {unassessed} could not be assessed."
    )
