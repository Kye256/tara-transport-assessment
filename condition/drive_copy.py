"""Copy a survey from a Google Drive folder into the survey store.

``python -m condition.drive_copy <drive folder id> --survey-id ID [--also NAME] [--cache DIR] [--execute]``

The Drive folder must hold, anywhere inside it:

* the clips and GPX files of the survey (other files, and other copies of a clip under the same
  name, may be there too: the copy whose checksum matches the list is the one read),
* ``ingest.json`` written by ``python -m condition ingest`` on the machine the clips came from,
* ``checksums.sha256``: one ``<sha256>  <file name>`` line per file, made on that same machine
  (``shasum -a 256 *.MP4 *.gpx > checksums.sha256``).

Only the files ``ingest.json`` lists are read from Drive (pass clips, GPX files and any
``--also`` name). Each is checked against ``checksums.sha256`` before it is accepted, so a file
that changed on the way to Drive is refused. The verified copies are then sent with the same
``store.push`` used everywhere else. Without ``--execute`` nothing is downloaded but the two
small text files, and nothing is sent.

Drive access comes from the environment and nowhere else. Set one of:

* ``TARA_DRIVE_SERVICE_ACCOUNT_JSON``: the JSON key of a service account the folder is shared
  with as Viewer, as the JSON itself or as base64 of it. It can read that folder only.
* ``TARA_DRIVE_ACCESS_TOKEN``: a short-lived OAuth access token with the ``drive.readonly`` scope.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import requests
from botocore.exceptions import BotoCoreError, ClientError

from condition import store
from condition.store import StoreError

API = "https://www.googleapis.com/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FOLDER_MIME = "application/vnd.google-apps.folder"
INGEST_NAME = "ingest.json"
CHECKSUMS_NAME = "checksums.sha256"
CHUNK = 4 * 1024 * 1024
TIMEOUT_S = 120


def session_from_env() -> requests.Session:
    """A session that can read Drive, from the environment. Raises StoreError if neither setting is there."""
    key = os.environ.get("TARA_DRIVE_SERVICE_ACCOUNT_JSON")
    token = os.environ.get("TARA_DRIVE_ACCESS_TOKEN")
    if key:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account
        info = _key_info(key)
        return AuthorizedSession(service_account.Credentials.from_service_account_info(info, scopes=[SCOPE]))
    if token:
        s = requests.Session()
        s.headers["Authorization"] = f"Bearer {token}"
        return s
    raise StoreError("drive: set TARA_DRIVE_SERVICE_ACCOUNT_JSON or TARA_DRIVE_ACCESS_TOKEN.")


def _key_info(value: str) -> dict:
    """The service account key from its setting: the JSON itself, or that JSON encoded as base64.

    Base64 is accepted because a settings field may not keep a value that spans several lines.
    """
    text = value.strip()
    if not text.startswith("{"):
        try:
            text = base64.b64decode(text, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError) as e:
            raise StoreError("drive: TARA_DRIVE_SERVICE_ACCOUNT_JSON is neither JSON nor base64 of JSON.") from e
    try:
        info = json.loads(text)
    except json.JSONDecodeError as e:
        raise StoreError("drive: TARA_DRIVE_SERVICE_ACCOUNT_JSON is not valid JSON.") from e
    if not isinstance(info, dict) or "client_email" not in info or "private_key" not in info:
        raise StoreError("drive: TARA_DRIVE_SERVICE_ACCOUNT_JSON is not a service account key "
                         "(no client_email or private_key).")
    return info


def _get(session, url: str, **kwargs):
    r = session.get(url, timeout=TIMEOUT_S, **kwargs)
    if r.status_code != 200:
        raise StoreError(f"drive: HTTP {r.status_code} from {url.split('?')[0]}: {r.text[:300]}")
    return r


def list_folder(session, folder_id: str) -> dict[str, list[dict]]:
    """Every file under the folder, as ``{name: [file, ...]}``. A name can occur in several subfolders."""
    found: dict[str, list[dict]] = {}
    todo = [folder_id]
    while todo:
        parent, page = todo.pop(), None
        while True:
            params = {"q": f"'{parent}' in parents and trashed = false", "pageSize": 1000,
                      "fields": "nextPageToken, files(id, name, mimeType, size, sha256Checksum)",
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if page:
                params["pageToken"] = page
            body = _get(session, API, params=params).json()
            for f in body.get("files", []):
                if f["mimeType"] == FOLDER_MIME:
                    todo.append(f["id"])
                else:
                    found.setdefault(f["name"], []).append(f)
            page = body.get("nextPageToken")
            if not page:
                break
    return found


def _only(files: dict[str, list[dict]], name: str) -> dict:
    """The one file with this name. Raises StoreError if there is none or more than one."""
    held = files.get(name, [])
    if len(held) != 1:
        raise StoreError(f"drive: expected one {name} in the Drive folder, found {len(held)}.")
    return held[0]


def _pick(candidates: list[dict], sha256: str) -> dict | None:
    """The copy to read when a name occurs more than once: one whose Drive checksum is the expected one."""
    if len(candidates) == 1:
        return candidates[0]
    for f in candidates:
        if f.get("sha256Checksum", "").lower() == sha256:
            return f
    return None


def download(session, file_id: str, dest: Path, sha256: str) -> int:
    """Stream a Drive file to ``dest`` and accept it only if its SHA-256 is ``sha256``. Returns bytes."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest, size = hashlib.sha256(), 0
    r = _get(session, f"{API}/{file_id}", params={"alt": "media", "supportsAllDrives": "true"}, stream=True)
    with open(part, "wb") as out:
        for chunk in r.iter_content(CHUNK):
            out.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    if digest.hexdigest() != sha256:
        part.unlink()
        raise StoreError(f"drive: {dest.name} does not match {CHECKSUMS_NAME} "
                         f"(got {digest.hexdigest()[:12]}..., expected {sha256[:12]}...). No copy was kept.")
    part.replace(dest)
    return size


def parse_checksums(text: str) -> dict[str, str]:
    """``{file name: sha256}`` from ``shasum -a 256`` output. Raises StoreError on a line it cannot read."""
    sums: dict[str, str] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            raise StoreError(f"drive: {CHECKSUMS_NAME} line {n} is not '<sha256>  <file name>'.")
        sums[Path(parts[1].strip().lstrip("*")).name] = parts[0].lower()
    return sums


def wanted_files(ingest: dict, also: tuple[str, ...]) -> list[tuple[str, str]]:
    """``(kind, name)`` for every file the copy may read: pass clips, GPX files and listed extras."""
    listed = {f["name"] for f in ingest["files"]}
    for name in also:
        if name not in listed:
            raise StoreError(f"drive: --also {name} is not a file that {INGEST_NAME} lists.")
    clips = sorted({name for p in ingest["passes"] for name in p["clips"]} | set(also))
    gpx = [_base(p["gpx"]) for p in ingest["passes"]]
    return [("clip", n) for n in clips] + [("gpx", n) for n in gpx]


def _base(path: str) -> str:
    """File name of a path written on any system."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def copy(session, client, bucket: str, folder_id: str, survey_id: str, cache: Path,
         also: tuple[str, ...] = (), execute: bool = False) -> list[dict]:
    """Check, and with ``execute`` copy, the survey from Drive to the store. Returns one row per file.

    Raises StoreError, before anything is downloaded or sent, if a listed file is missing from
    Drive or from the checksum list, or if Drive's own checksum already differs from the list.
    """
    files = list_folder(session, folder_id)
    ingest = json.loads(_get(session, f"{API}/{_only(files, INGEST_NAME)['id']}", params={"alt": "media"}).content)
    sums = parse_checksums(_get(session, f"{API}/{_only(files, CHECKSUMS_NAME)['id']}", params={"alt": "media"}).text)

    rows, problems = [], []
    for kind, name in wanted_files(ingest, tuple(also)):
        if name not in files:
            problems.append(f"{name}: not in the Drive folder")
            continue
        if name not in sums:
            problems.append(f"{name}: not in {CHECKSUMS_NAME}")
            continue
        f = _pick(files[name], sums[name])
        if f is None:
            problems.append(f"{name}: {len(files[name])} copies in the Drive folder and none has the checksum in {CHECKSUMS_NAME}")
        elif f.get("sha256Checksum") and f["sha256Checksum"].lower() != sums[name]:
            problems.append(f"{name}: Drive's checksum differs from {CHECKSUMS_NAME}; upload it to Drive again")
        else:
            rows.append({"kind": kind, "name": name, "id": f["id"],
                         "bytes": int(f.get("size", 0)), "sha256": sums[name]})
    if problems:
        raise StoreError("drive: the copy cannot start:\n  " + "\n  ".join(problems))

    total = sum(r["bytes"] for r in rows)
    print(f"[drive] {len(rows)} files, {total / 1e9:.2f} GB, all present in Drive with matching checksums:")
    for r in rows:
        print(f"[drive]   {r['kind']:<5} {r['name']}  {r['bytes']:,} bytes")
    if not execute:
        print("[drive] dry run: nothing was downloaded or sent. Add --execute to copy.")
        return rows

    cache = Path(cache)
    for r in rows:
        dest = cache / ("gpx" if r["kind"] == "gpx" else "clips") / r["name"]
        if dest.is_file() and store.file_digests(dest)[0] == r["sha256"]:
            continue
        download(session, r["id"], dest, r["sha256"])
        print(f"[drive] verified {r['name']}")
    local = dict(ingest)
    local["passes"] = [dict(p, gpx=str(cache / "gpx" / _base(p["gpx"]))) for p in ingest["passes"]]
    with tempfile.TemporaryDirectory() as tmp:
        ingest_path = Path(tmp) / INGEST_NAME
        ingest_path.write_text(json.dumps(local))
        store.push(client, bucket, ingest_path, cache / "clips", survey_id, tuple(also), execute=True)
    return rows


def main(argv: list[str] | None = None) -> int:
    """Entry point for ``python -m condition.drive_copy``. Returns 0 on success, 1 on error."""
    ap = argparse.ArgumentParser(prog="python -m condition.drive_copy", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder_id", help="id of the Drive folder (the last part of its link)")
    ap.add_argument("--survey-id", required=True, help="name of the survey in the bucket; never overwritten")
    ap.add_argument("--also", action="append", default=[], metavar="NAME",
                    help="also copy this file; it must be listed in ingest.json")
    ap.add_argument("--cache", default=str(Path.home() / ".cache" / "tara-drive-copy"),
                    help="folder outside the repository for the verified downloads")
    ap.add_argument("--execute", action="store_true", help="really copy; without it nothing is downloaded or sent")
    a = ap.parse_args(argv)
    try:
        session = session_from_env()
        client, bucket = store.client_from_env()
        copy(session, client, bucket, a.folder_id, a.survey_id, Path(a.cache) / a.survey_id, tuple(a.also), a.execute)
    except (StoreError, OSError, ValueError, BotoCoreError, ClientError, requests.RequestException) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
