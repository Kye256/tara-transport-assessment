"""The condition report: one HTML file that needs nothing from outside.

It opens with how much of the road is rated, waiting and not rated, before anything about condition.
The map and the strip chart are drawn into the page, without a background map, so the report builds and
opens with no network. Condition is shown by a number or line style as well as by colour.
"""

from __future__ import annotations

import math
from html import escape
from typing import Any

from condition import consensus, segments
from condition.manifest import Manifest
from condition.method import Method

STATE_NAMES = {segments.RATED: "Rated", segments.QUEUED: "Waiting for a person", segments.NOT_RATED: "Not rated"}
CLASS_NAMES = {"none": "None found", "slight": "Slight (degree 1 or 2)", "warning": "Warning (degree 3)",
               "severe": "Severe (degree 4 or 5)", segments.QUEUED: "Waiting for a person", segments.NOT_RATED: "Not rated"}
STATUS_NAMES = {"present": "found", "absent": "not found", segments.QUEUED: "waiting for a person",
                segments.NOT_ASSESSABLE: "could not be assessed", segments.NOT_RATED: "not rated"}
PANEL_SECTIONS = 100        # sections in one row of the strip chart
MAP_WIDTH, MAP_HEIGHT = 960, 420
LABEL_WIDTH, CHART_WIDTH, ROW_HEIGHT = 168, 960, 18

LIMITS = (
    "This is a survey from pictures taken by a dashcam. It is not a full visual inspection and not a structural or "
    "roughness survey.",
    "Faint and narrow cracks are below what the pictures resolve, so \"none found\" does not mean that there are none.",
    "Each length is the number of pictures that show a distress times the spacing between pictures. It is a length of road, "
    "not an area.",
    "Two drives in opposite directions look at different lanes, so they can differ and both be right. Each section shows "
    "the worse of the drives, and lengths and counts of the two are not added up. passes.csv holds each drive by itself.",
    "The accuracy of these ratings against an engineer's survey has not been shown yet.",
)

CSS = """
:root{color-scheme:light;--page:#fff;--ink:#191919;--soft:#666;--line:#e2e2e2;--none:#ececec;--slight:#84b9f3;
--warning:#338ced;--severe:#0e3d7e;--on-slight:#191919;--on-warning:#191919;--on-severe:#fff;--unknown:#8a8a8a;--road:#a6a6a6}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--page:#191919;--ink:#efefef;--soft:#9c9c9c;--line:#3a3a3a;
--none:#2c2c2c;--slight:#1b64be;--warning:#338ced;--severe:#b5d5f8;--on-slight:#fff;--on-warning:#191919;--on-severe:#191919;
--unknown:#9c9c9c;--road:#6b6b6b}}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1000px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:28px;line-height:1.2;margin:0 0 4px}h2{font-size:20px;margin:40px 0 8px}p{max-width:72ch;margin:8px 0}
.soft{color:var(--soft)}table{border-collapse:collapse;font-size:14px;width:100%}
th,td{text-align:left;padding:6px 12px 6px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--soft);font-weight:500}td:first-child{white-space:nowrap}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.wide{overflow-x:auto}.bar{display:flex;gap:2px;height:22px;margin:16px 0 8px}.bar i{display:block}
.shares{display:flex;flex-wrap:wrap;gap:8px 40px;margin:0;padding:0;list-style:none}
.shares strong{display:block;font-size:28px;line-height:1.2;font-variant-numeric:tabular-nums}
.key{display:flex;flex-wrap:wrap;gap:4px 20px;font-size:13px;color:var(--soft);margin:8px 0}
.key span{display:inline-flex;align-items:center;gap:6px}
svg{display:block;width:100%;height:auto}svg.k{width:28px;height:14px;flex:none}
svg text{fill:var(--ink);font-size:11px}svg text.soft{fill:var(--soft)}
.f-none{fill:var(--none)}.f-slight{fill:var(--slight)}.f-warning{fill:var(--warning)}.f-severe{fill:var(--severe)}
.f-not_rated{fill:var(--page);stroke:var(--line)}
svg text.t-slight{fill:var(--on-slight)}svg text.t-warning{fill:var(--on-warning)}svg text.t-severe{fill:var(--on-severe)}
.m{fill:none;stroke-linecap:butt}.m-none{stroke:var(--road);stroke-width:3}.m-slight{stroke:var(--slight);stroke-width:5}
.m-warning{stroke:var(--warning);stroke-width:7}.m-severe{stroke:var(--severe);stroke-width:10}
.m-queued{stroke:var(--unknown);stroke-width:5;stroke-dasharray:2 2}.m-not_rated{stroke:var(--unknown);stroke-width:1}
.hit{fill:transparent;stroke:transparent;pointer-events:all}.hit:hover{stroke:var(--ink);stroke-width:1.5}
path.hit{fill:none;stroke-width:16}path.hit:hover{stroke:var(--ink);stroke-opacity:.25;stroke-width:16}
code{font-size:12px;overflow-wrap:anywhere}
@media print{main{max-width:none;padding:0}h2{break-after:avoid}svg{break-inside:avoid}}
"""
HATCH = ('<defs><pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
         '<rect width="5" height="5" style="fill:var(--page)"/><rect width="1.5" height="5" style="fill:var(--unknown)"/>'
         '</pattern></defs>')


# --- small parts -----------------------------------------------------------------------------

def _e(value: Any) -> str:
    return escape(str(value))


def _km(metres: float) -> str:
    return f"{metres / 1000:.1f}"


def _chainage(metres: float) -> str:
    """A place along the road, such as 1+240."""
    whole = int(round(metres))
    return f"{whole // 1000}+{whole % 1000:03d}"


def _table(head: list[tuple[str, bool]], rows: list[list[Any]]) -> str:
    """A table; ``head`` pairs each title with whether its column holds numbers."""
    def cells(tag: str, values: list[Any]) -> str:
        return "".join(f'<{tag}{" class=n" if number else ""}>{_e(v)}</{tag}>' for v, (_, number) in zip(values, head))
    body = "".join(f"<tr>{cells('td', r)}</tr>" for r in rows)
    return f'<div class="wide"><table><thead><tr>{cells("th", [t for t, _ in head])}</tr></thead><tbody>{body}</tbody></table></div>'


def _fill(cls: str) -> str:
    return 'fill="url(#hatch)"' if cls == segments.QUEUED else f'class="f-{cls}"'


def _about(names: dict[str, str], row: dict[str, Any]) -> str:
    """What a section says when it is pointed at."""
    def other(did: str, d: dict[str, Any]) -> str:
        """What the other drives settled on, where that is not the section's value."""
        said = [f"{pass_id}: degree {p['degree']}, {p['affected_length_m']:g} m" if p["status"] == "present"
                else f"{pass_id}: {STATUS_NAMES[p['status']]}" for pass_id, p in d["passes"].items()
                if pass_id != d["from_pass"] and (p["status"], p["degree"], p["extent"]) != (d["status"], d["degree"], d["extent"])]
        return f" ({'; '.join(said)})" if said else ""

    parts = [f"{row['section_id']}: {CLASS_NAMES[segments.condition_class(row)]}"]
    for did, d in row["distresses"].items():
        if d["status"] == "present":
            count = f", {d['count']} counted" if d["count"] is not None else ""
            parts.append(f"{names[did]}: degree {d['degree']}, {d['affected_length_m']:g} m{count}, {d['confidence']} confidence{other(did, d)}")
        elif d["status"] == "absent" and d["gap_passes"]:
            parts.append(f"{names[did]}: not found{other(did, d)}")
    for status in (segments.QUEUED, segments.NOT_ASSESSABLE):
        held = [names[did] + other(did, d) for did, d in row["distresses"].items() if d["status"] == status]
        if held:
            parts.append(f"{STATUS_NAMES[status].capitalize()}: {', '.join(held)}")
    return "\n".join(parts)


# --- the first section -----------------------------------------------------------------------

def _gaps(table: list[dict[str, Any]], names: dict[str, str]) -> str:
    """How much of what was looked at could not be judged, and what most."""
    looked = [r for r in table if r["state"] != segments.NOT_RATED]
    held = [segments.gaps(r) for r in looked]
    counts = {did: sum(did in g for g in held) for did in names}
    most = sorted((did for did in names if counts[did]), key=lambda did: -counts[did])
    if not most:
        return ""
    return (f"<p><b>In {sum(map(bool, held))} of {len(looked)} sections looked at, something could not be judged</b> from at least one "
            f"drive, for example because the road was wet. Those are gaps in the survey, not sound road, and a section's class speaks "
            f"only for what could be judged. Most often: {', '.join(f'{_e(names[d])} ({counts[d]} sections)' for d in most[:4])}. "
            "All are in gaps.csv with the reason.</p>")


def _coverage(record: dict[str, Any], unknown: list[dict[str, str]], gaps: str) -> str:
    c = record["coverage"]
    bar_fill = {segments.RATED: "var(--warning)", segments.NOT_RATED: "var(--none)",
                segments.QUEUED: "repeating-linear-gradient(45deg,var(--unknown) 0 2px,var(--page) 2px 6px)"}
    bar = "".join(f'<i style="width:{100 * share:.3f}%;background:{bar_fill[s]}"></i>' for s, share in c["shares"].items() if share)
    items = "".join(f"<li>{STATE_NAMES[s]}<strong>{share:.1%}</strong>"
                    f'<span class="soft">{_km(c["lengths_m"][s])} km</span></li>' for s, share in c["shares"].items())
    never = ", ".join(_e(r["name"]) for r in unknown)
    settled = (f"<p>A section counts as waiting when even one of its distresses needs a person. Over the sections that were "
               f"looked at, {c['judgements_settled']} of {c['judgements']} single judgements are settled and {c['judgements_not_assessable']} "
               f"could not be made from any drive.</p>")
    return (f'<section id="coverage"><h2>How much of the road this covers</h2><div class="bar" aria-hidden="true">{bar}</div>'
            f'<ul class="shares">{items}</ul>{settled}{gaps}'
            f"<p><b>Not surveyed at all, on any part of the road:</b> {never}. The reasons are under the limits below.</p></section>")


# --- the map ---------------------------------------------------------------------------------

def _projector(lines: dict[str, dict[str, Any]]):
    """Longitude and latitude to page units, with the scale the same in both directions. Also metres per unit."""
    points = [p for g in lines.values() for p in g["coordinates"]]
    west, east = min(p[0] for p in points), max(p[0] for p in points)
    south, north = min(p[1] for p in points), max(p[1] for p in points)
    squeeze = math.cos(math.radians((south + north) / 2))
    pad = 36
    spans = ((east - west) * squeeze, north - south)
    fits = [room / span for room, span in zip((MAP_WIDTH - 2 * pad, MAP_HEIGHT - 2 * pad), spans) if span > 0]
    scale = min(fits) if fits else 1.0
    left = (MAP_WIDTH - spans[0] * scale) / 2
    top = (MAP_HEIGHT - spans[1] * scale) / 2

    def to_page(point: list[float]) -> tuple[float, float]:
        return left + (point[0] - west) * squeeze * scale, top + (north - point[1]) * scale
    return to_page, 111_320.0 / scale


def _nice(limit: float) -> float:
    """The largest of 1, 2 or 5 times a power of ten that is not above ``limit``."""
    base = 10 ** math.floor(math.log10(limit))
    return next(m * base for m in (5, 2, 1) if m * base <= limit)


def _map(table: list[dict[str, Any]], lines: dict[str, dict[str, Any]], names: dict[str, str]) -> str:
    to_page, metres_per_unit = _projector(lines)
    drawn, hits, marks = [], [], []
    road = table[-1]["end_m"]
    step = 5000 if road > 10_000 else 1000
    for r in table:
        points = [to_page(p) for p in lines[r["section_id"]]["coordinates"]]
        path = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in points)
        drawn.append(f'<path class="m m-{segments.condition_class(r)}" d="{path}"/>')
        hits.append(f'<path class="hit" d="{path}"><title>{_e(_about(names, r))}</title></path>')
        if r["start_m"] % step == 0:
            x, y = points[0]
            marks.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" style="fill:var(--ink)"/>'
                         f'<text x="{x + 8:.1f}" y="{y - 9:.1f}">{r["start_m"] / 1000:g} km</text>')
    bar_m = _nice(160 * metres_per_unit)
    bar = bar_m / metres_per_unit
    bottom = MAP_HEIGHT - 10
    scale = (f'<path d="M12 {bottom - 5}v5h{bar:.1f}v-5" style="fill:none;stroke:var(--soft)"/><text class="soft" x="16" '
             f'y="{bottom - 5}">{f"{bar_m / 1000:g} km" if bar_m >= 1000 else f"{bar_m:g} m"}</text>'
             f'<text class="soft" x="{MAP_WIDTH - 40}" y="16">N ↑</text>')
    key = "".join(f'<span><svg class="k" viewBox="0 0 28 14" aria-hidden="true"><path class="m m-{c}" d="M0 7h28"/></svg>{_e(t)}</span>'
                  for c, t in CLASS_NAMES.items())
    return (f'<h2>Map</h2><p class="soft">Each 100 m section by its worst degree, in the worse of the drives. The line is the road as surveyed; a thicker line is '
            f'worse. Point at a section for what was found there.</p><div class="key">{key}</div>'
            f'<svg viewBox="0 0 {MAP_WIDTH} {MAP_HEIGHT}" role="img" aria-label="Map of the road by worst degree">'
            f"{''.join(drawn)}{''.join(marks)}{scale}{''.join(hits)}</svg>")


# --- the strip chart -------------------------------------------------------------------------

def _cell_class(d: dict[str, Any]) -> str:
    if d["status"] == "present":
        return segments.CLASSES[segments.CLASS_OF_DEGREE[d["degree"]]]
    return {"absent": "none", segments.QUEUED: segments.QUEUED}.get(d["status"], segments.NOT_RATED)


def _strip_panel(rows: list[dict[str, Any]], shown: list[str], names: dict[str, str], unit: float, first: bool) -> str:
    """One stretch of road: a row per distress, a column per section, the degree written in each cell."""
    start = rows[0]["start_m"]
    top = 20
    height = top + (len(shown) + 1) * ROW_HEIGHT + 4
    cells = []

    def x(metres: float) -> float:
        return LABEL_WIDTH + (metres - start) * unit

    def row(n: int, label: str, classes: list[tuple[str, str]]) -> None:
        y = top + n * ROW_HEIGHT
        cells.append(f'<text x="{LABEL_WIDTH - 8}" y="{y + 12}" text-anchor="end">{_e(label)}</text>')
        for r, (cls, text) in zip(rows, classes):
            width = r["length_m"] * unit
            gap = 2 if width >= 12 else 0.5
            cells.append(f'<rect {_fill(cls)} x="{x(r["start_m"]):.1f}" y="{y}" width="{width - gap:.1f}" height="{ROW_HEIGHT - 2}"/>')
            if text and width >= 7:
                cells.append(f'<text class="t-{cls}" x="{x(r["start_m"]) + (width - gap) / 2:.1f}" y="{y + 12}" '
                             f'text-anchor="middle" aria-hidden="true">{text}</text>')

    row(0, "Worst of all", [(segments.condition_class(r), "") for r in rows])
    for n, did in enumerate(shown, 1):
        row(n, names[did], [(_cell_class(r["distresses"][did]), str(r["distresses"][did]["degree"] or "")) for r in rows])
    step = 500 if 500 * unit >= 60 else 1000  # a label needs about 40 units
    for r in rows:
        if r["start_m"] % step == 0:
            cells.append(f'<text class="soft" x="{x(r["start_m"]):.1f}" y="13">{_chainage(r["start_m"])}</text>')
    hits = "".join(f'<rect class="hit" x="{x(r["start_m"]):.1f}" y="{top - 2}" width="{r["length_m"] * unit:.1f}" '
                   f'height="{height - top}"><title>{_e(_about(names, r))}</title></rect>' for r in rows)
    label = f"Condition from {_chainage(start)} to {_chainage(rows[-1]['end_m'])}"
    return (f'<svg viewBox="0 0 {CHART_WIDTH} {height}" role="img" aria-label="{label}">{HATCH if first else ""}'
            f"{''.join(cells)}{hits}</svg>")


def _strip(table: list[dict[str, Any]], names: dict[str, str]) -> str:
    shown = [did for did in names if any(r["distresses"][did]["status"] in ("present", *segments.UNJUDGED[:2]) for r in table)]
    quiet = [names[did] for did in names if did not in shown]
    panels = [table[i:i + PANEL_SECTIONS] for i in range(0, len(table), PANEL_SECTIONS)]
    # Every panel has the scale of the longest, so that a length means the same in all of them.
    unit = (CHART_WIDTH - LABEL_WIDTH) / max(p[-1]["end_m"] - p[0]["start_m"] for p in panels)
    charts = "".join(_strip_panel(p, shown, names, unit, n == 0) for n, p in enumerate(panels))
    key = "".join(f'<span><svg class="k" viewBox="0 0 28 14" aria-hidden="true"><rect {_fill(c)} x=".5" y=".5" width="27" height="13"/>'
                  f"</svg>{_e(t)}</span>" for c, t in CLASS_NAMES.items())
    rest = f'<p class="soft">Not found or waiting anywhere: {_e(", ".join(quiet))}.</p>' if quiet else ""
    return (f'<h2>Condition along the road</h2><p class="soft">One column is one section. The number in a cell is the degree, from 1 '
            f'(slight) to 5 (severe). A distress that could not be assessed is drawn as not rated.</p><div class="key">{key}</div>'
            f"{charts}{rest}")


# --- the tables ------------------------------------------------------------------------------

def _confidence(summary: dict[str, Any]) -> str:
    levels = (("high", "High: the ratings agree"), ("medium", "Medium: one step apart, the more severe kept"),
              (consensus.PERSON, "Decided by a person"), (segments.QUEUED, "Waiting for a person"))
    rows = [[text, summary["sections"][key], summary["found"][key]] for key, text in levels]
    why = "".join(f"<li>{_e(reason.replace('_', ' '))}: {n}</li>" for reason, n in summary["queue_reasons"].items())
    waiting = f"<p>Why single judgements wait (one can have several reasons):</p><ul>{why}</ul>" if why else ""
    return (f"<h2>Confidence</h2><p><b>{_e(consensus.NOTE)}</b></p>"
            + _table([("Confidence", False), ("Sections", True), ("Judgements where a distress was seen", True)], rows)
            + '<p class="soft">Most judgements are "not found", and ratings agree on those easily. The last column leaves '
              f"them out.</p>{waiting}")


def _segments(merged: list[dict[str, Any]], table: list[dict[str, Any]], names: dict[str, str], min_length_m: float) -> str:
    by_id = {r["section_id"]: r for r in table}
    rows = []
    for s in merged:
        found = sorted(((did, d) for did, d in s["distresses"].items() if d["status"] == "present"),
                       key=lambda f: (-f[1]["max_degree"], -f[1]["affected_length_m"]))
        main = "; ".join(f"{names[did]}: degree {d['degree']}" + (f" (worst {d['max_degree']} at {d['worst_section_id']})"
                         if d["max_degree"] != d["degree"] else "") + f", extent {d['extent']}, {d['affected_length_m']:g} m"
                         for did, d in found[:3])
        if len(found) > 3:
            main += f"; and {len(found) - 3} more"
        states = s["state_lengths_m"]
        unsettled = [f"{states[k]:g} m {STATE_NAMES[k].lower()}" for k in (segments.QUEUED, segments.NOT_RATED) if states[k]]
        partly = sum(by_id[i]["length_m"] for i in s["section_ids"] if by_id[i]["state"] == segments.RATED and segments.gaps(by_id[i]))
        if partly:
            unsettled.append(f"{partly:g} m rated with gaps")
        nothing = "none found" if any(segments.condition_class(by_id[i]) in segments.CLASSES for i in s["section_ids"]) else "not known"
        rows.append([f"{_chainage(s['start_m'])} to {_chainage(s['end_m'])}", f"{s['length_m']:g}", main or nothing,
                     ", ".join(unsettled) or "all rated"])
    return (f'<h2>Homogeneous sections</h2><p class="soft">The road is cut where the worst degree changes class. A stretch under '
            f"{min_length_m:g} m joins its nearest neighbour in class. Up to three distresses are listed, the worst first. All values "
            "are in the segment files.</p>"
            + _table([("From and to", False), ("Length (m)", True), ("Main distresses", False), ("Not settled", False)], rows))


def _limits(unknown: list[dict[str, str]]) -> str:
    items = "".join(f"<li>{_e(text)}</li>" for text in LIMITS)
    return (f"<h2>Limits of the method</h2><ul>{items}</ul><h3>Not surveyed, and why</h3>"
            + _table([("Item", False), ("Reason", False)], [[r["name"], r["reason"]] for r in unknown]))


def _sources(method: Method, record: dict[str, Any]) -> str:
    runs = [[r["run_id"], r["model"], r["prompt_version"], r["prompt_sha256"][:12]] for r in record["runs"]]
    files = [["Rating method", f"{method.id} {method.version}", record["method_sha256"][:12]],
             ["Consensus rules", f"{record['rules_id']} {record['rules_version']}", record["rules_sha256"][:12]],
             ["Consensus", record["consensus"], record["consensus_sha256"][:12]]]
    return ("<h2>Sources</h2>"
            + _table([("Rating run", False), ("Model", False), ("Prompt", False), ("SHA-256 starts", False)], runs)
            + _table([("File", False), ("Version", False), ("SHA-256 starts", False)], files)
            + '<p class="soft">The full hashes are in export.json, and the hash of every picture is in sections.csv.</p>')


def render(manifest: Manifest, method: Method, summary: dict[str, Any], record: dict[str, Any], table: list[dict[str, Any]],
           merged: list[dict[str, Any]], lines: dict[str, dict[str, Any]], unknown: list[dict[str, str]]) -> str:
    """The report as one HTML page.

    ``table`` is the 100 m table, ``merged`` the homogeneous sections, ``lines`` the geometry of each
    section by id, and ``unknown`` what was not surveyed. Nothing is read or fetched here.
    """
    names = {item["id"]: item["name"] for item in method.asked}
    title = f"Road condition from dashcam pictures: {_e(manifest.road_name)}"
    head = (f"<h1>{title}</h1><p class=soft>{_km(record['coverage']['length_m'])} km, {_e(manifest.surface_type.replace('_', ' '))}. "
            f"Survey {_e(manifest.survey_id)}, consensus {_e(record['consensus'])}.</p>")
    body = "".join((head, _coverage(record, unknown, _gaps(table, names)), _map(table, lines, names), _strip(table, names), _confidence(summary),
                    _segments(merged, table, names, record["homogeneous_min_length_m"]), _limits(unknown), _sources(method, record)))
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
            f'initial-scale=1"><title>{title}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>\n')
