"""Contact sheets: one overview image per section and pass, for a person to check.

Thumbnails are shrunk for viewing. They are never sent for rating; the sheet
links to the native files.
"""

from __future__ import annotations

import html
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

THUMB_W = 480
COLS = 5


def build_sheets(rows: list[dict], out_dir: Path) -> Path:
    """Write ``sheets/<pass>/<section>.jpg`` and ``sheets/index.html``. Returns the index path."""
    groups: dict[tuple[int, str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(int(r["section_index"]), r["section_id"], r["pass_id"])].append(r)
    sheets_dir = out_dir / "sheets"
    index: dict[tuple[int, str], dict[str, tuple[str, int, int]]] = defaultdict(dict)
    for (idx, sid, pid), items in sorted(groups.items()):
        ok = sorted((r for r in items if r["status"] == "ok"), key=lambda r: float(r["target_chainage_m"]))
        rel = ""
        if ok:
            thumbs = []
            for r in ok:
                img = cv2.imread(str(out_dir / r["view_path"]))
                h = int(round(img.shape[0] * THUMB_W / img.shape[1]))
                t = cv2.resize(img, (THUMB_W, h), interpolation=cv2.INTER_AREA)
                label = f"{float(r['target_chainage_m']):.0f} m  {r['speed_kmh']} km/h  sharp {float(r['sharpness']):.0f}"
                cv2.rectangle(t, (0, 0), (THUMB_W, 26), (0, 0, 0), -1)
                cv2.putText(t, label, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
                thumbs.append(t)
            th = max(t.shape[0] for t in thumbs)
            blank = np.zeros((th, THUMB_W, 3), np.uint8)
            thumbs = [cv2.copyMakeBorder(t, 0, th - t.shape[0], 0, 0, cv2.BORDER_CONSTANT) for t in thumbs]
            grid = [np.hstack((thumbs[i:i + COLS] + [blank] * COLS)[:COLS]) for i in range(0, len(thumbs), COLS)]
            path = sheets_dir / pid / f"{sid.replace('+', '_')}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(path), np.vstack(grid), [cv2.IMWRITE_JPEG_QUALITY, 85])
            rel = str(path.relative_to(sheets_dir))
        index[(idx, sid)][pid] = (rel, len(ok), len(items))
    passes = sorted({r["pass_id"] for r in rows})
    lines = ["<!doctype html><meta charset='utf-8'><title>Contact sheets</title>",
             "<style>body{font-family:sans-serif;margin:24px}img{max-width:100%;display:block;margin:4px 0 16px}"
             "h2{margin-top:32px}.gap{color:#a83a2f}</style>",
             "<h1>Contact sheets</h1><p>Overview only. Thumbnails are reduced for viewing; "
             "rating uses the native files under <code>views/</code>.</p>"]
    for (idx, sid), per_pass in sorted(index.items()):
        lines.append(f"<h2 id='s{idx}'>Section {html.escape(sid)}</h2>")
        for pid in passes:
            rel, n_ok, n = per_pass.get(pid, ("", 0, 0))
            cls = "" if n and n_ok == n else " class='gap'"
            lines.append(f"<p{cls}>{html.escape(pid)}: {n_ok} of {n} frames</p>")
            if rel:
                lines.append(f"<img loading='lazy' src='{html.escape(rel)}'>")
    out = sheets_dir / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    return out
