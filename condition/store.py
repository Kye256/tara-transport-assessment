"""Survey store: one verified copy of a survey's clips and GPX files in a private bucket.

``python -m condition store push <ingest.json> --clips-dir DIR --survey-id ID [--also NAME] [--execute]``
``python -m condition store pull <survey_id> --to DIR``
``python -m condition store push-outputs <survey.yaml> --survey-id ID --name NAME [--execute]``
``python -m condition store pull-outputs <survey.yaml> --survey-id ID --name NAME``

The bucket speaks the S3 interface (Cloudflare R2). Settings come from the
environment only. Every pulled file is checked against the manifest's size and
SHA-256 before it is put in place; there is no unverified copy.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
import re
import subprocess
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
DENIED_CODES = ("AccessDenied", "403", "Forbidden")

ENV_OUTPUTS_BUCKET = "TARA_OUTPUTS_BUCKET"
ENV_OUTPUTS_KEY_ID = "TARA_OUTPUTS_ACCESS_KEY_ID"
ENV_OUTPUTS_SECRET = "TARA_OUTPUTS_SECRET_ACCESS_KEY"
OUTPUTS_ENV_NAMES = (ENV_ENDPOINT, ENV_OUTPUTS_BUCKET, ENV_OUTPUTS_KEY_ID, ENV_OUTPUTS_SECRET)
OUTPUTS_MANIFEST_NAME = "outputs-manifest.json"
# The engine's own named outputs; with the frames frames.csv lists, nothing else is ever sent (rule 10).
OUTPUT_FILES = ("sync.json", "centreline.json", "sections.geojson", "reference.json", "pass_agreement.csv",
                "frames.csv", "section_frames.csv", "coverage.json")
FRAME_FOLDERS = ("frames", "views")
OUTPUT_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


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


SURVEY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _inside(folder: Path, name: str) -> Path:
    """``folder/name``, refused when the name from the bucket would land outside the folder."""
    if "\\" in name or Path(name).is_absolute() or ".." in Path(name).parts or not Path(name).parts:
        raise StoreError(f"store: the stored manifest lists {name!r}, which is not a file inside {folder}. "
                         "Nothing was downloaded.")
    return folder / name


def survey_prefix(survey_id: str) -> str:
    """Where a survey lives in the bucket. The id must be one plain name, so it cannot point anywhere else."""
    if not SURVEY_ID.fullmatch(survey_id):
        raise StoreError(f"store: {survey_id!r} is not a survey id. Use letters, digits, '.', '_' and '-' only.")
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
    wanted = [(entry, _inside(Path(to) / ("gpx" if entry["kind"] == "gpx" else "clips"), entry["name"]))
              for entry in manifest["files"] if entry["kind"] in kinds]  # every name is checked before any download
    for entry, dest in wanted:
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


# --- prepared outputs (stage 15) ---------------------------------------------------------------

def outputs_client_from_env() -> tuple[object, str]:
    """An S3 client for the outputs bucket and its name, from TARA_STORE_ENDPOINT and TARA_OUTPUTS_*.

    Never uses the footage bucket's key. Raises StoreError naming the first variable that is unset.
    """
    for name in OUTPUTS_ENV_NAMES:
        if not os.environ.get(name):
            raise StoreError(f"store: environment variable {name} is not set. The outputs store needs "
                             f"{', '.join(OUTPUTS_ENV_NAMES)}.")
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=os.environ[ENV_ENDPOINT],
        aws_access_key_id=os.environ[ENV_OUTPUTS_KEY_ID],
        aws_secret_access_key=os.environ[ENV_OUTPUTS_SECRET],
        region_name="auto",
    )
    return client, os.environ[ENV_OUTPUTS_BUCKET]


def settings_of(manifest) -> dict:
    """The survey settings the outputs depend on, as plain JSON values. No path on this machine is in it."""
    cam = manifest.camera
    crop = cam.crop
    return {
        "survey_id": manifest.survey_id,
        "chainage_origin": {"lat": float(manifest.origin_lat), "lon": float(manifest.origin_lon)},
        "road_end": ({"lat": float(manifest.end_lat), "lon": float(manifest.end_lon)}
                     if manifest.end_lat is not None else None),
        "camera": {
            "utc_offset_hours": float(cam.utc_offset_hours),
            "clock_correction_s": float(cam.clock_correction_s),
            "view_ahead_m": float(cam.view_ahead_m) if cam.view_ahead_m is not None else None,
            "crop": ({"x": crop.x, "y": crop.y, "width": crop.width, "height": crop.height}
                     if crop is not None else None),
        },
        "passes": [{"id": p.id, "primary": bool(p.primary), "gpx": Path(p.gpx).name} for p in manifest.passes],
        "section_length_m": float(manifest.section_length_m),
        "frame_spacing_m": float(manifest.frame_spacing_m),
        "image_format": manifest.image_format,
    }


def outputs_prefix(survey_id: str, name: str) -> str:
    """Where a named set of outputs lives in the outputs bucket."""
    return f"{survey_prefix(survey_id)}outputs/{name}/"


def _check_name(name: str) -> None:
    """Refuse an outputs name that could leave its folder in the bucket."""
    if not OUTPUT_NAME_RE.fullmatch(name or ""):
        raise StoreError(f"store: outputs name {name!r} is refused: a name is 1 to 64 letters, digits, - and _.")


def _code_commit() -> str | None:
    """The repository's commit, or None when it cannot be read."""
    try:
        done = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[1]), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    commit = done.stdout.strip()
    return commit if done.returncode == 0 and commit else None


def _frame_rel(value: str, out_dir: Path) -> str:
    """A frame path from frames.csv, checked to sit under frames/ or views/ of the output folder."""
    p = Path(value)
    parts = p.parts
    if p.is_absolute() or ".." in parts or not parts or parts[0] not in FRAME_FOLDERS or len(parts) < 2:
        raise StoreError(f"store: frames.csv lists {value!r}, which is not a path under frames/ or views/ "
                         f"of {out_dir}. Nothing was sent.")
    return p.as_posix()


def plan_outputs(out_dir: Path, survey_id: str, name: str) -> list[dict]:
    """The files an outputs push would send, each with key, path (relative), bytes, sha256, plus local and md5.

    Only the eight named outputs and the frame files that frames.csv lists for rows with status ``ok``.
    Raises StoreError for a missing output or frame, a view whose SHA-256 differs from frames.csv, a file under
    frames/ or views/ that frames.csv does not list, or a frame path outside those folders.
    """
    out_dir = Path(out_dir)
    for f in OUTPUT_FILES:
        if not (out_dir / f).is_file():
            raise StoreError(f"store: {f} is missing from {out_dir}: the outputs are not finished. Nothing was sent.")
    with open(out_dir / "frames.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    listed: dict[str, str | None] = {}            # relative path -> expected SHA-256 (views only)
    for r in rows:
        if r.get("status") != "ok":
            continue
        frame, view = _frame_rel(r["frame_path"], out_dir), _frame_rel(r["view_path"], out_dir)
        listed.setdefault(frame, None)
        listed[view] = r["view_sha256"]
    for folder in FRAME_FOLDERS:
        base = out_dir / folder
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                rel = p.relative_to(out_dir).as_posix()
                if (p.is_file() or p.is_symlink()) and rel not in listed:
                    raise StoreError(f"store: {rel} is in {out_dir} but frames.csv does not list it (left over from "
                                     "an earlier run?): the folder is not one set of outputs. Nothing was sent.")
    prefix = outputs_prefix(survey_id, name) + "files/"
    plan = []
    for rel in list(OUTPUT_FILES) + sorted(listed):
        path = out_dir / rel
        if not path.is_file():
            raise StoreError(f"store: {rel} is listed in frames.csv but is not in {out_dir}. Nothing was sent.")
        sha, md5, size = file_digests(path)
        if listed.get(rel) and sha != listed[rel]:
            raise StoreError(f"store: {rel} does not match the SHA-256 that frames.csv records for it: "
                             "it changed after the frames were made. Nothing was sent.")
        plan.append({"key": prefix + rel, "path": rel, "bytes": size, "sha256": sha, "local": path, "md5": md5})
    return plan


def _is_denied(error: ClientError) -> bool:
    """True when the bucket refused the request as not allowed."""
    code = str(error.response.get("Error", {}).get("Code", ""))
    status = str(error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
    return code in DENIED_CODES or status == "403"


def _put(client, bucket: str, **kw) -> None:
    """put_object, with an access-denied refusal said plainly."""
    try:
        client.put_object(Bucket=bucket, **kw)
    except ClientError as e:
        if _is_denied(e):
            raise StoreError(f"store: the outputs bucket '{bucket}' refused a write (access denied): the key in "
                             f"{ENV_OUTPUTS_KEY_ID} cannot write to it. It needs Object Read and Write on that "
                             "bucket.") from e
        raise


def push_outputs(client, bucket: str, manifest, survey_id: str, name: str, execute: bool = False) -> dict:
    """Send a survey's prepared outputs to the outputs bucket and return the outputs manifest.

    A dry run unless ``execute``. Everything is checked before anything is sent. One request per file with
    Content-MD5 and the SHA-256 as metadata, size read back, manifest written last; a rerun skips objects
    already there. A name that already holds the same files and settings is left alone; different ones are
    refused, because a name is never overwritten.
    """
    _check_name(name)
    plan = plan_outputs(manifest.out_dir, survey_id, name)
    files = [{k: f[k] for k in ("key", "path", "bytes", "sha256")} for f in plan]
    settings = settings_of(manifest)
    prefix = outputs_prefix(survey_id, name)
    total = sum(f["bytes"] for f in files)
    if not execute:
        for f in plan[:len(OUTPUT_FILES)]:
            print(f"  {f['path']}  {f['bytes']:,} bytes")
        print(f"  + {len(plan) - len(OUTPUT_FILES)} frame files")
        print(f"Dry run: {len(files)} files, {total / 1e9:.3f} GB would be sent to {prefix} in the outputs bucket. "
              "Nothing was sent. Add --execute to send.")
        return {"survey_id": survey_id, "name": name, "settings": settings, "files": files}

    existing = _read_small(client, bucket, prefix + OUTPUTS_MANIFEST_NAME)
    if existing is not None:
        held = json.loads(existing)
        if held.get("files") == files and held.get("settings") == settings:
            print(f"[store] outputs '{name}' of survey '{survey_id}' are already in the bucket. Nothing to send.")
            return held
        raise StoreError(f"store: outputs '{name}' of survey '{survey_id}' are already in the bucket with different "
                         "files or settings. A name is never overwritten; push these under a new --name.")

    sent = 0
    for n, f in enumerate(plan, 1):
        held = _head(client, bucket, f["key"])
        if (held is not None and held.get("ContentLength") == f["bytes"]
                and held.get("Metadata", {}).get("sha256") == f["sha256"]):
            continue
        with open(f["local"], "rb") as body:
            _put(client, bucket, Key=f["key"], Body=body, ContentMD5=f["md5"], Metadata={"sha256": f["sha256"]})
        arrived = _head(client, bucket, f["key"])
        if arrived is None or arrived.get("ContentLength") != f["bytes"]:
            raise StoreError(f"store: {f['path']} did not arrive whole (sent {f['bytes']} bytes, bucket reports "
                             f"{None if arrived is None else arrived.get('ContentLength')}). Run the push again.")
        sent += 1
        if n <= len(OUTPUT_FILES) or n % 250 == 0 or n == len(plan):
            print(f"[store] {n}/{len(plan)} sent {f['path']}")
    held = {"survey_id": survey_id, "name": name, "created_utc": datetime.now(timezone.utc).isoformat(),
            "code_commit": _code_commit(), "settings": settings, "files": files}
    body = json.dumps(held, indent=2).encode()
    _put(client, bucket, Key=prefix + OUTPUTS_MANIFEST_NAME, Body=body,
         ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode(), Metadata={})
    print(f"[store] outputs '{name}' of survey '{survey_id}': {sent} files sent, {len(plan) - sent} already there, "
          f"{total / 1e9:.3f} GB in all. Manifest written.")
    return held


def _differing_settings(held: dict, mine: dict) -> list[str]:
    """Names of the settings that differ, top level first, then one level down where both are dicts."""
    names = []
    for key in sorted(set(held) | set(mine)):
        a, b = held.get(key), mine.get(key)
        if a == b:
            continue
        if isinstance(a, dict) and isinstance(b, dict):
            names.extend(f"{key}.{k}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k))
        else:
            names.append(key)
    return names


def pull_outputs(client, bucket: str, manifest, survey_id: str, name: str) -> dict:
    """Download a named set of outputs into the manifest's output folder and return the outputs manifest.

    Refused, with nothing written, when the stored settings differ from this survey's, or when a file already in
    the output folder differs from the stored copy. Missing files are written under a temporary name and moved
    into place only when size and SHA-256 match; files already present and correct are skipped.
    """
    _check_name(name)
    raw = _read_small(client, bucket, outputs_prefix(survey_id, name) + OUTPUTS_MANIFEST_NAME)
    if raw is None:
        raise StoreError(f"store: no outputs named '{name}' for survey '{survey_id}' in the outputs bucket "
                         "(no manifest found).")
    held = json.loads(raw)
    differ = _differing_settings(held.get("settings", {}), settings_of(manifest))
    if differ:
        raise StoreError(f"store: outputs '{name}' were made with other survey settings ({', '.join(differ)} "
                         "differ from this survey.yaml). Nothing was written.")
    out_dir = Path(manifest.out_dir)
    missing = []
    for entry in held["files"]:
        rel = entry["path"]
        if rel not in OUTPUT_FILES:
            _frame_rel(rel, out_dir)
        dest = out_dir / rel
        if dest.exists() or dest.is_symlink():
            if not _local_matches(dest, entry):
                raise StoreError(f"store: {rel} in {out_dir} differs from the stored copy of outputs '{name}'. "
                                 "It was not written over and nothing was downloaded.")
            continue
        missing.append(entry)
    fetched = 0
    for entry in missing:
        dest = out_dir / entry["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        sha, size = hashlib.sha256(), 0
        try:
            stream = client.get_object(Bucket=bucket, Key=entry["key"])["Body"]
        except ClientError as e:
            if _is_missing(e):
                raise StoreError(f"store: {entry['path']} is in the manifest of outputs '{name}' but not in the "
                                 "bucket.") from e
            raise
        try:
            with open(part, "wb") as out:
                while chunk := stream.read(CHUNK):
                    out.write(chunk)
                    sha.update(chunk)
                    size += len(chunk)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        if size != entry["bytes"] or sha.hexdigest() != entry["sha256"]:
            part.unlink()
            raise StoreError(f"store: {entry['path']} in the bucket does not match the manifest of outputs '{name}' "
                             f"(expected {entry['bytes']} bytes, got {size}; checksum "
                             f"{'matches' if sha.hexdigest() == entry['sha256'] else 'differs'}). No copy was kept.")
        part.replace(dest)
        fetched += 1
    print(f"[store] outputs '{name}' of survey '{survey_id}': {fetched} files downloaded and verified into "
          f"{out_dir}, {len(held['files']) - fetched} already there. Made at commit "
          f"{held.get('code_commit') or 'unknown'} on {held.get('created_utc', 'unknown date')}.")
    return held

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
    for cmd, text in (("push-outputs", "send a survey's prepared outputs to the outputs bucket (a dry run unless "
                                       "--execute)"),
                      ("pull-outputs", "download prepared outputs into the survey's output folder, verified")):
        o = sub.add_parser(cmd, help=text)
        o.add_argument("manifest", help="path to survey.yaml; its output folder is what is sent or filled")
        o.add_argument("--survey-id", required=True, help="the survey's id in the store")
        o.add_argument("--name", required=True, help="name of this set of outputs; 1 to 64 letters, digits, - and _; "
                                                     "never overwritten")
        if cmd == "push-outputs":
            o.add_argument("--execute", action="store_true", help="really send; without it nothing leaves this machine")
    a = ap.parse_args(argv)
    try:
        if a.command in ("push-outputs", "pull-outputs"):
            from condition.manifest import load_manifest
            _check_name(a.name)
            m = load_manifest(a.manifest)
            if a.command == "push-outputs":
                if a.execute:
                    client, bucket = outputs_client_from_env()
                else:
                    client, bucket = None, ""
                push_outputs(client, bucket, m, a.survey_id, a.name, a.execute)
            else:
                client, bucket = outputs_client_from_env()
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
