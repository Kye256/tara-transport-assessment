"""Contact sheets: one page per section with the passes side by side, for a person to check.

Thumbnails are shrunk for viewing. They are never sent for rating; each one links
to the native file.
"""

from __future__ import annotations

import html
from collections import defaultdict
from pathlib import Path

import cv2

from condition.frames import section_summary

THUMB_W = 480
STYLE = ("<style>body{font-family:sans-serif;margin:24px}table{border-collapse:collapse}"
         "td,th{border:1px solid #ccc;padding:6px;vertical-align:top;text-align:left}"
         "img{display:block;width:%dpx}.gap,.flag{color:#a83a2f;font-weight:bold}</style>" % THUMB_W)


def _page(sid: str) -> str:
    return f"sections/{sid.replace('+', '_')}.html"


def build_sheets(rows: list[dict], out_dir: Path) -> Path:
    """Write ``sheets/index.html``, one page per section under ``sheets/sections/`` and the thumbnails.

    Returns the index path.
    """
    sheets = out_dir / "sheets"
    passes = sorted({r["pass_id"] for r in rows})
    by_section: dict[tuple[int, str], dict[float, dict[str, dict]]] = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        by_section[(int(r["section_index"]), r["section_id"])][float(r["target_chainage_m"])][r["pass_id"]] = r
    (sheets / "sections").mkdir(parents=True, exist_ok=True)
    for (idx, sid), targets in sorted(by_section.items()):
        lines = [f"<!doctype html><meta charset='utf-8'><title>Section {html.escape(sid)}</title>", STYLE,
                 f"<p><a href='../index.html'>All sections</a></p><h1>Section {html.escape(sid)}</h1>",
                 "<p>Each row is one place on the road. Pictures are reduced for viewing; click one for the "
                 "file used for rating.</p><table><tr><th>Chainage</th>"
                 + "".join(f"<th>{html.escape(p)}</th>" for p in passes) + "</tr>"]
        for ch, per_pass in sorted(targets.items()):
            cells = []
            for p in passes:
                r = per_pass.get(p)
                if r is None or r["status"] != "ok":
                    cells.append(f"<td class='gap'>no frame: {html.escape(r['status'] if r else 'no target')}</td>")
                    continue
                thumb = sheets / "thumbs" / p / sid.replace("+", "_") / (Path(r["view_path"]).stem + ".jpg")
                thumb.parent.mkdir(parents=True, exist_ok=True)
                img = cv2.imread(str(out_dir / r["view_path"]))
                if img is None:
                    raise FileNotFoundError(f"contact: cannot read {out_dir / r['view_path']}")
                small = cv2.resize(img, (THUMB_W, int(round(img.shape[0] * THUMB_W / img.shape[1]))), interpolation=cv2.INTER_AREA)
                cv2.imwrite(str(thumb), small, [cv2.IMWRITE_JPEG_QUALITY, 85])
                flags = f"<span class='flag'>{html.escape(r['flags'])}</span> " if r.get("flags") else ""
                cells.append(f"<td><a href='../../{html.escape(r['view_path'])}'>"
                             f"<img loading='lazy' src='../{html.escape(str(thumb.relative_to(sheets)))}'></a>"
                             f"{flags}{html.escape(str(r['speed_kmh']))} km/h, {html.escape(r['direction'])}</td>")
            lines.append(f"<tr><td>{ch:.0f} m</td>{''.join(cells)}</tr>")
        lines.append("</table>")
        (sheets / _page(sid)).write_text("\n".join(lines))
    summary = section_summary(rows)
    lines = ["<!doctype html><meta charset='utf-8'><title>Contact sheets</title>", STYLE, "<h1>Contact sheets</h1>",
             "<table><tr><th>Pass</th><th>Sections</th><th>Targets</th><th>Frames</th><th>Flagged</th><th>Thin sections</th></tr>"]
    for p in passes:
        mine = [s for s in summary if s["pass_id"] == p]
        lines.append(f"<tr><td>{html.escape(p)}</td><td>{len(mine)}</td><td>{sum(s['targets'] for s in mine)}</td>"
                     f"<td>{sum(s['ok'] for s in mine)}</td><td>{sum(s['flagged'] for s in mine)}</td>"
                     f"<td>{sum(s['thin'] for s in mine)}</td></tr>")
    lines.append("</table><h2>Thin sections</h2>")
    thin = [s for s in summary if s["thin"]]
    if thin:
        lines.append("<ul>" + "".join(
            f"<li class='gap'><a href='{_page(s['section_id'])}'>{html.escape(s['section_id'])}</a> "
            f"{html.escape(s['pass_id'])}: {s['usable']} of {s['targets']} usable ({html.escape(s['causes'])})</li>"
            for s in thin) + "</ul>")
    else:
        lines.append("<p>None.</p>")
    lines.append("<h2>All sections</h2><p>" + " ".join(
        f"<a href='{_page(sid)}'>{html.escape(sid)}</a>" for (_, sid) in sorted(by_section)) + "</p>")
    (sheets / "index.html").write_text("\n".join(lines))
    return sheets / "index.html"
