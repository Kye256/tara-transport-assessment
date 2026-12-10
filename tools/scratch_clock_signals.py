"""Scratch, not part of the build: export per-half-second motion features and GPS speed/heading.

Used to design the clock method against real footage. Writes no imagery and no coordinates.
Run: TARA_SURVEY_DIR=... venv/bin/python tools/scratch_clock_signals.py OUT_DIR
"""

from __future__ import annotations

import csv
import math
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from condition import ingest  # noqa: E402
from video.gps_utils import haversine, parse_gpx_folder  # noqa: E402

W = 320
FIELDS = ["t_file", "clip", "pairs", "low_mag_mean", "low_mag_med", "all_mag_med", "all_still_frac",
          "up_dx_med", "up_dy_med", "up_mag_med", "mid_dx_med", "absdiff_mean"]


def features(a: np.ndarray, b: np.ndarray) -> list[float]:
    """Flow features between two small grey frames (pixels per frame)."""
    flow = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 21, 3, 5, 1.1, 0)
    h, w = a.shape
    mag = np.linalg.norm(flow, axis=2)
    low = mag[int(0.45 * h): int(0.9 * h), w // 4: 3 * w // 4]
    up = flow[int(0.1 * h): int(0.5 * h)]
    mid = flow[int(0.3 * h): int(0.6 * h)]
    return [float(low.mean()), float(np.median(low)), float(np.median(mag)), float((mag < 0.15).mean()),
            float(np.median(up[..., 0])), float(np.median(up[..., 1])), float(np.median(np.linalg.norm(up, axis=2))),
            float(np.median(mid[..., 0])), float(np.abs(a.astype(np.float32) - b.astype(np.float32)).mean())]


def export_video(clips: list, path: Path) -> None:
    """One row per half second of video."""
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(FIELDS)
        for clip in clips:
            cap = cv2.VideoCapture(clip.path)
            period = max(2, int(round(clip.fps / 2.0)))
            every = max(1, int(round(clip.fps / 10.0)))
            i, prev, bucket = 0, None, []
            while cap.grab():
                starts, ends = i % every == 0, prev is not None
                if starts or ends:
                    ok, frame = cap.retrieve()
                    if not ok:
                        break
                    hh = max(2, int(round(frame.shape[0] * W / frame.shape[1])))
                    grey = cv2.cvtColor(cv2.resize(frame, (W, hh)), cv2.COLOR_BGR2GRAY)
                    if ends:
                        v = features(prev, grey)
                        scale = [clip.fps] * 3 + [1.0] + [clip.fps] * 4 + [1.0]   # pixels per second, except fractions
                        bucket.append([x * k for x, k in zip(v, scale)])
                    prev = grey if starts else None
                i += 1
                if i % period == 0 and bucket:
                    m = np.mean(bucket, axis=0)
                    out.writerow([f"{clip.start_utc + (i - period / 2.0) / clip.fps:.2f}", Path(clip.path).name, len(bucket)]
                                 + [f"{v:.4f}" for v in m])
                    bucket = []
            cap.release()


def export_gps(tps: list[dict], path: Path) -> None:
    """Speed and heading between consecutive fixes, timed at the middle of each interval. No coordinates."""
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["t_gps", "dt_s", "speed_mps", "heading_deg"])
        tps = [p for p in tps if p.get("time") is not None]
        for a, b in zip(tps, tps[1:]):
            dt = b["time"].timestamp() - a["time"].timestamp()
            if dt <= 0:
                continue
            d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
            y = math.sin(math.radians(b["lon"] - a["lon"])) * math.cos(math.radians(b["lat"]))
            x = (math.cos(math.radians(a["lat"])) * math.sin(math.radians(b["lat"]))
                 - math.sin(math.radians(a["lat"])) * math.cos(math.radians(b["lat"])) * math.cos(math.radians(b["lon"] - a["lon"])))
            head = (math.degrees(math.atan2(y, x)) + 360) % 360 if d > 0.5 else float("nan")
            out.writerow([f"{(a['time'].timestamp() + b['time'].timestamp()) / 2:.2f}", f"{dt:.2f}", f"{d / dt:.3f}", f"{head:.2f}"])


def main() -> None:
    root, out = Path(os.environ["TARA_SURVEY_DIR"]), Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for n, g in enumerate(sorted((root / "gpx").glob("*.gpx")), 1):
        tps = parse_gpx_folder(str(g))
        export_gps(tps, out / f"gps_pass_{n}.csv")
        export_video(ingest.pass_clips(root / "clips", 3, tps), out / f"video_pass_{n}.csv")
        print(f"pass_{n} ({g.name}) written")


if __name__ == "__main__":
    main()
