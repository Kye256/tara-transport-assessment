"""Values for HDM-4 from a visual survey: only what pictures can support, and why the rest is empty.

This is a table to load by hand, not an HDM-4 import file. Roughness, rutting, texture and structure
are never filled. An IRI band can appear only in its own columns with its label, once a formula exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from condition import rating
from condition.manifest import Manifest

ESTIMATE = "visual_estimate"
CRACKS = ("surfacing_cracks", "block_cracks", "longitudinal_cracks", "transverse_cracks", "crocodile_cracks")

_JUDGED = "empty where no 100 m section of the segment could be judged; potholes_judged_share says how much was"
_LENGTH = ("the share of the assessed length where it was seen, not a share of area; empty where no 100 m "
           "section of the segment could be judged")
_AREA = "HDM-4 asks for a share of carriageway area; the survey records metres of road affected, not areas"

# field: (unit, what an empty cell means, or None where every row must be filled)
_ALWAYS: dict[str, tuple[str, str | None]] = {
    "section_id": ("text", None), "section_name": ("text", None),
    "start_km": ("km", None), "end_km": ("km", None), "length_km": ("km", None),
    "carriageway_width_m": ("m", "carriageway_width_m is not given in the survey manifest"),
    "surface_type": ("text", None),
    "potholes_per_km": ("number/km", "potholes as a rater counted them from the worse of the drives, not added up over both; not HDM-4 standard units of 0.1 m2; " + _JUDGED),
    "potholes_judged_share": ("share 0 to 1", None),
    "cracks_affected_length_pct": ("% of assessed length", "the widest of the crack types, because they can overlap; " + _LENGTH),
    "ravelling_affected_length_pct": ("% of assessed length", _LENGTH),
    "edge_break_affected_length_pct": ("% of assessed length", _LENGTH),
}
_BAND = "no IRI formula has been fitted on calibration data; when one is, this is an estimate from pictures, never a measurement"
_ESTIMATED = {"iri_visual_estimate_low_m_km": ("m/km", _BAND), "iri_visual_estimate_high_m_km": ("m/km", _BAND),
              "iri_visual_estimate_source": ("text", _BAND)}
NEVER = {
    "roughness_iri_m_km": ("m/km", "roughness is measured with an instrument; a dashcam survey does not measure it"),
    "mean_rut_depth_mm": ("mm", "rut depth is measured under a straightedge or by laser; stills cannot show it"),
    "texture_depth_mm": ("mm", "texture depth is measured on the surface; stills cannot show it"),
    "skid_resistance": ("SFC50", "skid resistance is measured with an instrument; it is not visible"),
    "structural_number": ("none", "strength needs layer thicknesses, material tests or deflections"),
    "all_structural_cracking_pct": ("% of carriageway area", _AREA),
    "wide_structural_cracking_pct": ("% of carriageway area", _AREA),
    "ravelled_area_pct": ("% of carriageway area", _AREA),
    "edge_break_m2_per_km": ("m2/km", "HDM-4 asks for the area of edge lost; the survey records metres of road affected, not areas"),
    "transverse_thermal_cracks_per_km": ("number/km", "raters are not asked to count transverse cracks or to tell thermal ones apart"),
}
_ORIGIN = {name: ("text", "where the row comes from; not an HDM-4 input")
           for name in ("models", "prompt_versions", "method_version", "rules_version", "image_list_sha256")}
_ABOUT = {**_ALWAYS, **_ESTIMATED, **NEVER, **_ORIGIN}
FIELDS = tuple(_ABOUT)


class Hdm4Error(ValueError):
    """The rows hold something a visual survey cannot support, or not the agreed fields."""


def _share_pct(d: dict[str, Any]) -> float | None:
    """Affected length as a percentage of the assessed length; None where nothing was judged."""
    if not d["assessed_length_m"]:
        return None
    return round(100.0 * d["affected_length_m"] / d["assessed_length_m"], 2)


def _widest(values: Iterable[float | None]) -> float | None:
    return max((v for v in values if v is not None), default=None)


def rows(manifest: Manifest, merged: list[dict[str, Any]], formula: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One row per merged segment with every agreed field; None where there is nothing to say."""
    width = manifest.carriageway_width_m
    out = []
    for segment in merged:
        ds = segment["distresses"]
        per_km = ds["potholes"]["count_per_km"]
        band = rating.iri_band(segment, segment["vci"], formula)
        low = band["iri_visual_estimate_low_m_km"]
        row = dict.fromkeys(FIELDS)
        row.update(
            section_id=f"{manifest.survey_id}:{segment['section_ids'][0]}",
            section_name=f"{manifest.road_name} {segment['start_m'] / 1000:.3f}-{segment['end_m'] / 1000:.3f} km",
            start_km=round(segment["start_m"] / 1000, 4), end_km=round(segment["end_m"] / 1000, 4),
            length_km=round(segment["length_m"] / 1000, 4),
            carriageway_width_m=float(width) if width is not None else None, surface_type=manifest.surface_type,
            potholes_per_km=round(per_km, 2) if per_km is not None else None,
            potholes_judged_share=round(ds["potholes"]["judged_m"] / segment["length_m"], 4),
            cracks_affected_length_pct=_widest(_share_pct(ds[did]) for did in CRACKS),
            ravelling_affected_length_pct=_share_pct(ds["aggregate_loss"]),
            edge_break_affected_length_pct=_share_pct(ds["edge_break"]),
            iri_visual_estimate_low_m_km=low, iri_visual_estimate_high_m_km=band["iri_visual_estimate_high_m_km"],
            iri_visual_estimate_source=band["source"] if low is not None else None,
            **segment["sources"], image_list_sha256=segment["image_list_sha256"])
        out.append(row)
    return out


def check(table: list[dict[str, Any]]) -> None:
    """Raise Hdm4Error unless every row has exactly the agreed fields and claims nothing unsupported."""
    for i, row in enumerate(table):
        if tuple(row) != FIELDS:
            raise Hdm4Error(f"row {i}: the fields are not the agreed ones: "
                            f"missing {sorted(set(FIELDS) - set(row))}, extra {sorted(set(row) - set(FIELDS))}")
        for name in NEVER:
            if row[name] is not None:
                raise Hdm4Error(f"row {i}: {name} holds {row[name]!r}, which a visual survey cannot supply")
        for name in [n for n, (_, empty) in _ALWAYS.items() if empty is None] + list(_ORIGIN):
            if row[name] in (None, ""):
                raise Hdm4Error(f"row {i}: {name} is empty")
        band = [row["iri_visual_estimate_low_m_km"], row["iri_visual_estimate_high_m_km"]]
        if any(v is not None for v in band) and (None in band or row["iri_visual_estimate_source"] != ESTIMATE):
            raise Hdm4Error(f"row {i}: an estimated IRI needs both ends and the source {ESTIMATE}")


def field_list(table: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Each field with its unit, whether it is filled (``yes``, ``partly``, ``no``) and what to know about it."""
    out = []
    for name, (unit, reason) in _ABOUT.items():
        filled = sum(row[name] is not None for row in table)
        state = "no" if filled == 0 else "yes" if filled == len(table) else "partly"
        out.append({"field": name, "unit": unit, "filled": state, "reason": reason or ""})
    return out
