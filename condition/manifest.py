"""Survey manifest: everything about a survey that must not be guessed."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Crop:
    """Carriageway crop window in native frame pixels."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class Camera:
    """Camera settings. ``utc_offset_hours`` is the zone the clip filenames are written in."""

    utc_offset_hours: float
    crop: Crop | None = None
    view_ahead_m: float | None = None  # how far ahead of the vehicle the road in the rating view lies; measured, never assumed
    clock_correction_s: float = 0.0  # seconds a person has found the camera clock to be out; added to clip times


@dataclass(frozen=True)
class Pass:
    """One drive along the road."""

    id: str
    clips_dir: Path
    gpx: Path
    primary: bool = False


@dataclass(frozen=True)
class Manifest:
    """A survey: one road, one camera, one or more passes."""

    survey_id: str
    road_name: str
    surface_type: str
    origin_lat: float
    origin_lon: float
    camera: Camera
    passes: tuple[Pass, ...]
    out_dir: Path
    carriageway_width_m: float | None = None
    end_lat: float | None = None   # where the road ends; None means it runs to the end of the primary track
    end_lon: float | None = None
    section_length_m: float = 100.0
    frame_spacing_m: float = 10.0
    image_format: str = "jpg"
    extra: dict = field(default_factory=dict)

    @property
    def primary_pass(self) -> Pass:
        """The pass whose GPS track defines the reference centreline."""
        return next(p for p in self.passes if p.primary)


PASS_ID = re.compile(r"[A-Za-z0-9_-]+")  # a pass id names folders and batch requests
MANIFEST_KEYS = {"survey_id", "road_name", "surface_type", "chainage_origin", "road_end", "camera", "passes", "out_dir",
                 "carriageway_width_m", "section_length_m", "frame_spacing_m", "image_format"}
CAMERA_KEYS = {"utc_offset_hours", "clock_correction_s", "view_ahead_m", "crop"}
CROP_KEYS = {"x", "y", "width", "height"}
PASS_KEYS = {"id", "clips_dir", "gpx", "primary"}
POINT_KEYS = {"lat", "lon"}


def _mapping(value: Any, where: str, known: set[str]) -> dict:
    """``value`` when it is a mapping with no key outside ``known``, so a misspelt key is never ignored."""
    if not isinstance(value, dict):
        raise ValueError(f"{where}: expected 'name: value' lines, got {value!r}")
    unknown = sorted(str(k) for k in value if k not in known)
    if unknown:
        raise ValueError(f"{where}: unknown field {', '.join(unknown)}; the fields are {', '.join(sorted(known))}")
    return value


def _need(d: dict, key: str, where: str) -> Any:
    if d.get(key) is None:
        raise ValueError(f"{where}: required field '{key}' is missing")
    return d[key]


def _text(d: dict, key: str, where: str) -> str:
    value = _need(d, key, where)
    if isinstance(value, (dict, list)) or not str(value).strip():
        raise ValueError(f"{where}: '{key}' must be text, got {value!r}")
    return str(value)


def _number(value: Any, name: str, low: float = -math.inf, high: float = math.inf, above: bool = False) -> float:
    """``value`` as a finite number from ``low`` to ``high``; with ``above``, ``low`` itself is refused."""
    try:
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number) or not low <= number <= high or (above and number == low):
        limits = [f"{'above' if above else 'at least'} {low:g}"] if math.isfinite(low) else []
        limits += [f"at most {high:g}"] if math.isfinite(high) else []
        raise ValueError(f"{name} must be a number{' ' + ' and '.join(limits) if limits else ''}, got {value!r}")
    return number


def _point(value: Any, where: str) -> tuple[float, float]:
    point = _mapping(value, where, POINT_KEYS)
    return (_number(_need(point, "lat", where), f"{where}: lat", -90, 90),
            _number(_need(point, "lon", where), f"{where}: lon", -180, 180))


def _crop(value: Any) -> Crop:
    crop = _mapping(value, "camera crop", CROP_KEYS)
    return Crop(**{k: int(_number(_need(crop, k, "camera crop"), f"camera crop: {k}", low))
                   for k, low in (("x", 0), ("y", 0), ("width", 1), ("height", 1))})


def _camera(value: Any) -> Camera:
    cam = _mapping(value, "camera", CAMERA_KEYS)
    ahead = cam.get("view_ahead_m")
    return Camera(
        utc_offset_hours=_number(_need(cam, "utc_offset_hours", "camera"), "camera: utc_offset_hours", -12, 14),
        clock_correction_s=_number(cam.get("clock_correction_s", 0.0), "camera: clock_correction_s"),
        view_ahead_m=_number(ahead, "camera: view_ahead_m", 0) if ahead is not None else None,
        crop=_crop(cam["crop"]) if cam.get("crop") else None,
    )


def _pass(value: Any, base: Path) -> Pass:
    p = _mapping(value, "pass", PASS_KEYS)
    pass_id = _text(p, "id", "pass")
    if not PASS_ID.fullmatch(pass_id):
        raise ValueError(f"pass: id {pass_id!r} may use letters, digits, - and _ only")
    primary = p.get("primary", False)
    if not isinstance(primary, bool):
        raise ValueError(f"pass {pass_id}: primary must be true or false without quotes, got {primary!r}")
    return Pass(id=pass_id, clips_dir=(base / _text(p, "clips_dir", "pass")).resolve(),
                gpx=(base / _text(p, "gpx", "pass")).resolve(), primary=primary)


def load_manifest(path: str | Path) -> Manifest:
    """Load and validate ``survey.yaml``. Raises ValueError on anything missing, unknown or impossible.

    Relative paths in the file are resolved against the manifest's folder.
    """
    path = Path(path).resolve()
    raw = _mapping(yaml.safe_load(path.read_text()), "manifest", MANIFEST_KEYS)
    base = path.parent

    camera = _camera(_need(raw, "camera", "manifest"))
    listed = _need(raw, "passes", "manifest")
    if not isinstance(listed, list):
        raise ValueError("manifest: passes must be a list")
    passes = tuple(_pass(p, base) for p in listed)
    if sum(p.primary for p in passes) != 1:
        raise ValueError("manifest: exactly one pass must have 'primary: true'")
    if len({p.id for p in passes}) != len(passes):
        raise ValueError("manifest: pass ids must be unique")
    origin_lat, origin_lon = _point(_need(raw, "chainage_origin", "manifest"), "chainage_origin")
    end_lat, end_lon = _point(raw["road_end"], "road_end") if raw.get("road_end") is not None else (None, None)
    image_format = str(raw.get("image_format", "jpg")).lower()
    if image_format not in ("jpg", "png"):
        raise ValueError("manifest: image_format must be 'jpg' or 'png'")
    section_length_m = _number(raw.get("section_length_m", 100.0), "manifest: section_length_m", 0, above=True)
    width = raw.get("carriageway_width_m")
    return Manifest(
        survey_id=_text(raw, "survey_id", "manifest"),
        road_name=_text(raw, "road_name", "manifest"),
        surface_type=_text(raw, "surface_type", "manifest"),
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        camera=camera,
        passes=passes,
        out_dir=(base / (_text(raw, "out_dir", "manifest") if "out_dir" in raw else "out")).resolve(),
        carriageway_width_m=_number(width, "manifest: carriageway_width_m", 0, above=True) if width is not None else None,
        end_lat=end_lat,
        end_lon=end_lon,
        section_length_m=section_length_m,
        # a spacing longer than a section would leave sections with no frame
        frame_spacing_m=_number(raw.get("frame_spacing_m", 10.0), "manifest: frame_spacing_m", 0, section_length_m, above=True),
        image_format=image_format,
    )
