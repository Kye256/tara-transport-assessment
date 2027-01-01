"""Tests for the Drive to store copy, against a stand-in Drive and the stand-in bucket."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from acceptance.stage13.helpers import BUCKET, FakeBucket, make_survey, sha256
from condition import drive_copy, store
from condition.store import StoreError

FOLDER = "root-folder"
SURVEY = "test-survey"


class FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code, self.content = status, body

    @property
    def text(self) -> str:
        return self.content.decode()

    def json(self) -> dict:
        return json.loads(self.content)

    def iter_content(self, chunk: int):
        for i in range(0, len(self.content), chunk):
            yield self.content[i:i + chunk]


class FakeDrive:
    """Answers the two Drive calls the copy makes: list a folder's children, and download a file."""

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.downloads: list[str] = []
        self.made = 0

    def add(self, name: str, body: bytes, parent: str = FOLDER, checksum: bool = True) -> None:
        import hashlib
        self.made += 1
        meta = {"id": f"id-{self.made}", "name": name, "mimeType": "application/octet-stream",
                "size": str(len(body)), "parent": parent, "body": body}
        if checksum:
            meta["sha256Checksum"] = hashlib.sha256(body).hexdigest()
        self.files[meta["id"]] = meta

    def add_folder(self, name: str, folder_id: str) -> None:
        self.files[folder_id] = {"id": folder_id, "name": name, "mimeType": drive_copy.FOLDER_MIME, "parent": FOLDER}

    def get(self, url: str, params: dict | None = None, stream: bool = False, timeout: int = 0) -> FakeResponse:
        params = params or {}
        if url == drive_copy.API:
            parent = params["q"].split("'")[1]
            rows = [{k: v for k, v in f.items() if k not in ("parent", "body")}
                    for f in self.files.values() if f["parent"] == parent]
            return FakeResponse(200, json.dumps({"files": rows}).encode())
        file_id = url.rsplit("/", 1)[-1]
        if file_id not in self.files or params.get("alt") != "media":
            return FakeResponse(404, b"not found")
        self.downloads.append(self.files[file_id]["name"])
        return FakeResponse(200, self.files[file_id]["body"])


@pytest.fixture()
def setup(tmp_path: Path) -> dict:
    """A survey as it would sit in Drive: clips in one subfolder, GPX in another, the two text files on top."""
    s = make_survey(tmp_path / "mac")
    drive = FakeDrive()
    drive.add_folder("clips", "f-clips")
    drive.add_folder("gpx", "f-gpx")
    sums = []
    for p in sorted(Path(s["clips_dir"]).iterdir()):
        drive.add(p.name, p.read_bytes(), "f-clips")
        sums.append(f"{sha256(p)}  {p.name}")
    for g in s["gpx"]:
        drive.add(Path(g).name, Path(g).read_bytes(), "f-gpx")
        sums.append(f"{sha256(g)}  {Path(g).name}")
    drive.add("ingest.json", Path(s["ingest"]).read_bytes())
    drive.add("checksums.sha256", ("\n".join(sums) + "\n").encode())
    return {"s": s, "drive": drive, "bucket": FakeBucket(), "cache": tmp_path / "cache", "sums": sums}


def _copy(e: dict, **kw) -> list[dict]:
    return drive_copy.copy(e["drive"], e["bucket"], BUCKET, FOLDER, SURVEY, e["cache"], **kw)


def _replace(drive: FakeDrive, name: str, body: bytes, checksum: bool = True) -> None:
    old = next(k for k, f in drive.files.items() if f["name"] == name)
    parent = drive.files.pop(old)["parent"]
    drive.add(name, body, parent, checksum)


def test_dry_run_downloads_only_the_two_text_files_and_sends_nothing(setup: dict) -> None:
    rows = _copy(setup)
    assert sorted(setup["drive"].downloads) == ["checksums.sha256", "ingest.json"]
    assert setup["bucket"].puts() == [] and not setup["cache"].exists()
    names = [r["name"] for r in rows]
    assert sorted(n for n in names if not n.endswith(".gpx")) == setup["s"]["pass_clips"]
    assert setup["s"]["clutter"] not in names and setup["s"]["truncated"] not in names


def test_execute_copies_listed_files_and_the_store_can_pull_them_back(setup: dict, tmp_path: Path) -> None:
    _copy(setup, execute=True, also=(setup["s"]["truncated"],))
    assert setup["s"]["clutter"] not in setup["drive"].downloads
    manifest = store.pull(setup["bucket"], BUCKET, SURVEY, tmp_path / "back")
    assert sorted(f["name"] for f in manifest["files"] if f["kind"] == "clip") == setup["s"]["pass_clips"]
    assert [f["name"] for f in manifest["files"] if f["kind"] == "extra"] == [setup["s"]["truncated"]]
    for g in setup["s"]["gpx"]:
        assert sha256(tmp_path / "back" / "gpx" / Path(g).name) == sha256(g)
    for name in setup["s"]["pass_clips"]:
        assert sha256(tmp_path / "back" / "clips" / name) == sha256(Path(setup["s"]["clips_dir"]) / name)


def test_a_file_that_changed_in_drive_is_refused_before_anything_is_sent(setup: dict) -> None:
    _replace(setup["drive"], setup["s"]["pass_clips"][0], b"changed")
    with pytest.raises(StoreError, match="checksum differs"):
        _copy(setup, execute=True)
    assert setup["bucket"].puts() == []


def test_a_changed_file_without_a_drive_checksum_is_caught_on_download(setup: dict) -> None:
    name = setup["s"]["pass_clips"][0]
    _replace(setup["drive"], name, b"changed", checksum=False)
    with pytest.raises(StoreError, match="does not match"):
        _copy(setup, execute=True)
    assert setup["bucket"].puts() == []
    assert not list(setup["cache"].rglob(name + "*"))


def test_missing_file_and_missing_checksum_are_named(setup: dict) -> None:
    gone = setup["s"]["pass_clips"][1]
    key = next(k for k, f in setup["drive"].files.items() if f["name"] == gone)
    del setup["drive"].files[key]
    with pytest.raises(StoreError, match=f"{gone}: not in the Drive folder"):
        _copy(setup)
    unlisted = setup["s"]["pass_clips"][0]
    kept = "\n".join(line for line in setup["sums"] if not line.endswith(unlisted))
    _replace(setup["drive"], "checksums.sha256", kept.encode())
    with pytest.raises(StoreError, match=f"{unlisted}: not in checksums.sha256"):
        _copy(setup)


def test_without_the_checksum_list_nothing_happens(setup: dict) -> None:
    key = next(k for k, f in setup["drive"].files.items() if f["name"] == "checksums.sha256")
    del setup["drive"].files[key]
    with pytest.raises(StoreError, match="expected one checksums.sha256 in the Drive folder, found 0"):
        _copy(setup, execute=True)
    assert setup["bucket"].puts() == []


def test_also_must_be_listed_in_ingest(setup: dict) -> None:
    with pytest.raises(StoreError, match="not a file that ingest.json lists"):
        _copy(setup, also=("passwords.txt",))


def test_rerun_downloads_nothing_again(setup: dict) -> None:
    _copy(setup, execute=True)
    first = len(setup["drive"].downloads)
    puts = len(setup["bucket"].puts())
    _copy(setup, execute=True)
    assert len(setup["drive"].downloads) == first + 2
    assert len(setup["bucket"].puts()) == puts


def test_no_drive_setting_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TARA_DRIVE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("TARA_DRIVE_ACCESS_TOKEN", raising=False)
    with pytest.raises(StoreError, match="TARA_DRIVE"):
        drive_copy.session_from_env()
    assert drive_copy.main(["folder", "--survey-id", "x"]) == 1


def test_access_token_is_sent_as_a_bearer_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TARA_DRIVE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.setenv("TARA_DRIVE_ACCESS_TOKEN", "abc")
    assert drive_copy.session_from_env().headers["Authorization"] == "Bearer abc"


def test_a_second_copy_under_the_same_name_is_resolved_by_checksum(setup: dict, tmp_path: Path) -> None:
    name = setup["s"]["pass_clips"][0]
    setup["drive"].add_folder("raw", "f-raw")
    setup["drive"].files["f-raw"]["parent"] = FOLDER
    setup["drive"].add(name, b"the unconverted original", "f-raw")
    setup["drive"].add("notes.txt", b"a", "f-raw")
    setup["drive"].add("notes.txt", b"b", "f-clips")
    _copy(setup, execute=True)
    store.pull(setup["bucket"], BUCKET, SURVEY, tmp_path / "back")
    assert sha256(tmp_path / "back" / "clips" / name) == sha256(Path(setup["s"]["clips_dir"]) / name)


def test_copies_under_one_name_with_no_matching_checksum_are_refused(setup: dict) -> None:
    name = setup["s"]["pass_clips"][0]
    _replace(setup["drive"], name, b"one")
    setup["drive"].add(name, b"two", "f-gpx")
    with pytest.raises(StoreError, match="2 copies in the Drive folder and none has the checksum"):
        _copy(setup, execute=True)
    assert setup["bucket"].puts() == []


def test_service_account_key_is_read_as_json_or_base64() -> None:
    import base64
    key = {"client_email": "a@b.iam.gserviceaccount.com", "private_key": "-----BEGIN " "PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n"}
    text = json.dumps(key, indent=2)
    assert drive_copy._key_info(text) == key
    assert drive_copy._key_info(base64.b64encode(text.encode()).decode() + "\n") == key
    for bad in ("not a key", base64.b64encode(b"[1, 2]").decode(), '{"type": "service_account"}'):
        with pytest.raises(StoreError, match="TARA_DRIVE_SERVICE_ACCOUNT_JSON"):
            drive_copy._key_info(bad)
