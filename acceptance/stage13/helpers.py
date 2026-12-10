"""A stand-in bucket and a small survey folder for the store tests.

The store may call only ``put_object``, ``head_object`` and ``get_object`` on its client, with the
argument names boto3 uses. Anything else fails here, so the tests and the real bucket agree.
"""

from __future__ import annotations

import base64
import hashlib
import io
from datetime import timedelta
from pathlib import Path

from acceptance.stage01.helpers import T_A, T_B, UTC_OFFSET, write_clip, write_gpx, write_truncated

BUCKET = "test-bucket"


def _missing(key: str) -> Exception:
    from botocore.exceptions import ClientError
    return ClientError({"Error": {"Code": "NoSuchKey", "Message": f"no such key: {key}"},
                        "ResponseMetadata": {"HTTPStatusCode": 404}}, "GetObject")


class FakeBucket:
    """Objects in memory, with a log of calls. ``fail_put_after`` makes a later upload fail, like a dropped link."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.metadata: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail_put_after: int | None = None

    def puts(self) -> list[str]:
        return [key for op, key in self.calls if op == "put_object"]

    def gets(self) -> list[str]:
        return [key for op, key in self.calls if op == "get_object"]

    def put_object(self, *, Bucket: str, Key: str, Body, ContentMD5: str, Metadata: dict | None = None, **_) -> dict:
        assert Bucket == BUCKET
        if self.fail_put_after is not None and len(self.puts()) >= self.fail_put_after:
            raise ConnectionError("connection dropped during upload")
        data = Body if isinstance(Body, bytes) else Body.read()
        if base64.b64encode(hashlib.md5(data).digest()).decode() != ContentMD5:
            raise ValueError("BadDigest: Content-MD5 does not match the body")
        self.calls.append(("put_object", Key))
        self.objects[Key], self.metadata[Key] = data, dict(Metadata or {})
        return {"ETag": f'"{hashlib.md5(data).hexdigest()}"'}

    def head_object(self, *, Bucket: str, Key: str, **_) -> dict:
        assert Bucket == BUCKET
        self.calls.append(("head_object", Key))
        if Key not in self.objects:
            raise _missing(Key)
        return {"ContentLength": len(self.objects[Key]), "Metadata": dict(self.metadata[Key])}

    def get_object(self, *, Bucket: str, Key: str, **_) -> dict:
        assert Bucket == BUCKET
        self.calls.append(("get_object", Key))
        if Key not in self.objects:
            raise _missing(Key)
        return {"Body": io.BytesIO(self.objects[Key]), "ContentLength": len(self.objects[Key])}


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_survey(root: Path) -> dict:
    """Two passes in one clips folder, clutter from another month, one truncated clip after the passes."""
    from condition import cli
    clips = root / "clips"
    a = [write_clip(clips, T_A + timedelta(seconds=30 * k), 30).name for k in range(2)]
    b = [write_clip(clips, T_B + timedelta(seconds=30 * k), 30).name for k in range(3)]
    clutter = write_clip(clips, T_A - timedelta(days=200), 5).name
    truncated = write_truncated(clips, T_B + timedelta(minutes=5)).name
    gpx = [write_gpx(root / "gpx" / "2026-12-10 10_00_00.gpx", T_A, 60),
           write_gpx(root / "gpx" / "2026-12-10 10_02_00.gpx", T_B, 90)]
    out = root / "ingest"
    assert cli.main(["ingest", str(clips), *map(str, gpx), "--utc-offset-hours", str(UTC_OFFSET), "--out", str(out)]) == 0
    return {"clips_dir": clips, "ingest": out / "ingest.json", "pass_clips": sorted(a + b), "gpx": gpx,
            "clutter": clutter, "truncated": truncated}
