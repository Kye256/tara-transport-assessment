"""Fail when survey material is tracked in this repository.

The repository is public. Footage, GPS tracks, frames and the files that
describe a real survey must never be committed. Data, picture and page files are
refused unless they are approved in ``APPROVED``, so a new kind of survey output
is stopped without anyone having to list it first. ``.gitignore`` stops an
accidental ``git add``; this check stops a forced one, and runs on every push
and pull request.

Run: ``python tools/tracked_files.py`` (exit 0 when clean, 1 with a list).
Uses only the standard library.
"""

from __future__ import annotations

import fnmatch
import subprocess
import sys
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024

# Checked against the lower-cased path, so upper-case extensions are caught.
FORBIDDEN_EXTENSIONS: dict[str, str] = {
    ".mp4": "video", ".mov": "video", ".avi": "video", ".mkv": "video", ".mts": "video",
    ".gpx": "GPS track", ".kml": "GPS track", ".kmz": "GPS track", ".fit": "GPS track",
    ".nmea": "GPS track", ".tcx": "GPS track",
    ".webm": "video", ".m4v": "video", ".3gp": "video",
    ".jpg": "image frame", ".jpeg": "image frame", ".heic": "image frame",
    ".pem": "key file", ".key": "key file", ".p12": "key file", ".pfx": "key file",
}
# Files that can hold coordinates, ratings, frames or keys: refused unless approved below.
DATA_EXTENSIONS: tuple[str, ...] = (
    ".json", ".jsonl", ".geojson", ".csv", ".tsv", ".yaml", ".yml", ".xlsx", ".xls", ".parquet",
    ".gpkg", ".shp", ".dbf", ".sqlite", ".db", ".zip", ".gz", ".sha256", ".html",
    ".png", ".webp", ".tif", ".tiff", ".bmp",
)
# Lower-case paths. ``*`` stays inside one folder. Before adding a line, check that the file holds no survey
# coordinates, footage, ratings or keys: this repository is public.
APPROVED: tuple[str, ...] = (
    ".claude/settings.json",
    ".github/workflows/*.yml",
    "condition/consensus_rules.yaml",
    "condition/method/*.yaml",
    "condition/survey.example.yaml",
    "data/uganda_main_roads.geojson",
    "data/uganda_main_roads_enriched.geojson",
    # February demo caches. They hold GPS points and are already public; removing them is the owner's decision.
    "data/videos/kasangati_matugga/cache/pipeline_08d3a2b76153.json",
    "data/videos/kasangati_matugga/cache/pipeline_9a2fc1269f29.json",
    "data/videos/matugga_kiteezi/cache/pipeline_e92d8a5ab54a.json",
    "docs/tara-demo-slides.html",
    "docs/submission/tara-demo-slides.html",
    "docs/submission/tara-demo-slides2.html",
    "docs/screenshots/*.png",
)
FORBIDDEN_NAMES: dict[str, str] = {
    "ingest.json": "survey inventory",
    "sync.json": "clock sync result",
    "store-manifest.json": "store manifest",
    "outputs-manifest.json": "outputs store manifest",
    "survey.yaml": "survey manifest",
    "survey.draft.yaml": "survey manifest",
    ".env": "environment file",
}
FORBIDDEN_PATTERNS: dict[str, str] = {
    "video_pass_*.csv": "clock signal export",
    "gps_pass_*.csv": "clock signal export",
    ".env.*": "environment file",
}
FORBIDDEN_FOLDERS: dict[str, str] = {
    "data/namungoonakakiri/": "survey folder",
    "data/surveys/": "survey folder",
    "condition-signals/": "clock signal export",
    "out/": "condition engine output",
    "data/gou_data/": "unlicensed data (see docs/DATA_FILES.md)",
}
# Local data files with unclear redistribution licences (docs/DATA_FILES.md).
FORBIDDEN_PATHS: dict[str, str] = {
    f"data/{name}": "unlicensed data (see docs/DATA_FILES.md)"
    for name in (
        "uganda_roads_unra.geojson", "uganda_health_facilities.geojson",
        "uganda_schools.geojson", "uganda_markets.geojson",
        "uganda_water_points.geojson", "subcounty_population.json",
        "kontur_uganda_population.gpkg",
    )
}


def tracked_files(root: Path) -> list[str]:
    """Paths git tracks under ``root``. Raises if ``root`` is not a git work tree."""
    done = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(
            f"git ls-files failed in {root}: {done.stderr.decode(errors='replace').strip()}")
    return [p for p in done.stdout.decode("utf-8", errors="surrogateescape").split("\0") if p]


def _approved(low: str) -> bool:
    """Whether a lower-cased path matches an approved one, folder by folder."""
    parts = low.split("/")
    return any(
        len(parts) == len(want) and all(fnmatch.fnmatchcase(p, w) for p, w in zip(parts, want))
        for want in (a.split("/") for a in APPROVED)
    )


def reason_for(path: str) -> str | None:
    """Why ``path`` may not be tracked, judged by its name alone, or None if it may."""
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    for folder, why in FORBIDDEN_FOLDERS.items():
        if low.startswith(folder):
            return why
    if low in FORBIDDEN_PATHS:
        return FORBIDDEN_PATHS[low]
    if name in FORBIDDEN_NAMES:
        return FORBIDDEN_NAMES[name]
    for pattern, why in FORBIDDEN_PATTERNS.items():
        if fnmatch.fnmatchcase(name, pattern):
            return why
    for ext, why in FORBIDDEN_EXTENSIONS.items():
        if name.endswith(ext):
            return why
    if name.endswith(DATA_EXTENSIONS) and not _approved(low):
        return "data, picture or page file that is not approved (see APPROVED in tools/tracked_files.py)"
    return None


def violations(root: Path) -> list[str]:
    """One ``path: reason`` line for every tracked file that must not be in the repository."""
    root = Path(root)
    found = []
    for path in tracked_files(root):
        why = reason_for(path)
        if why is None:
            full = root / path
            if full.is_file() and full.stat().st_size > MAX_BYTES:
                why = f"larger than {MAX_BYTES // (1024 * 1024)} MB"
        if why is not None:
            found.append(f"{path}: {why}")
    return found


def main() -> int:
    """Print violations and return the exit code."""
    root = Path(__file__).resolve().parent.parent
    found = violations(root)
    if found:
        print("Survey material must not be tracked in this public repository:")
        for line in found:
            print(f"  {line}")
        print("Remove with `git rm --cached <path>`. If it was pushed, tell the repository owner:")
        print("it stays in the history until that is rewritten.")
        return 1
    print("tracked files: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
