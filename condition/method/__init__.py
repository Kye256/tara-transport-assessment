"""The rating method as data: the method file, the schema of a rater's answer, and the prompt.

The method file (``recap_flexible.yaml``) fixes which distresses are asked, on which scales, and
how answers become numbers. This module loads and checks it, builds the JSON schema an answer must
follow, checks what the schema cannot express, and fills the versioned prompt template. Nothing
here calls a model.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).with_name("recap_flexible.yaml")
PROMPT_DIR = Path(__file__).with_name("prompts")
DEFAULT_PROMPT_VERSION = "section_v2"

DASHCAM_LEVELS = ("yes", "partly", "no")
REQUIRED_DISTRESS_KEYS = ("dashcam", "dashcam_reason", "source", "vci_weight")
REQUIRED_TOP_KEYS = ("id", "version", "sources", "degree_scale", "extent_scale", "road_visible",
                     "distresses", "vci", "is_index", "iri_formulas")
ASKED_DEGREES = (1, 3, 5)
PRESENT_DEGREES = (1, 2, 3, 4, 5)
STATUSES = ("present", "absent", "not_assessable")
NOT_VISIBLE = "not_visible"


class MethodError(ValueError):
    """The method file is missing something the rating needs, or a prompt cannot be filled."""


class AnswerError(ValueError):
    """A rater's answer breaks a rule of the method that the JSON schema cannot express."""


@dataclass(frozen=True)
class Method:
    """A loaded, checked method file.

    ``data`` is the parsed file and ``sha256`` the hash of its bytes, which every rating row
    records. ``distresses`` keeps file order; ``asked`` holds those a dashcam can show, fully or
    partly, and is what a rater is asked about.
    """

    id: str
    version: str
    sha256: str
    data: dict[str, Any] = field(repr=False)
    distresses: tuple[dict[str, Any], ...] = field(repr=False)
    asked: tuple[dict[str, Any], ...] = field(repr=False)

    def distress(self, distress_id: str) -> dict[str, Any]:
        """Return one distress of the method by its id. Raises KeyError for an unknown id."""
        for item in self.distresses:
            if item["id"] == distress_id:
                return item
        raise KeyError(f"no distress '{distress_id}' in method {self.id}")


def _check_distress(item: Any, position: int, seen: set[str]) -> None:
    """Raise MethodError naming the first fault in one distress entry."""
    if not isinstance(item, dict) or not item.get("id"):
        raise MethodError(f"distress {position}: id missing")
    did = item["id"]
    if did in seen:
        raise MethodError(f"distress {did}: id repeated")
    seen.add(did)
    for key in REQUIRED_DISTRESS_KEYS:
        if key not in item:
            raise MethodError(f"distress {did}: {key} missing")
    if item["dashcam"] not in DASHCAM_LEVELS:
        raise MethodError(f"distress {did}: dashcam must be one of {DASHCAM_LEVELS}, got {item['dashcam']!r}")
    if not str(item["dashcam_reason"]).strip():
        raise MethodError(f"distress {did}: dashcam_reason is empty")
    source = item["source"]
    if not isinstance(source, dict) or not source.get("doc") or not source.get("page"):
        raise MethodError(f"distress {did}: source needs doc and page")
    if not item.get("name"):
        raise MethodError(f"distress {did}: name missing")
    if item["dashcam"] != "no":
        degrees = item.get("degrees") or {}
        if not all(str(degrees.get(k, "")).strip() for k in ASKED_DEGREES):
            raise MethodError(f"distress {did}: asked of a rater, so degrees 1, 3 and 5 must be described")


def load_method(path: str | Path = DEFAULT_PATH) -> Method:
    """Read and check a method file.

    Raises MethodError naming the fault when a top-level section is missing, or a distress lacks
    ``dashcam``, ``dashcam_reason``, ``source`` or ``vci_weight``, or is asked without degrees 1,
    3 and 5 described.
    """
    raw = Path(path).read_bytes()
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise MethodError(f"{path}: not a mapping")
    for key in REQUIRED_TOP_KEYS:
        if key not in data:
            raise MethodError(f"{path}: {key} missing")
    items = data["distresses"]
    if not isinstance(items, list) or not items:
        raise MethodError(f"{path}: distresses must be a non-empty list")
    seen: set[str] = set()
    for position, item in enumerate(items, 1):
        _check_distress(item, position, seen)
        if item["source"]["doc"] not in data["sources"]:
            raise MethodError(f"distress {item['id']}: source doc {item['source']['doc']!r} not in sources")
    if NOT_VISIBLE not in data["road_visible"]:
        raise MethodError(f"{path}: road_visible must include {NOT_VISIBLE}")
    distresses = tuple(items)
    return Method(id=str(data["id"]), version=str(data["version"]),
                  sha256=hashlib.sha256(raw).hexdigest(), data=data, distresses=distresses,
                  asked=tuple(d for d in distresses if d["dashcam"] != "no"))


# --- the answer ------------------------------------------------------------------------------

def _closed(properties: dict[str, Any]) -> dict[str, Any]:
    """An object schema with every property required and nothing else allowed."""
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def answer_schema(method: Method) -> dict[str, Any]:
    """The JSON schema of one section answer as the model gives it: frames, a list of distresses, a comment.

    One small item shape, every field required, no union: the API refuses a larger grammar.
    ``answer_from_wire`` turns the list into the answer the rest of the engine reads.
    """
    frame = _closed({
        "frame": {"type": "integer"},
        "road_visible": {"type": "string", "enum": list(method.data["road_visible"])},
        "hidden_by": {"type": "string"},
    })
    item = _closed({
        "id": {"type": "string", "enum": [d["id"] for d in method.asked]},
        "status": {"type": "string", "enum": list(STATUSES)},
        "degree": {"type": "integer", "enum": [0, *PRESENT_DEGREES]},
        "frames": {"type": "array", "items": {"type": "integer"}},
        "count": {"type": "integer"},
        "reason": {"type": "string"},
    })
    return _closed({
        "frames": {"type": "array", "items": frame},
        "distresses": {"type": "array", "items": item},
        "comment": {"type": "string"},
    })


def answer_from_wire(method: Method, wire: dict[str, Any]) -> dict[str, Any]:
    """Turn the model's list of distresses into the answer keyed by distress id. Raises AnswerError."""
    if not isinstance(wire, dict):
        raise AnswerError("an answer is an object with frames, distresses and comment")
    entries = wire.get("distresses")
    if isinstance(entries, dict):
        return wire
    if not isinstance(entries, list):
        raise AnswerError("distresses must be a list with each distress asked exactly once")
    asked = {item["id"]: item for item in method.asked}
    found: dict[str, dict[str, Any]] = {}
    for e in entries:
        did = e.get("id") if isinstance(e, dict) else None
        if did not in asked:
            raise AnswerError(f"distresses not asked of a rater: {did!r}")
        if did in found:
            raise AnswerError(f"{did}: answered twice")
        for key in ("status", "degree", "frames", "count", "reason"):
            if key not in e:
                raise AnswerError(f"{did}: {key} missing")
        status = e["status"]
        if status == "present":
            if e["degree"] not in PRESENT_DEGREES:
                raise AnswerError(f"{did}: present needs a degree of 1 to 5, got {e['degree']!r}")
            out = {"status": status, "degree": e["degree"], "frames": e["frames"]}
            if asked[did].get("count"):
                out["count"] = e["count"]
            elif e["count"] != 0:
                raise AnswerError(f"{did}: no count is asked for this distress; give count 0, got {e['count']!r}")
        elif status in ("absent", "not_assessable"):
            if e["degree"] != 0 or e["frames"] != [] or e["count"] != 0:
                raise AnswerError(f"{did}: {status} goes with degree 0, no frames and count 0; got degree "
                                  f"{e['degree']!r}, frames {e['frames']!r}, count {e['count']!r}")
            out = {"status": status}
            if status == "not_assessable":
                if not str(e["reason"] or "").strip():
                    raise AnswerError(f"{did}: not_assessable needs a reason")
                out["reason"] = e["reason"]
        else:
            raise AnswerError(f"{did}: status must be one of {STATUSES}, got {status!r}")
        found[did] = out
    missing = [did for did in asked if did not in found]
    if missing:
        raise AnswerError(f"distresses missing from the answer: {missing}")
    return {**wire, "distresses": {did: found[did] for did in asked}}


def _check_frames(method: Method, frames: Any, n_frames: int) -> set[int]:
    """Check the per-frame visibility list. Returns the numbers of frames that show the road."""
    if not isinstance(frames, list):
        raise AnswerError("frames must be a list, one entry per frame shown")
    numbers = [f.get("frame") if isinstance(f, dict) else None for f in frames]
    if sorted(numbers, key=lambda x: (x is None, x)) != list(range(1, n_frames + 1)):
        raise AnswerError(f"frames must list each frame 1 to {n_frames} exactly once; got {numbers}")
    levels = method.data["road_visible"]
    visible: set[int] = set()
    for entry in frames:
        if entry.get("road_visible") not in levels:
            raise AnswerError(f"frame {entry['frame']}: road_visible must be one of {levels}, "
                              f"got {entry.get('road_visible')!r}")
        if entry["road_visible"] != NOT_VISIBLE:
            visible.add(entry["frame"])
    return visible


def _check_present(item: dict[str, Any], given: dict[str, Any], visible: set[int], n_frames: int) -> None:
    """Check one distress answered as present."""
    did = item["id"]
    if given.get("degree") not in PRESENT_DEGREES or isinstance(given.get("degree"), bool):
        raise AnswerError(f"{did}: present needs a degree of 1 to 5, got {given.get('degree')!r}")
    seen = given.get("frames")
    if not isinstance(seen, list) or not seen:
        raise AnswerError(f"{did}: a degree without the frames it is seen in gives no extent; name the frames")
    outside = [f for f in seen if not isinstance(f, int) or not 1 <= f <= n_frames]
    if outside or len(set(seen)) != len(seen):
        raise AnswerError(f"{did}: frames must be distinct frame numbers 1 to {n_frames}; got {seen}")
    hidden = sorted(set(seen) - visible)
    if hidden:
        raise AnswerError(f"{did}: seen in frames {hidden}, where the road is not visible")
    if item.get("count"):
        count = given.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise AnswerError(f"{did}: present needs a count of at least 1, got {count!r}")


def validate_answer(method: Method, answer: dict[str, Any], n_frames: int) -> None:
    """Check an answer for ``n_frames`` frames against the method. Raises AnswerError.

    Checked here because the schema cannot say it: each frame 1 to ``n_frames`` appears once with
    its road visibility; the distresses are exactly those asked; ``present`` has a degree of 1 to 5,
    at least one frame, only frames that show the road, and a count where one is asked; ``absent``
    is refused when no frame shows the road; ``not_assessable`` has a reason.
    """
    if not isinstance(answer, dict):
        raise AnswerError("an answer is an object with frames, distresses and comment")
    for key in ("frames", "distresses", "comment"):
        if key not in answer:
            raise AnswerError(f"answer: {key} missing")
    visible = _check_frames(method, answer["frames"], n_frames)

    given = answer["distresses"]
    if not isinstance(given, dict):
        raise AnswerError("distresses must be an object keyed by distress id")
    asked = {item["id"]: item for item in method.asked}
    extra = sorted(set(given) - set(asked))
    if extra:
        raise AnswerError(f"distresses not asked of a rater: {extra}")
    missing = [did for did in asked if did not in given]
    if missing:
        raise AnswerError(f"distresses missing from the answer: {missing}")

    for did, item in asked.items():
        entry = given[did]
        status = entry.get("status") if isinstance(entry, dict) else None
        if status not in STATUSES:
            raise AnswerError(f"{did}: status must be one of {STATUSES}, got {status!r}")
        if status == "present":
            _check_present(item, entry, visible, n_frames)
        elif status == "absent":
            if not visible:
                raise AnswerError(f"{did}: absent cannot be said when no frame shows the road; "
                                  "answer not_assessable with a reason")
        elif not str(entry.get("reason") or "").strip():
            raise AnswerError(f"{did}: not_assessable needs a reason")


# --- the prompt ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Prompt:
    """A filled prompt with the version and hash that every rating row records."""

    version: str
    text: str
    sha256: str


def _distress_block(item: dict[str, Any]) -> str:
    """The prompt text for one distress asked: ``[id] name``, its degrees, note and limits."""
    head = f"[{item['id']}] {item['name']}"
    if item.get("count"):
        head += " (also give a count of separate occurrences)"
    lines = [head]
    lines += [f"  degree {k}: {item['degrees'][k]}" for k in sorted(item["degrees"])]
    if item.get("note"):
        lines.append(f"  note: {item['note']}")
    if item["dashcam"] == "partly":
        lines.append(f"  what a dashcam can show: {item['dashcam_reason']}")
    return "\n".join(lines)


def render_prompt(method: Method, version: str = DEFAULT_PROMPT_VERSION) -> Prompt:
    """Fill ``prompts/<version>.md`` with the scales and the distresses asked.

    Distresses marked ``dashcam: "no"`` are not mentioned. Raises MethodError when the template is
    missing or a placeholder is left unfilled.
    """
    path = PROMPT_DIR / f"{version}.md"
    if not path.is_file():
        raise MethodError(f"prompt template {version} not found at {path}")
    levels = method.data["degree_scale"]["levels"]
    fills = {
        "{{road_visible}}": ", ".join(method.data["road_visible"]),
        "{{degree_scale}}": "\n".join(f"- {k}: {levels[k]}" for k in sorted(levels)),
        "{{distresses}}": "\n\n".join(_distress_block(item) for item in method.asked),
    }
    text = path.read_text(encoding="utf-8")
    for placeholder, value in fills.items():
        text = text.replace(placeholder, value)
    if "{{" in text or "}}" in text:
        raise MethodError(f"prompt template {version} has a placeholder this method does not fill")
    return Prompt(version=version, text=text, sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
