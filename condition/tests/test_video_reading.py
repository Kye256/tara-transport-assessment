"""Reading the video quickly gives the same pictures and the same motion as reading it slowly."""

import hashlib

import cv2
import numpy as np
import pytest

from condition import clock, frames, sync
from condition.manifest import load_manifest

CAPTURE = cv2.VideoCapture


@pytest.fixture
def clips(survey):
    m = load_manifest(survey)
    return [c for p in m.passes for c in sync.probe_clips(p.clips_dir, m.camera.utc_offset_hours)]


@pytest.fixture
def opened(monkeypatch):
    """Counts jumps in the video, and how many clips are open at once."""
    seen = {"jumps": 0, "open": 0, "most_open": 0}

    class Counted:
        def __init__(self, path):
            self.cap = CAPTURE(path)
            seen["open"] += 1
            seen["most_open"] = max(seen["most_open"], seen["open"])

        def set(self, *args):
            seen["jumps"] += 1
            return self.cap.set(*args)

        def release(self):
            seen["open"] -= 1
            self.cap.release()

        def __getattr__(self, name):
            return getattr(self.cap, name)

    monkeypatch.setattr(cv2, "VideoCapture", Counted)
    return seen


def _targets(clips):
    seconds = (0.0, 0.05, 3.0, 7.33, 20.01, 20.2, 44.44, clips[0].duration_s - 0.15)
    return [frames.Target(chainage_m=10.0 * i, section_index=0, time_utc=clip.start_utc + s, speed_kmh=36.0,
                          direction="increasing", status="ok", vehicle_chainage_m=10.0 * i)
            for i, (clip, s) in enumerate((c, s) for c in clips for s in seconds)]


class _Line:
    def locate(self, chainages):
        return np.zeros(len(chainages)), np.zeros(len(chainages))


def _sharpest_by_jumping(clip, second):
    """The plain way: jump to each candidate moment by itself."""
    best = None
    for d in frames.CANDIDATE_OFFSETS_S:
        t = second + d
        if 0 <= t <= clip.duration_s - 1.0 / clip.fps:
            cap = CAPTURE(clip.path)
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            cap.release()
            if ok and (best is None or frames.sharpness(frame) > best[0]):
                best = (frames.sharpness(frame), t, frame)
    return best


def test_one_jump_a_frame_finds_the_same_pictures(clips, opened, tmp_path):
    targets = _targets(clips)
    rows = frames.extract_pass("p", clips, targets, None, tmp_path, 100, _Line(), "png")
    assert opened["jumps"] <= len(targets)
    assert opened["open"] == 0 and opened["most_open"] == 1
    for row, target in zip(rows, targets):
        clip = next(c for c in clips if c.start_utc <= target.time_utc <= c.end_utc)
        score, second, picture = _sharpest_by_jumping(clip, target.time_utc - clip.start_utc)
        assert (row["status"], row["clip_time_s"], row["sharpness"]) == ("ok", round(second, 3), round(score, 1))
        kept = cv2.imread(str(tmp_path / row["frame_path"]))
        assert hashlib.sha256(kept.tobytes()).digest() == hashlib.sha256(picture.tobytes()).digest()


def test_several_clips_at_once_give_the_motion_in_clip_order(clips, monkeypatch):
    monkeypatch.setattr(clock, "_yaw", lambda a, b: float(b.mean()) - float(a.mean()))  # quick; the reading is under test
    together = clock.yaw_series(clips)
    alone = [clock.yaw_series([clip]) for clip in clips]
    for got, parts in zip(together, zip(*alone)):
        assert np.array_equal(got, np.concatenate(parts))


def test_a_clip_that_fails_stops_the_clock_check(clips, monkeypatch):
    def fail(clip):
        raise OSError("cannot read " + clip.path)
    monkeypatch.setattr(clock, "_clip_yaw", fail)
    with pytest.raises(OSError, match="cannot read"):
        clock.yaw_series(clips)
