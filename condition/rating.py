"""From rater answers to quantities, segment ratings and indices.

A 100 m section carries quantities (metres affected, counts, chainages), not just codes. A longer
segment adds those quantities up and works its extent out again from the sums, so one severe
defect is not averaged away. The indices follow the method file: the ReCAP Visual Condition Index
(partial when items could not be rated), the MoWT 2004 damage index Is (Figure 3.1; not derived
while the method file has no severity rule) and an IRI band that exists only once a formula has been
fitted. Nothing here calls a model, and nothing stands in for a missing value.
"""

from __future__ import annotations

from typing import Any

from condition.method import NOT_VISIBLE, Method, validate_answer

REQUIRED_META = ("section_id", "pass_id", "chainage_start_m", "chainage_end_m", "frame_chainages_m",
                 "spacing_m", "model", "prompt_version", "image_sha256")
MERGE_MUST_MATCH = ("pass_id", "model", "prompt_version", "method_sha256")
VISIBILITY_SOURCE_RATER = "rater"
PARTIAL_LABEL = "partial: rated items only"


class RatingError(ValueError):
    """Ratings cannot be built or combined as asked: provenance missing or inconsistent."""


# --- extent ----------------------------------------------------------------------------------

def extent_code(method: Method, percent: float) -> int:
    """Extent code 1 to 5 for a share of length in percent, from the method's bands.

    TMH9 Part A Table A.2: under 5 is 1, up to 10 is 2, up to 25 is 3, up to 50 is 4, above 50
    is 5. Raises ValueError for zero or less (nothing affected has no extent) or above 100.
    """
    if percent <= 0:
        raise ValueError(f"extent is only given for an affected share above 0, got {percent}")
    if percent > 100:
        raise ValueError(f"extent share cannot exceed 100 percent, got {percent}")
    levels = method.data["extent_scale"]["levels"]
    for code in sorted(levels):
        top = levels[code]["up_to_percent"]
        if percent < top or (levels[code].get("top_included", True) and percent == top):
            return int(code)
    raise ValueError(f"no extent band in method {method.id} covers {percent} percent")


def _extent_from(method: Method, affected_m: float, assessed_m: float) -> int | None:
    """Extent code for an affected length within an assessed length; None when nothing is affected."""
    if affected_m <= 0:
        return None
    return extent_code(method, 100.0 * affected_m / assessed_m)


# --- one section -----------------------------------------------------------------------------

def _provenance(method: Method) -> dict[str, Any]:
    return {"method_id": method.id, "method_version": method.version, "method_sha256": method.sha256}


def _check_meta(meta: dict[str, Any], n_frames: int) -> float:
    """Check section metadata; return the section length in metres."""
    for key in REQUIRED_META:
        if key not in meta or meta[key] is None:
            raise RatingError(f"section metadata lacks {key}")
    length = float(meta["chainage_end_m"]) - float(meta["chainage_start_m"])
    if length <= 0:
        raise RatingError(f"section {meta['section_id']}: chainage_end_m must exceed chainage_start_m")
    if float(meta["spacing_m"]) <= 0:
        raise RatingError(f"section {meta['section_id']}: spacing_m must be positive")
    for key in ("frame_chainages_m", "image_sha256"):
        if len(meta[key]) != n_frames:
            raise RatingError(f"section {meta['section_id']}: {key} has {len(meta[key])} entries "
                              f"for {n_frames} frames")
    return length


def section_rating(method: Method, answer: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Turn one validated answer for a 100 m section into a row of quantities.

    ``meta`` must carry ``section_id``, ``pass_id``, ``chainage_start_m``, ``chainage_end_m``,
    ``frame_chainages_m``, ``spacing_m``, ``model``, ``prompt_version`` and ``image_sha256`` (one
    per frame); a missing one raises RatingError naming it. The answer is checked with
    ``validate_answer`` first. Each frame stands for ``spacing_m`` of road: the assessed length is
    the frames not marked not_visible times the spacing, and a distress's affected length is the
    frames it is seen in times the spacing, both at most the section length. Extent is a share of
    the assessed length.
    """
    for key in REQUIRED_META:
        if key not in meta or meta[key] is None:
            raise RatingError(f"section metadata lacks {key}")
    n_frames = len(meta["frame_chainages_m"])
    length = _check_meta(meta, n_frames)
    validate_answer(method, answer, n_frames)

    spacing = float(meta["spacing_m"])
    by_visibility = {level: 0 for level in method.data["road_visible"]}
    for entry in answer["frames"]:
        by_visibility[entry["road_visible"]] += 1
    visible_frames = n_frames - by_visibility[NOT_VISIBLE]
    assessed = min(visible_frames * spacing, length)
    chainage_of = {i + 1: float(c) for i, c in enumerate(meta["frame_chainages_m"])}

    distresses: dict[str, dict[str, Any]] = {}
    for item in method.asked:
        given = answer["distresses"][item["id"]]
        counted = bool(item.get("count"))
        status = given["status"]
        if status == "present":
            frames = sorted(given["frames"])
            affected = min(len(frames) * spacing, assessed)
            row = {"status": status, "degree": int(given["degree"]), "affected_length_m": affected,
                   "extent": _extent_from(method, affected, assessed),
                   "count": int(given["count"]) if counted else None,
                   "at_m": [chainage_of[f] for f in frames], "reason": None}
        elif status == "absent":
            row = {"status": status, "degree": 0, "affected_length_m": 0.0, "extent": None,
                   "count": 0 if counted else None, "at_m": [], "reason": None}
        else:
            row = {"status": status, "degree": None, "affected_length_m": None, "extent": None,
                   "count": None, "at_m": [], "reason": given["reason"]}
        distresses[item["id"]] = row

    return {
        "section_id": meta["section_id"], "pass_id": meta["pass_id"],
        "chainage_start_m": float(meta["chainage_start_m"]), "chainage_end_m": float(meta["chainage_end_m"]),
        "length_m": length, "spacing_m": spacing,
        "frame_chainages_m": [float(c) for c in meta["frame_chainages_m"]],
        "model": meta["model"], "prompt_version": meta["prompt_version"],
        "image_sha256": list(meta["image_sha256"]),
        **_provenance(method),
        "frames_by_visibility": by_visibility, "visibility_source": VISIBILITY_SOURCE_RATER,
        "assessed_length_m": assessed, "assessed_share": assessed / length,
        "distresses": distresses, "comment": answer.get("comment", ""),
    }


# --- a segment from sections -----------------------------------------------------------------

def _check_mergeable(method: Method, sections: list[dict[str, Any]]) -> None:
    if not sections:
        raise RatingError("no sections to merge")
    first = sections[0]
    for key in MERGE_MUST_MATCH:
        values = sorted({str(s.get(key)) for s in sections})
        if len(values) > 1:
            raise RatingError(f"sections differ in {key} ({values}); merge one pass, model, prompt and method at a time")
    if first["method_sha256"] != method.sha256:
        raise RatingError(f"sections were rated with method_sha256 {first['method_sha256']}, "
                          f"not this method's {method.sha256}")
    ids = [s["section_id"] for s in sections]
    if len(set(ids)) != len(ids):
        raise RatingError(f"a section appears twice: {sorted(i for i in set(ids) if ids.count(i) > 1)}")


def _merge_distress(method: Method, item: dict[str, Any], sections: list[dict[str, Any]]) -> dict[str, Any]:
    did, counted = item["id"], bool(item.get("count"))
    seen = [s for s in sections if s["distresses"][did]["status"] != "not_assessable"]
    not_assessable = len(sections) - len(seen)
    if not seen:
        return {"status": "not_assessable", "degree": None, "max_degree": None, "extent": None,
                "affected_length_m": None, "assessed_length_m": 0.0, "degree_lengths_m": {},
                "worst_at_m": [], "count": None, "count_per_km": None,
                "sections_not_assessable": not_assessable,
                "reason": "not assessable in any section: "
                          + "; ".join(sorted({str(s['distresses'][did]['reason']) for s in sections}))}
    assessed = sum(s["assessed_length_m"] for s in seen)
    affected = sum(s["distresses"][did]["affected_length_m"] for s in seen)
    lengths: dict[int, float] = {}
    for s in seen:
        d = s["distresses"][did]
        if d["status"] == "present":
            lengths[d["degree"]] = lengths.get(d["degree"], 0.0) + d["affected_length_m"]
    count = sum(s["distresses"][did]["count"] for s in seen) if counted else None
    count_per_km = (count / (assessed / 1000.0) if assessed > 0 else None) if counted else None
    if not lengths:
        return {"status": "absent", "degree": 0, "max_degree": 0, "extent": None,
                "affected_length_m": 0.0, "assessed_length_m": assessed, "degree_lengths_m": {},
                "worst_at_m": [], "count": count, "count_per_km": count_per_km,
                "sections_not_assessable": not_assessable, "reason": None}
    dominant = max(lengths, key=lambda deg: (lengths[deg], deg))
    worst = max(lengths)
    worst_at = sorted(c for s in seen if s["distresses"][did]["degree"] == worst
                      for c in s["distresses"][did]["at_m"])
    return {"status": "present", "degree": dominant, "max_degree": worst,
            "extent": _extent_from(method, affected, assessed),
            "affected_length_m": affected, "assessed_length_m": assessed,
            "degree_lengths_m": {str(deg): lengths[deg] for deg in sorted(lengths)},
            "worst_at_m": worst_at, "count": count, "count_per_km": count_per_km,
            "sections_not_assessable": not_assessable, "reason": None}


def merge_sections(method: Method, sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine section rows of one pass into a segment rating.

    Refuses sections that differ in pass, model, prompt version or method hash. Per distress,
    affected lengths and counts are added over the sections where it could be assessed, and the
    extent is worked out from those sums; ``degree`` is the degree covering the greatest length
    (the higher on a tie) and ``max_degree`` and ``worst_at_m`` keep the worst. Extent is a share
    of the road that was seen, which assumes the hidden road is like the seen road; the row carries
    ``assessed_share`` so a reader can judge that.
    """
    sections = list(sections)
    _check_mergeable(method, sections)
    sections.sort(key=lambda s: s["chainage_start_m"])
    first = sections[0]
    length = sum(s["length_m"] for s in sections)
    assessed = sum(s["assessed_length_m"] for s in sections)
    return {
        "pass_id": first["pass_id"], "model": first["model"], "prompt_version": first["prompt_version"],
        **_provenance(method),
        "chainage_start_m": first["chainage_start_m"], "chainage_end_m": sections[-1]["chainage_end_m"],
        "length_m": length, "assessed_length_m": assessed, "assessed_share": assessed / length,
        "section_ids": [s["section_id"] for s in sections],
        "image_sha256": [h for s in sections for h in s["image_sha256"]],
        "visibility_source": sorted({s["visibility_source"] for s in sections}),
        "distresses": {item["id"]: _merge_distress(method, item, sections) for item in method.asked},
    }


# --- indices ---------------------------------------------------------------------------------

def vci(method: Method, distresses: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Visual Condition Index, ReCAP Part B section B.5: VCI = 100 (1 - sum F / sum F max).

    F = degree x extent x weight, summed over the weighted items that were rated (present or
    absent). When any weighted item was not rated the index is over the rated items only, is
    labelled partial and gets no category; it must not be compared with a full VCI. With nothing
    rated the value is None.
    """
    vcfg = method.data["vci"]
    f_max = vcfg["max_degree"] * vcfg["max_extent"]
    included, missing = [], []
    total = top = 0.0
    for item in method.distresses:
        weight = item["vci_weight"]
        if weight is None:
            continue
        given = distresses.get(item["id"])
        status = given.get("status") if given else None
        if status not in ("present", "absent"):
            missing.append(item["id"])
            continue
        included.append(item["id"])
        top += f_max * weight
        if status == "present":
            if given.get("degree") is None or given.get("extent") is None:
                raise ValueError(f"{item['id']}: present needs a degree and an extent for the VCI")
            total += given["degree"] * given["extent"] * weight
    complete = not missing
    value = 100.0 * (1.0 - total / top) if included else None
    category = None
    if complete and value is not None:
        category = next(c["name"] for c in vcfg["categories"] if value >= c["from"])
    return {"value": value, "complete": complete, "label": "full" if complete else PARTIAL_LABEL,
            "included": included, "missing": missing, "category": category}


def _is_band(cfg: dict[str, Any], percent: float) -> int:
    """Figure 3.1 extent band: 0 for up to 10 percent, 1 for up to 50, 2 above."""
    if not 0 < percent <= 100:
        raise ValueError(f"Is extent must be above 0 and at most 100 percent, got {percent}")
    for band, top in enumerate(cfg["extent_bands_percent"]):
        if percent <= top:
            return band
    return len(cfg["extent_bands_percent"])


def _is_lookup(cfg: dict[str, Any], table: str, damage: tuple[int, float] | None) -> int:
    """Look up a (severity, extent percent) pair in one of Figure 3.1's tables; None gives 0."""
    if damage is None:
        return 0
    severity, percent = damage
    if severity not in cfg[table]:
        raise ValueError(f"Is severity must be one of {sorted(cfg[table])}, got {severity}")
    return int(cfg[table][severity][_is_band(cfg, percent)])


def is_index(method: Method, cracking: tuple[int, float] | None, deformation: tuple[int, float] | None,
             repairs: tuple[int, float] | None) -> int:
    """MoWT 2004 damage index Is (1 best to 7), following Figure 3.1.

    Each argument is None (no damage) or ``(severity 1 to 3, extent percent)``. Cracking gives If
    and deformation gives Id; the grid gives a first index from their groups; repairs add a
    correction; the result ends at 7.
    """
    cfg = method.data["is_index"]
    i_f = _is_lookup(cfg, "index", cracking)
    i_d = _is_lookup(cfg, "index", deformation)

    def group(value: int) -> int:
        return next(g for g, members in enumerate(cfg["groups"]) if value in members)

    first = int(cfg["first_index"][group(i_d)][group(i_f)])
    return min(first + _is_lookup(cfg, "repairs_correction", repairs), int(cfg["maximum"]))


def is_from_segment(method: Method, segment: dict[str, Any]) -> dict[str, Any]:
    """Is for a segment, or ``not_derived`` with the method file's reason while it has no severity rule.

    Half of Figure 3.1 is deformation and rutting, graded by depth, which stills cannot measure.
    Until the method file carries a severity rule, no Is is given; counting unseen deformation as
    none would be a silent fallback. The reason comes from ``is_index.blocked``.
    """
    cfg = method.data["is_index"]
    if cfg.get("severity_from_degree") is None:
        return {"value": None, "status": "not_derived",
                "reason": cfg.get("blocked") or "the method file has no severity rule for Is",
                "segment": segment.get("section_ids")}
    raise NotImplementedError("the method file now has a severity rule; build its use through a spec pull request")


def iri_band(segment: dict[str, Any], vci_result: dict[str, Any], formula: dict[str, Any] | None = None) -> dict[str, Any]:
    """An IRI band estimated from the visual index, or ``unavailable`` with the reason.

    Roughness is never measured here, so the result is always labelled ``visual_estimate``. With
    no formula fitted on calibration data, no index, or an index outside every band of the
    formula, both ends are None.
    """
    out = {"iri_visual_estimate_low_m_km": None, "iri_visual_estimate_high_m_km": None,
           "source": "visual_estimate", "formula": formula.get("id") if formula else None,
           "calibration": formula.get("calibration") if formula else None,
           "status": "unavailable", "reason": None}
    if formula is None:
        out["reason"] = "no IRI formula has been fitted on calibration data"
        return out
    value = vci_result.get("value")
    if value is None:
        out["reason"] = "no visual condition index for this segment"
        return out
    for band in formula.get("bands", []):
        if band["vci_from"] <= value <= band["vci_to"]:
            out.update(iri_visual_estimate_low_m_km=band["low"], iri_visual_estimate_high_m_km=band["high"],
                       status="estimated",
                       reason=f"index {value:.1f} ({vci_result.get('label', 'unlabelled')}) "
                              f"in band {band['vci_from']} to {band['vci_to']}")
            return out
    out["reason"] = f"index {value:.1f} is outside the range of formula {formula.get('id')}"
    return out


# --- export ----------------------------------------------------------------------------------

def export_rows(method: Method, segment: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per distress of the method, in file order, with the segment's provenance.

    Distresses a dashcam cannot show are ``not_surveyed`` with the reason, never sound.
    """
    if segment.get("method_sha256") != method.sha256:
        raise RatingError(f"segment method_sha256 {segment.get('method_sha256')} is not this method's {method.sha256}")
    common = {key: segment[key] for key in ("pass_id", "model", "prompt_version", "method_id", "method_version",
                                            "method_sha256", "chainage_start_m", "chainage_end_m", "length_m",
                                            "assessed_share")}
    common["section_ids"] = list(segment["section_ids"])
    common["image_sha256"] = list(segment["image_sha256"])
    blank = {"degree": None, "max_degree": None, "extent": None, "affected_length_m": None,
             "assessed_length_m": None, "degree_lengths_m": {}, "worst_at_m": [], "count": None,
             "count_per_km": None, "sections_not_assessable": None}
    rows = []
    for item in method.distresses:
        row = {"distress": item["id"], "name": item["name"], **common}
        if item["dashcam"] == "no":
            row.update(blank, status="not_surveyed", reason=f"not surveyed by dashcam: {item['dashcam_reason']}")
        else:
            row.update(segment["distresses"][item["id"]])
        rows.append(row)
    return rows
