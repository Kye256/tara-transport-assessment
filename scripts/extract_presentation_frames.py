"""
Extract dashcam frames from a route's clip folder for use in slide decks.

Wraps video.video_frames.extract_frames() with sensible defaults for
PowerPoint (~30s interval, 1920px wide) and a stable output folder under
output/presentation_frames/<route>/.

Usage:
    venv/bin/python scripts/extract_presentation_frames.py --route kasangati_matugga
    venv/bin/python scripts/extract_presentation_frames.py --route kasangati_matugga --interval 15
    venv/bin/python scripts/extract_presentation_frames.py --route demo1_kira_kasangati --out /tmp/foo
"""

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from video.video_frames import extract_frames

VIDEOS_DIR = os.path.join(BASE_DIR, "data", "videos")


def list_routes() -> list[str]:
    if not os.path.isdir(VIDEOS_DIR):
        return []
    return sorted(
        d for d in os.listdir(VIDEOS_DIR)
        if os.path.isdir(os.path.join(VIDEOS_DIR, d, "clips"))
    )


def main() -> int:
    routes = list_routes()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--route", required=True, choices=routes,
                        help=f"Route folder under data/videos/. Available: {', '.join(routes) or '(none found)'}")
    parser.add_argument("--interval", type=int, default=30,
                        help="Seconds between sampled frames (default: 30)")
    parser.add_argument("--out", default=None,
                        help="Output directory (default: output/presentation_frames/<route>/)")
    parser.add_argument("--max-width", type=int, default=1920,
                        help="Max frame width in pixels (default: 1920)")
    args = parser.parse_args()

    clips_dir = os.path.join(VIDEOS_DIR, args.route, "clips")
    if not os.path.isdir(clips_dir):
        print(f"ERROR: {clips_dir} not found.", file=sys.stderr)
        return 1

    out_dir = args.out or os.path.join(BASE_DIR, "output", "presentation_frames", args.route)

    print(f"Route:     {args.route}")
    print(f"Clips:     {clips_dir}")
    print(f"Interval:  {args.interval}s")
    print(f"Max width: {args.max_width}px")
    print(f"Output:    {out_dir}")
    print()

    frames = extract_frames(
        clips_dir,
        interval_seconds=args.interval,
        output_dir=out_dir,
        max_width=args.max_width,
    )

    print()
    print(f"Done. {len(frames)} frames written to {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
