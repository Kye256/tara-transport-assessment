"""The rating method: what a rater is asked, the schema of an answer, and the prompt."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).with_name("recap_flexible.yaml")
PROMPT_DIR = Path(__file__).with_name("prompts")
PROMPT_VERSION = "section_v1"
VISIBILITY = ("yes", "partly", "no")


class MethodError(ValueError):
    """The method file is incomplete or inconsistent."""


class AnswerError(ValueError):
    """A rater's answer does not follow the method."""


@dataclass(frozen=True)
class Method:
    """A loaded method file. ``data`` is the parsed file, ``sha256`` the hash of its bytes."""

    id: str
    version: str
    sha256: str
    data: dict[str, Any]

    @property
    def distresses(self) -> list[dict[str, Any]]:
        """Every distress of the method, in file order."""
        return self.data["distresses"]

    @property
    def asked(self) -> list[dict[str, Any]]:
        """The distresses a rater is asked about: those visible, fully or partly, from a dashcam."""
        return [d for d in self.distresses if d["dashcam"] != "no"]

    def distress(self, distress_id: str) -> dict[str, Any]:
        """One distress by id."""
        for d in self.distresses:
            if d["id"] == distress_id:
                return d
        raise KeyError(distress_id)


def load_method(path: str | Path = DEFAULT_PATH) -> Method:
    """Read and check a method file. Raises MethodError naming what is missing."""
    raw = Path(path).read_bytes()
    data = yaml.safe_load(raw)
    for key in ("id", "version", "degree_scale", "extent_scale", "road_visible", "distresses", "vci", "is_index"):
        if key not in data:
            raise MethodError(f"method file lacks {key}")
    seen = set()
    for d in data["distresses"]:
        did = d.get("id")
        if not did or did in seen:
            raise MethodError(f"distress id missing or repeated: {did}")
        seen.add(did)
        if d.get("dashcam") not in VISIBILITY:
            raise MethodError(f"{did}: dashcam must be one of {VISIBILITY}")
        for key in ("name", "source", "dashcam_reason"):
            if not d.get(key):
                raise MethodError(f"{did}: {key} missing")
        if "vci_weight" not in d:
            raise MethodError(f"{did}: vci_weight missing (use null when not in the index)")
        if d["dashcam"] != "no" and sorted(d.get("degrees") or {}) != [1, 3, 5]:
            raise MethodError(f"{did}: a distress that is asked needs degrees 1, 3 and 5 described")
    return Method(str(data["id"]), str(data["version"]), hashlib.sha256(raw).hexdigest(), data)


def answer_schema(method: Method) -> dict[str, Any]:
    """JSON schema of one section answer. Uses only what Claude structured outputs accept."""
    def obj(props: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}

    distresses = {}
    for d in method.asked:
        present = {"status": {"const": "present"}, "degree": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                   "frames": {"type": "array", "items": {"type": "integer"}}}
        if d.get("count"):
            present["count"] = {"type": "integer"}
        distresses[d["id"]] = {"anyOf": [
            obj(present),
            obj({"status": {"const": "absent"}}),
            obj({"status": {"const": "not_assessable"}, "reason": {"type": "string"}}),
        ]}
    frame = obj({"frame": {"type": "integer"}, "road_visible": {"type": "string", "enum": list(method.data["road_visible"])},
                 "hidden_by": {"type": "string"}})
    return obj({"frames": {"type": "array", "items": frame}, "distresses": obj(distresses), "comment": {"type": "string"}})


def validate_answer(method: Method, answer: dict[str, Any], n_frames: int) -> None:
    """Check an answer against the method and the number of frames shown. Raises AnswerError."""
    if not isinstance(answer, dict) or set(answer) != {"frames", "distresses", "comment"}:
        raise AnswerError("an answer has exactly frames, distresses and comment")
    frames = answer["frames"]
    if sorted(f.get("frame") for f in frames) != list(range(1, n_frames + 1)):
        raise AnswerError(f"frames must list each of 1 to {n_frames} once")
    visible = set()
    for f in frames:
        if f.get("road_visible") not in method.data["road_visible"]:
            raise AnswerError(f"frame {f['frame']}: road_visible missing or unknown")
        if f["road_visible"] != "not_visible":
            visible.add(f["frame"])
        elif not str(f.get("hidden_by", "")).strip():
            raise AnswerError(f"frame {f['frame']}: say what hides the road")
    asked = {d["id"]: d for d in method.asked}
    got = answer["distresses"]
    if set(got) != set(asked):
        extra, missing = sorted(set(got) - set(asked)), sorted(set(asked) - set(got))
        raise AnswerError(f"distresses must be exactly those asked; not asked: {extra}; missing: {missing}")
    for did, a in got.items():
        status = a.get("status")
        if status == "present":
            if a.get("degree") not in (1, 2, 3, 4, 5):
                raise AnswerError(f"{did}: present needs a degree of 1 to 5")
            seen = a.get("frames")
            if not seen:
                raise AnswerError(f"{did}: a degree without the frames it was seen in gives no extent")
            if len(set(seen)) != len(seen) or not set(seen) <= visible:
                raise AnswerError(f"{did}: frames must be distinct frames in which the road is visible")
            if asked[did].get("count"):
                if not isinstance(a.get("count"), int) or a["count"] < 1:
                    raise AnswerError(f"{did}: present needs a count of at least 1")
            elif "count" in a:
                raise AnswerError(f"{did}: no count is asked for this distress")
            allowed = {"status", "degree", "frames", "count"}
        elif status == "absent":
            if not visible:
                raise AnswerError(f"{did}: absent cannot be said when no frame shows the road; say not_assessable")
            allowed = {"status"}
        elif status == "not_assessable":
            if not str(a.get("reason", "")).strip():
                raise AnswerError(f"{did}: not_assessable needs a reason")
            allowed = {"status", "reason"}
        else:
            raise AnswerError(f"{did}: status must be present, absent or not_assessable")
        if not set(a) <= allowed:
            raise AnswerError(f"{did}: unexpected fields {sorted(set(a) - allowed)}")


@dataclass(frozen=True)
class Prompt:
    """A rendered prompt with the version and hash that every rating row records."""

    version: str
    text: str
    sha256: str


def render_prompt(method: Method, version: str = PROMPT_VERSION) -> Prompt:
    """Fill a versioned template with the scales and the distresses that are asked."""
    template = (PROMPT_DIR / f"{version}.md").read_text(encoding="utf-8")
    degree = "\n".join(f"- {k}: {v}" for k, v in method.data["degree_scale"]["levels"].items())
    blocks = []
    for d in method.asked:
        lines = [f"[{d['id']}] {d['name']}" + (" (give a count)" if d.get("count") else "")]
        lines += [f"  degree {k}: {v}" for k, v in d["degrees"].items()]
        if d.get("note"):
            lines.append(f"  note: {d['note']}")
        if d["dashcam"] == "partly":
            lines.append(f"  limit: {d['dashcam_reason']}")
        blocks.append("\n".join(lines))
    text = (template.replace("{{degree_scale}}", degree)
            .replace("{{road_visible}}", ", ".join(method.data["road_visible"]))
            .replace("{{distresses}}", "\n\n".join(blocks)))
    if "{{" in text:
        raise MethodError(f"prompt {version} has an unfilled placeholder")
    return Prompt(version, text, hashlib.sha256(text.encode("utf-8")).hexdigest())
