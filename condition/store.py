"""Survey store: one verified copy of a survey's clips and GPX files in a private bucket.

``python -m condition store push <ingest.json> --clips-dir DIR --survey-id ID [--also NAME] [--execute]``
``python -m condition store pull <survey_id> --to DIR``

The bucket speaks the S3 interface (Cloudflare R2). Settings come from the
environment only. Every pulled file is checked against the manifest's size and
SHA-256 before it is put in place; there is no unverified copy.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

ENV_ENDPOINT = "TARA_STORE_ENDPOINT"
ENV_BUCKET = "TARA_STORE_BUCKET"
ENV_KEY_ID = "TARA_STORE_ACCESS_KEY_ID"
ENV_SECRET = "TARA_STORE_SECRET_ACCESS_KEY"
ENV_NAMES = (ENV_ENDPOINT, ENV_BUCKET, ENV_KEY_ID, ENV_SECRET)
MANIFEST_NAME = "store-manifest.json"
KINDS = ("clip", "extra", "gpx")
CHUNK = 1 << 20
NOT_FOUND_CODES = ("NoSuchKey", "404", "NotFound")


class StoreError(RuntimeError):
    """The store is not configured, or what it holds does not match what was expected."""


def client_from_env() -> tuple[object, str]:
    """An S3 client for the store and the bucket name, from the TARA_STORE_* variables.

    Raises StoreError naming the first variable that is unset.
    """
    for name in ENV_NAMES:
        if not os.environ.get(name):
            raise StoreError(f"store: environment variable {name} is not set. The store needs "
                             f"{', '.join(ENV_NAMES)}.")
    import boto3  # imported here so the rest of the package works without the store configured

    client = boto3.client(
        "s3",
        endpoint_url=os.environ[ENV_ENDPOINT],
        aws_access_key_id=os.environ[ENV_KEY_ID],
        aws_secret_access_key=os.environ[ENV_SECRET],
        region_name="auto",
    )
    return client, os.environ[ENV_BUCKET]


def survey_prefix(survey_id: str) -> str:
    """Where a survey lives in the bucket."""
    return f"surveys/{survey_id}/"


def file_digests(path: Path) -> tuple[str, str, int]:
    """SHA-256 (hex), MD5 (base64, as Content-MD5 wants it) and size of a file, read in pieces."""
    sha, md5, size = hashlib.sha256(), hashlib.md5(), 0
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            sha.update(chunk)
            md5.update(chunk)
            size += len(chunk)
    return sha.hexdigest(), base64.b64encode(md5.digest()).decode(), size


def _is_missing(error: ClientError) -> bool:
    """True when the bucket says the object does not exist."""
    return error.response.get("Error", {}).get("Code") in NOT_FOUND_CODES


def _head(client, bucket: str, key: str) -> dict | None:
    """Size and metadata of an object, or None when it is not there."""
    try:
        return client.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if _is_missing(e):
            return None
        raise


def _read_small(client, bucket: str, key: str) -> bytes | None:
    """A small object's bytes (the manifest), or None when it is not there."""
    try:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as e:
        if _is_missing(e):
            return None
        raise


def plan_push(ingest_path: Path, clips_dir: Path, survey_id: str, also: tuple[str, ...] = ()) -> list[dict]:
    """The files a push would send: pass clips, named extras and each pass's GPX file.

    Each entry has key, kind, name, bytes, sha256, plus path and md5 for the upload.
    Raises StoreError for an extra that ingest.json does not list or that is not in the folder,
    and for a listed file that is missing. Nothing outside ingest.json can be planned.
    """
    ingest = json.loads(Path(ingest_path).read_text())
    prefix, clips_dir = survey_prefix(survey_id), Path(clips_dir)
    listed = {f["name"] for f in ingest["files"]}
    wanted: list[tuple[str, str, Path, str]] = []
    in_pass = sorted({name for p in ingest["passes"] for name in p["clips"]})
    for name in in_pass:
        wanted.append(("clip", name, clips_dir / name, f"{prefix}clips/{name}"))
    for name in also:
        if name not in listed or not (clips_dir / name).is_file():
            raise StoreError(f"store: --also {name} is refused: it must be a file in {clips_dir} "
                             f"that {ingest_path} lists.")
        if name not in in_pass:
            wanted.append(("extra", name, clips_dir / name, f"{prefix}clips/{name}"))
    for p in ingest["passes"]:
        gpx = Path(p["gpx"])
        wanted.append(("gpx", gpx.name, gpx, f"{prefix}gpx/{gpx.name}"))
    plan = []
    for kind, name, path, key in wanted:
        if not path.is_file():
            raise StoreError(f"store: {path} is listed in {ingest_path} but is not on disk.")
        sha, md5, size = file_digests(path)
        plan.append({"key": key, "kind": kind, "name": name, "bytes": size, "sha256": sha, "path": path, "md5": md5})
    return plan


def _manifest_files(plan: list[dict]) -> list[dict]:
    """The plan as it is written in the manifest: no local paths."""
    return [{k: f[k] for k in ("key", "kind", "name", "bytes", "sha256")} for f in plan]


def push(client, bucket: str, ingest_path: Path, clips_dir: Path, survey_id: str,
         also: tuple[str, ...] = (), execute: bool = False) -> dict:
    """Send a survey to the bucket and return its manifest. A dry run unless ``execute``.

    Each file goes in one request with Content-MD5 (the server rejects a damaged
    upload) and its SHA-256 as metadata; its size is then read back. The manifest
    is written last. A rerun skips objects already present with the same size and
    SHA-256. A survey id that already has a manifest listing different files is
    refused with StoreError.
    """
    plan = plan_push(ingest_path, clips_dir, survey_id, tuple(also))
    files = _manifest_files(plan)
    prefix = survey_prefix(survey_id)
    total = sum(f["bytes"] for f in files)
    if not execute:
        for f in files:
            print(f"  {f['kind']:<5} {f['name']}  {f['bytes']:,} bytes")
        print(f"Dry run: {len(files)} files, {total / 1e9:.2f} GB would be sent to {prefix} in bucket "
              f"'{bucket}'. Nothing was sent. Add --execute to send.")
        return {"survey_id": survey_id, "files": files}

    existing = _read_small(client, bucket, prefix + MANIFEST_NAME)
    if existing is not None:
        held = json.loads(existing)
        if held["files"] == files:
            print(f"[store] survey '{survey_id}' is already in the bucket with these files. Nothing to send.")
            return held
        raise StoreError(f"store: survey '{survey_id}' is already in the bucket with different files. "
                         "A survey id is never overwritten; use a new id.")

    sent = 0
    for n, f in enumerate(plan, 1):
        held = _head(client, bucket, f["key"])
        if (held is not None and held.get("ContentLength") == f["bytes"]
                and held.get("Metadata", {}).get("sha256") == f["sha256"]):
            continue
        with open(f["path"], "rb") as body:
            client.put_object(Bucket=bucket, Key=f["key"], Body=body, ContentMD5=f["md5"],
                              Metadata={"sha256": f["sha256"]})
        arrived = _head(client, bucket, f["key"])
        if arrived is None or arrived.get("ContentLength") != f["bytes"]:
            raise StoreError(f"store: {f['name']} did not arrive whole (sent {f['bytes']} bytes, bucket reports "
                             f"{None if arrived is None else arrived.get('ContentLength')}). Run the push again.")
        sent += 1
        print(f"[store] {n}/{len(plan)} sent {f['name']}")
    manifest = {"survey_id": survey_id, "created_utc": datetime.now(timezone.utc).isoformat(), "files": files}
    body = json.dumps(manifest, indent=2).encode()
    client.put_object(Bucket=bucket, Key=prefix + MANIFEST_NAME, Body=body,
                      ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode(), Metadata={})
    print(f"[store] survey '{survey_id}': {sent} files sent, {len(plan) - sent} already there, "
          f"{total / 1e9:.2f} GB in all. Manifest written.")
    return manifest


def _local_matches(path: Path, entry: dict) -> bool:
    """True when a file on disk has the manifest's size and SHA-256."""
    return path.is_file() and path.stat().st_size == entry["bytes"] and file_digests(path)[0] == entry["sha256"]


def pull(client, bucket: str, survey_id: str, to: Path, kinds: tuple[str, ...] = KINDS) -> dict:
    """Download a survey into ``to/clips`` and ``to/gpx`` and return its manifest.

    A file is written under a temporary name and moved into place only after its
    size and SHA-256 match the manifest. A mismatch raises StoreError naming the
    file and leaves no copy of it. Files already present and correct are skipped.
    """
    raw = _read_small(client, bucket, survey_prefix(survey_id) + MANIFEST_NAME)
    if raw is None:
        raise StoreError(f"store: no survey '{survey_id}' in bucket '{bucket}' (no manifest found).")
    manifest = json.loads(raw)
    fetched = 0
    for entry in manifest["files"]:
        if entry["kind"] not in kinds:
            continue
        dest = Path(to) / ("gpx" if entry["kind"] == "gpx" else "clips") / entry["name"]
        if _local_matches(dest, entry):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        sha, size = hashlib.sha256(), 0
        try:
            stream = client.get_object(Bucket=bucket, Key=entry["key"])["Body"]
        except ClientError as e:
            if _is_missing(e):
                raise StoreError(f"store: {entry['name']} is in the manifest of '{survey_id}' but not in the bucket.") from e
            raise
        with open(part, "wb") as out:
            while chunk := stream.read(CHUNK):
                out.write(chunk)
                sha.update(chunk)
                size += len(chunk)
        if size != entry["bytes"] or sha.hexdigest() != entry["sha256"]:
            part.unlink()
            dest.unlink(missing_ok=True)
            raise StoreError(f"store: {entry['name']} in the bucket does not match the manifest of '{survey_id}' "
                             f"(expected {entry['bytes']} bytes, got {size}; checksum "
                             f"{'matches' if sha.hexdigest() == entry['sha256'] else 'differs'}). No copy was kept.")
        part.replace(dest)
        fetched += 1
    print(f"[store] survey '{survey_id}': {fetched} files downloaded and verified into {to}")
    return manifest


# --- prepared outputs ---------------------------------------------------------------------------

ENV_OUT_BUCKET = "TARA_OUTPUTS_BUCKET"
ENV_OUT_KEY_ID = "TARA_OUTPUTS_ACCESS_KEY_ID"
ENV_OUT_SECRET = "TARA_OUTPUTS_SECRET_ACCESS_KEY"
ENV_OUT_NAMES = (ENV_ENDPOINT, ENV_OUT_BUCKET, ENV_OUT_KEY_ID, ENV_OUT_SECRET)
OUTPUTS_MANIFEST_NAME = "outputs-manifest.json"
OUTPUT_FILES = ("sync.json", "centreline.json", "sections.geojson", "reference.json", "pass_agreement.csv",
                "frames.csv", "section_frames.csv", "coverage.json")
OUTPUT_FOLDERS = ("frames", "views")
SNAPSHOT_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def outputs_client_from_env() -> tuple[object, str]:
    """An S3 client for the outputs bucket and its name, from TARA_STORE_ENDPOINT and TARA_OUTPUTS_*."""
    for name in ENV_OUT_NAMES:
        if not os.environ.get(name):
            raise StoreError(f"store: environment variable {name} is not set. Outputs need "
                             f"{', '.join(ENV_OUT_NAMES)}.")
    import boto3

    client = boto3.client("s3", endpoint_url=os.environ[ENV_ENDPOINT], aws_access_key_id=os.environ[ENV_OUT_KEY_ID],
                          aws_secret_access_key=os.environ[ENV_OUT_SECRET], region_name="auto")
    return client, os.environ[ENV_OUT_BUCKET]


def settings_of(m) -> dict:
    """The survey settings that decide what the outputs are, without any path on this machine."""
    cam = m.camera
    return {
        "survey_id": m.survey_id,
        "chainage_origin": {"lat": m.origin_lat, "lon": m.origin_lon},
        "road_end": None if m.end_lat is None else {"lat": m.end_lat, "lon": m.end_lon},
        "camera": {"utc_offset_hours": cam.utc_offset_hours, "clock_correction_s": cam.clock_correction_s,
                   "view_ahead_m": cam.view_ahead_m,
                   "crop": None if cam.crop is None else {k: getattr(cam.crop, k) for k in ("x", "y", "width", "height")}},
        "passes": [{"id": p.id, "primary": p.primary, "gpx": Path(p.gpx).name} for p in m.passes],
        "section_length_m": m.section_length_m, "frame_spacing_m": m.frame_spacing_m, "image_format": m.image_format,
    }


def outputs_prefix(survey_id: str, name: str) -> str:
    """Where a named set of outputs lives in the bucket."""
    if not SNAPSHOT_NAME.fullmatch(name or ""):
        raise StoreError(f"store: the name {name!r} is refused: use 1 to 64 letters, digits, - and _.")
    if not SNAPSHOT_NAME.fullmatch(survey_id or ""):
        raise StoreError(f"store: the survey id {survey_id!r} is refused as a name: use letters, digits, - and _.")
    return f"{survey_prefix(survey_id)}outputs/{name}/"


def plan_outputs(out_dir: Path, prefix: str) -> list[dict]:
    """The files a push of outputs would send, checked against frames.csv. Raises StoreError if they are not whole."""
    import csv

    out_dir = Path(out_dir)
    for name in OUTPUT_FILES:
        if not (out_dir / name).is_file():
            raise StoreError(f"store: {out_dir / name} is missing: the outputs are not finished. "
                             "Run `python -m condition all` first.")
    with open(out_dir / "frames.csv", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["status"] == "ok"]
    listed: dict[str, str | None] = {}
    for r in rows:
        listed.setdefault(r["frame_path"], None)
        listed[r["view_path"]] = r["view_sha256"]
    for rel in listed:
        top = Path(rel).parts[0] if Path(rel).parts else ""
        if Path(rel).is_absolute() or ".." in Path(rel).parts or top not in OUTPUT_FOLDERS:
            raise StoreError(f"store: frames.csv names {rel}, which is not under {' or '.join(OUTPUT_FOLDERS)}.")
    for folder in OUTPUT_FOLDERS:
        for path in sorted((out_dir / folder).rglob("*")) if (out_dir / folder).is_dir() else []:
            if path.is_file() and path.relative_to(out_dir).as_posix() not in listed:
                raise StoreError(f"store: {path} is not listed in frames.csv. It may be left over from an earlier "
                                 "run; remove it or prepare the outputs again in an empty folder.")
    plan = []
    for rel in list(OUTPUT_FILES) + sorted(listed):
        path = out_dir / rel
        if not path.is_file():
            raise StoreError(f"store: {path} is listed in frames.csv but is not on disk.")
        sha, md5, size = file_digests(path)
        if listed.get(rel) and listed[rel] != sha:
            raise StoreError(f"store: {path} does not match the hash recorded for it in frames.csv.")
        plan.append({"key": f"{prefix}files/{rel}", "path": rel, "bytes": size, "sha256": sha, "md5": md5})
    return plan


def _code_commit() -> str | None:
    import subprocess
    done = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def _put(client, bucket: str, **kw) -> None:
    try:
        client.put_object(Bucket=bucket, **kw)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("AccessDenied", "403", "Forbidden"):
            raise StoreError(f"store: the bucket refused to write {kw['Key']}: the key in {ENV_OUT_KEY_ID} cannot "
                             f"write to bucket '{bucket}'. It needs a read and write key for that bucket.") from e
        raise


def push_outputs(client, bucket: str, m, survey_id: str, name: str, execute: bool = False) -> dict:
    """Send a survey's prepared outputs under a name and return their manifest. A dry run unless ``execute``."""
    prefix = outputs_prefix(survey_id, name)
    plan = plan_outputs(m.out_dir, prefix)
    files = [{k: f[k] for k in ("key", "path", "bytes", "sha256")} for f in plan]
    settings = settings_of(m)
    total = sum(f["bytes"] for f in files)
    if not execute:
        for f in files[:len(OUTPUT_FILES)]:
            print(f"  {f['path']}  {f['bytes']:,} bytes")
        print(f"  and {len(files) - len(OUTPUT_FILES)} frame files")
        print(f"Dry run: {len(files)} files, {total / 1e9:.2f} GB would be sent to {prefix} in bucket "
              f"'{bucket}'. Nothing was sent. Add --execute to send.")
        return {"survey_id": survey_id, "name": name, "settings": settings, "files": files}
    existing = _read_small(client, bucket, prefix + OUTPUTS_MANIFEST_NAME)
    if existing is not None:
        held = json.loads(existing)
        if held["files"] == files and held["settings"] == settings:
            print(f"[store] outputs '{name}' of '{survey_id}' are already in the bucket. Nothing to send.")
            return held
        raise StoreError(f"store: outputs '{name}' of '{survey_id}' are already in the bucket and differ. "
                         "A name is never overwritten; use a new name.")
    sent = 0
    for f in plan:
        held = _head(client, bucket, f["key"])
        if (held is not None and held.get("ContentLength") == f["bytes"]
                and held.get("Metadata", {}).get("sha256") == f["sha256"]):
            continue
        with open(Path(m.out_dir) / f["path"], "rb") as body:
            _put(client, bucket, Key=f["key"], Body=body, ContentMD5=f["md5"], Metadata={"sha256": f["sha256"]})
        arrived = _head(client, bucket, f["key"])
        if arrived is None or arrived.get("ContentLength") != f["bytes"]:
            raise StoreError(f"store: {f['path']} did not arrive whole. Run the push again.")
        sent += 1
    manifest = {"survey_id": survey_id, "name": name, "created_utc": datetime.now(timezone.utc).isoformat(),
                "code_commit": _code_commit(), "settings": settings, "files": files}
    body = json.dumps(manifest, indent=2).encode()
    _put(client, bucket, Key=prefix + OUTPUTS_MANIFEST_NAME, Body=body,
         ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode(), Metadata={})
    print(f"[store] outputs '{name}' of '{survey_id}': {sent} files sent, {len(plan) - sent} already there, "
          f"{total / 1e9:.2f} GB in all. Manifest written.")
    return manifest


def pull_outputs(client, bucket: str, m, survey_id: str, name: str) -> dict:
    """Download named outputs into the manifest's output folder, every file verified. Returns their manifest."""
    prefix = outputs_prefix(survey_id, name)
    raw = _read_small(client, bucket, prefix + OUTPUTS_MANIFEST_NAME)
    if raw is None:
        raise StoreError(f"store: no outputs named '{name}' for survey '{survey_id}' in bucket '{bucket}'.")
    manifest = json.loads(raw)
    mine = settings_of(m)
    differ = sorted(k for k in set(mine) | set(manifest["settings"]) if mine.get(k) != manifest["settings"].get(k))
    if differ:
        raise StoreError(f"store: outputs '{name}' were made with different survey settings ({', '.join(differ)}). "
                         "They are not pulled; prepare the outputs here, or correct the manifest.")
    out_dir = Path(m.out_dir)
    todo = []
    for entry in manifest["files"]:
        rel = Path(entry["path"])
        if rel.is_absolute() or ".." in rel.parts or entry["key"] != f"{prefix}files/{entry['path']}":
            raise StoreError(f"store: the manifest of '{name}' names {entry['path']!r}, which is refused.")
        dest = out_dir / rel
        if dest.exists():
            if not _local_matches(dest, entry):
                raise StoreError(f"store: {dest} is already here and differs from outputs '{name}'. Nothing was "
                                 "written over it; pull into an empty output folder.")
        else:
            todo.append((entry, dest))
    for entry, dest in todo:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        sha, size = hashlib.sha256(), 0
        stream = client.get_object(Bucket=bucket, Key=entry["key"])["Body"]
        with open(part, "wb") as out:
            while chunk := stream.read(CHUNK):
                out.write(chunk)
                sha.update(chunk)
                size += len(chunk)
        if size != entry["bytes"] or sha.hexdigest() != entry["sha256"]:
            part.unlink()
            raise StoreError(f"store: {entry['path']} in the bucket does not match the manifest of '{name}'. "
                             "No copy was kept.")
        part.replace(dest)
    print(f"[store] outputs '{name}' of '{survey_id}': {len(todo)} files downloaded and verified into {out_dir} "
          f"(made at code commit {manifest.get('code_commit')})")
    return manifest


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m condition store``. Returns 0 on success, 1 on error."""
    ap = argparse.ArgumentParser(prog="python -m condition store", description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("push", help="send a survey to the bucket (a dry run unless --execute)")
    p.add_argument("ingest", help="ingest.json written by `python -m condition ingest`")
    p.add_argument("--clips-dir", required=True, help="folder the clips are in")
    p.add_argument("--survey-id", required=True, help="name of the survey in the bucket; never overwritten")
    p.add_argument("--also", action="append", default=[], metavar="NAME",
                   help="also send this file from the clips folder; it must be listed in ingest.json")
    p.add_argument("--execute", action="store_true", help="really send; without it nothing leaves this machine")
    q = sub.add_parser("pull", help="download a survey and verify every file")
    q.add_argument("survey_id")
    q.add_argument("--to", required=True, help="folder to fill with clips/ and gpx/")
    for cmd, text in (("push-outputs", "send a survey's prepared outputs (a dry run unless --execute)"),
                      ("pull-outputs", "download prepared outputs into the manifest's output folder")):
        r = sub.add_parser(cmd, help=text)
        r.add_argument("manifest", help="survey.yaml")
        r.add_argument("--survey-id", required=True)
        r.add_argument("--name", required=True, help="name of this set of outputs; never overwritten")
        if cmd == "push-outputs":
            r.add_argument("--execute", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.command in ("push-outputs", "pull-outputs"):
            from condition.manifest import load_manifest
            m = load_manifest(a.manifest)
            outputs_prefix(a.survey_id, a.name)
            client, bucket = outputs_client_from_env()
            if a.command == "push-outputs":
                push_outputs(client, bucket, m, a.survey_id, a.name, a.execute)
            else:
                pull_outputs(client, bucket, m, a.survey_id, a.name)
            return 0
        client, bucket = client_from_env()
        if a.command == "push":
            push(client, bucket, Path(a.ingest), Path(a.clips_dir), a.survey_id, tuple(a.also), a.execute)
        else:
            pull(client, bucket, a.survey_id, Path(a.to))
    except (StoreError, OSError, ValueError, BotoCoreError, ClientError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
