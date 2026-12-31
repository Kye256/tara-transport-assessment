"""The condition table as the appraisal's inputs, or an error that says what is missing.

The appraisal needs a roughness (IRI) and this survey does not measure one, so a person gives it with
its source. Nothing here fills a gap: a missing surface type, IRI, traffic or cost stops the hand-off.
"""

from __future__ import annotations

import math
from typing import Any

from condition import segments
from config.parameters import VOC_RATES
from engine.deterioration import SURFACE_MAP

SOURCE = "condition_engine"
NOT_GIVEN = {
    "condition_rating": "good, fair or poor needs a full condition index; a dashcam gives a partial one",
    "overall_condition": "the appraisal works its 0 to 100 score out from IRI; the survey has no such score of its own",
    "drainage_condition": "drainage is not surveyed from a dashcam",
}
# app.py: no saving in operating cost up to the first IRI, the full saving from the second.
VOC_IRI_NONE = 4.0
VOC_IRI_FULL = 14.0


class AppraisalError(ValueError):
    """The appraisal cannot run on what was given."""


def _positive(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise AppraisalError(f"{what} must be a number above 0, got {value!r}")
    return float(value)


def _surface(rows: list[dict[str, str]]) -> str:
    missing = [r["section_id"] for r in rows if not (r.get("surface_type") or "").strip()]
    if missing:
        raise AppraisalError(f"surface_type is missing for {', '.join(missing)}; it comes from the survey manifest")
    found = sorted({r["surface_type"].strip() for r in rows})
    if len(found) > 1:
        raise AppraisalError(f"the road has more than one surface type ({', '.join(found)}); appraise each part by itself")
    if found[0] not in SURFACE_MAP:
        raise AppraisalError(f"the appraisal does not know the surface type {found[0]!r}; it knows {', '.join(SURFACE_MAP)}")
    return found[0]


def condition_store(rows: list[dict[str, str]], *, iri_m_km: float | None, iri_source: str) -> dict[str, Any]:
    """The appraisal's condition record from the rows of ``sections.csv``.

    ``iri_m_km`` is the road's roughness and ``iri_source`` says how it is known; both come from a
    person. What the survey cannot say is named in ``not_given`` and left out. Raises AppraisalError
    naming whatever is missing.
    """
    if not rows:
        raise AppraisalError("the table has no sections")
    surface = _surface(rows)
    rated = [r for r in rows if r["state"] == segments.RATED]
    if not rated:
        raise AppraisalError("no section of the road is rated yet; there is nothing to hand over")
    iri = _positive(iri_m_km, "the IRI in m/km (this survey does not measure it)")
    if not (iri_source or "").strip():
        raise AppraisalError("the IRI needs a source: say which instrument or survey it comes from")
    length_m = sum(float(r["length_m"]) for r in rows)
    found = [key.removesuffix("_status") for key in rows[0]
             if key.endswith("_status") and any(r[key] == "present" for r in rows)]
    return {"source": SOURCE, "surface_type": surface, "iri": iri, "iri_source": iri_source.strip(),
            "road_length_km": length_m / 1000.0, "judged_share": sum(float(r["length_m"]) for r in rated) / length_m,
            "defects": found,
            "sections": [{"section_index": int(r["section_index"]), "section_id": r["section_id"], "surface_type": surface,
                          "length_km": float(r["length_m"]) / 1000.0, "state": r["state"],
                          "defects": [did for did in found if r[f"{did}_status"] == "present"]} for r in rows],
            "not_given": dict(NOT_GIVEN)}


def cba_inputs(store: dict[str, Any], *, base_adt: float | None, growth_rate: float | None,
               construction_cost_total: float | None, **more: Any) -> dict[str, Any]:
    """Arguments for ``engine.cba.run_cba`` from a condition record and the project's own figures.

    Vehicle operating costs without the project are scaled by IRI as ``app.py`` does: none of the
    saving at 4 m/km or below, all of it at 14 or above. ``more`` passes further arguments through.
    """
    adt = _positive(base_adt, "base_adt")
    cost = _positive(construction_cost_total, "construction_cost_total")
    if isinstance(growth_rate, bool) or not isinstance(growth_rate, (int, float)) or not math.isfinite(growth_rate):
        raise AppraisalError(f"growth_rate must be a number such as 0.035, got {growth_rate!r}")
    share = (_positive(store.get("iri"), "iri") - VOC_IRI_NONE) / (VOC_IRI_FULL - VOC_IRI_NONE)
    share = max(0.0, min(1.0, share))
    with_project, without = VOC_RATES["with_project"], VOC_RATES["without_project"]
    return {**more, "base_adt": adt, "growth_rate": float(growth_rate), "construction_cost_total": cost,
            "road_length_km": _positive(store.get("road_length_km"), "road_length_km"),
            "voc_without": {c: with_project[c] + share * (without[c] - with_project[c]) for c in without}}
