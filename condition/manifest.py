"""Survey manifest: everything about a survey that must not be guessed."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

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


def load_manifest(path: str | Path) -> Manifest:
    """Load and validate ``survey.yaml``. Raises ValueError on anything missing.

    Relative paths in the file are resolved against the manifest's folder.
    """
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text())
    base = path.parent

    def need(d: dict, key: str, where: str = "manifest"):
        if key not in d or d[key] is None:
            raise ValueError(f"{where}: required field '{key}' is missing")
        return d[key]

    cam = need(raw, "camera")
    crop = cam.get("crop")
    camera = Camera(
        utc_offset_hours=float(need(cam, "utc_offset_hours", "camera")),
        clock_correction_s=float(cam.get("clock_correction_s", 0.0)),
        view_ahead_m=float(cam["view_ahead_m"]) if cam.get("view_ahead_m") is not None else None,
        crop=Crop(**{k: int(crop[k]) for k in ("x", "y", "width", "height")}) if crop else None,
    )
    passes = tuple(
        Pass(
            id=str(need(p, "id", "pass")),
            clips_dir=(base / need(p, "clips_dir", "pass")).resolve(),
            gpx=(base / need(p, "gpx", "pass")).resolve(),
            primary=bool(p.get("primary", False)),
        )
        for p in need(raw, "passes")
    )
    if sum(p.primary for p in passes) != 1:
        raise ValueError("manifest: exactly one pass must have 'primary: true'")
    if len({p.id for p in passes}) != len(passes):
        raise ValueError("manifest: pass ids must be unique")
    origin = need(raw, "chainage_origin")
    end = raw.get("road_end")
    image_format = str(raw.get("image_format", "jpg")).lower()
    if image_format not in ("jpg", "png"):
        raise ValueError("manifest: image_format must be 'jpg' or 'png'")
    return Manifest(
        survey_id=str(need(raw, "survey_id")),
        road_name=str(need(raw, "road_name")),
        surface_type=str(need(raw, "surface_type")),
        origin_lat=float(need(origin, "lat", "chainage_origin")),
        origin_lon=float(need(origin, "lon", "chainage_origin")),
        camera=camera,
        passes=passes,
        out_dir=(base / raw.get("out_dir", "out")).resolve(),
        carriageway_width_m=raw.get("carriageway_width_m"),
        end_lat=float(need(end, "lat", "road_end")) if end is not None else None,
        end_lon=float(need(end, "lon", "road_end")) if end is not None else None,
        section_length_m=float(raw.get("section_length_m", 100.0)),
        frame_spacing_m=float(raw.get("frame_spacing_m", 10.0)),
        image_format=image_format,
    )
