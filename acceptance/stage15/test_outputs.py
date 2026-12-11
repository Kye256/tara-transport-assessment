"""Stage 15: prepared outputs kept in a bucket, so a fresh machine pulls them instead of redoing the work.

Only the engine's own listed outputs are sent. Every pulled file is checked. A pull is refused when
the survey settings differ from the ones the outputs were made with.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml
from botocore.exceptions import ClientError

from condition import cli, frames, store
from condition.manifest import load_manifest
from tools import tracked_files

from acceptance.stage03 import helpers as h
from acceptance.stage13.helpers import BUCKET, FakeBucket, sha256

SID = "test-survey"
NAME = "prep-1"
PREFIX = f"surveys/{SID}/outputs/{NAME}/"
MANIFEST_KEY = PREFIX + "outputs-manifest.json"
ENV = ("TARA_STORE_ENDPOINT", "TARA_OUTPUTS_BUCKET", "TARA_OUTPUTS_ACCESS_KEY_ID", "TARA_OUTPUTS_SECRET_ACCESS_KEY")
ALWAYS = ("sync.json", "centreline.json", "sections.geojson", "reference.json", "pass_agreement.csv",
          "frames.csv", "section_frames.csv", "coverage.json")


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Path:
    """A small survey taken through sync, reference and frames once; each test works on a copy."""
    root = tmp_path_factory.mktemp("prepared")
    v, psi = h.road(100)
    manifest = h.write_survey(root, v, psi, 50, 600)
    assert cli.main(["all", str(manifest)]) == 0
    return root


@pytest.fixture
def prepared(template, tmp_path) -> Path:
    """The manifest of a prepared survey: its ``out`` folder holds the outputs."""
    shutil.copytree(template, tmp_path / "made")
    return tmp_path / "made" / "survey.yaml"


@pytest.fixture
def fresh(template, tmp_path) -> Path:
    """The same survey on another machine, in another folder, with nothing prepared."""
    shutil.copytree(template, tmp_path / "elsewhere" / "deeper", ignore=shutil.ignore_patterns("out"))
    return tmp_path / "elsewhere" / "deeper" / "survey.yaml"


@pytest.fixture
def bucket(monkeypatch) -> FakeBucket:
    fake = FakeBucket()
    monkeypatch.setattr(store, "outputs_client_from_env", lambda: (fake, BUCKET))
    monkeypatch.setattr(store, "client_from_env", lambda: pytest.fail("outputs must not use the footage bucket"))
    return fake


def push(manifest: Path, *extra: str, name: str = NAME) -> int:
    return cli.main(["store", "push-outputs", str(manifest), "--survey-id", SID, "--name", name, *extra])


def pull(manifest: Path, name: str = NAME) -> int:
    return cli.main(["store", "pull-outputs", str(manifest), "--survey-id", SID, "--name", name])


def out_files(manifest: Path) -> dict[str, str]:
    """Every file the outputs consist of, by path relative to the output folder, with its SHA-256."""
    out = manifest.parent / "out"
    rows = frames.read_frames_csv(out / "frames.csv")
    rel = {r[k] for r in rows if r["status"] == "ok" for k in ("frame_path", "view_path")} | set(ALWAYS)
    return {p: sha256(out / p) for p in sorted(rel)}


def edit_yaml(manifest: Path, **changes) -> None:
    raw = yaml.safe_load(manifest.read_text())
    raw.update(changes)
    manifest.write_text(yaml.safe_dump(raw))


# --- push -------------------------------------------------------------------------------------

def test_push_is_a_dry_run_unless_told_to_execute(bucket, prepared, capsys):
    assert push(prepared) == 0
    out = capsys.readouterr().out
    assert "dry run" in out.lower() and "--execute" in out and "frames.csv" in out
    assert bucket.puts() == [] and bucket.objects == {}


def test_push_then_pull_on_another_machine_gives_identical_outputs(bucket, prepared, fresh, capsys):
    assert push(prepared, "--execute") == 0
    made = out_files(prepared)
    assert len(made) > len(ALWAYS) + 10                                  # the frames went too
    assert bucket.puts()[-1] == MANIFEST_KEY                             # written last
    assert set(bucket.puts()[:-1]) == {PREFIX + "files/" + p for p in made}
    assert all(key.startswith(PREFIX) for key in bucket.objects)
    assert not (fresh.parent / "out").exists()
    assert pull(fresh) == 0
    assert out_files(fresh) == made
    capsys.readouterr()
    assert cli.main(["rate", str(fresh), "--model", "claude-opus-5-5", "--run-id", "p1", "--pilot", "2"]) == 0
    assert "DRY RUN" in capsys.readouterr().out                          # the pulled outputs are ready to rate


def test_the_manifest_in_the_bucket_says_what_the_outputs_were_made_with(bucket, prepared):
    assert push(prepared, "--execute") == 0
    held = json.loads(bucket.objects[MANIFEST_KEY])
    assert held["survey_id"] == SID and held["name"] == NAME and held["created_utc"] and "code_commit" in held
    assert held["settings"] == store.settings_of(load_manifest(prepared))
    made = out_files(prepared)
    assert {f["path"]: f["sha256"] for f in held["files"]} == made
    for f in held["files"]:
        assert f["key"] == PREFIX + "files/" + f["path"] and f["bytes"] == len(bucket.objects[f["key"]])
        assert bucket.metadata[f["key"]]["sha256"] == f["sha256"]


def test_only_the_listed_outputs_are_sent(bucket, prepared):
    out = prepared.parent / "out"
    (out / "ratings" / "r1").mkdir(parents=True)
    (out / "ratings" / "r1" / "run.json").write_text("{}")
    (out / "ratings" / "ledger.jsonl").write_text("")
    (out / "notes.txt").write_text("not an output of the engine")
    (out / "engineer_survey.xlsx").write_bytes(b"must never leave this machine")
    assert (out / "sheets").is_dir()
    assert push(prepared, "--execute") == 0
    sent = {key[len(PREFIX + "files/"):] for key in bucket.puts()[:-1]}
    assert sent == set(out_files(prepared))
    assert not any(p.startswith(("ratings/", "sheets/")) or p.endswith((".txt", ".xlsx", ".yaml", ".gpx", ".mp4"))
                   for p in sent)


def test_a_frame_file_the_table_does_not_list_stops_the_push(bucket, prepared, capsys):
    stray = prepared.parent / "out" / "frames" / "first" / "0_000" / "9999999.jpg"
    stray.write_bytes(b"left over from an earlier run")
    assert push(prepared, "--execute") == 1
    assert "9999999.jpg" in capsys.readouterr().err and bucket.puts() == []


def test_a_frame_that_no_longer_matches_its_hash_stops_the_push(bucket, prepared, capsys):
    rows = frames.read_frames_csv(prepared.parent / "out" / "frames.csv")
    victim = next(r for r in rows if r["status"] == "ok")["view_path"]
    (prepared.parent / "out" / victim).write_bytes(b"changed after stage 4")
    assert push(prepared, "--execute") == 1
    assert Path(victim).name in capsys.readouterr().err and bucket.puts() == []


@pytest.mark.parametrize("gone", ["frames.csv", "centreline.json", "sync.json"])
def test_unfinished_outputs_are_not_sent(bucket, prepared, capsys, gone):
    (prepared.parent / "out" / gone).unlink()
    assert push(prepared, "--execute") == 1
    assert gone in capsys.readouterr().err and bucket.puts() == []


def test_an_interrupted_push_leaves_no_manifest_and_resumes(bucket, prepared):
    bucket.fail_put_after = 5
    assert push(prepared, "--execute") == 1
    assert len(bucket.puts()) == 5 and MANIFEST_KEY not in bucket.objects
    bucket.fail_put_after = None
    assert push(prepared, "--execute") == 0
    assert len(bucket.puts()) == len(out_files(prepared)) + 1            # nothing was sent twice
    assert MANIFEST_KEY in bucket.objects


def test_a_name_is_never_overwritten_with_different_outputs(bucket, prepared, capsys):
    assert push(prepared, "--execute") == 0
    before = len(bucket.puts())
    assert push(prepared, "--execute") == 0                              # the same outputs: nothing to do
    assert len(bucket.puts()) == before
    coverage = prepared.parent / "out" / "coverage.json"
    coverage.write_text(coverage.read_text() + "\n")
    capsys.readouterr()
    assert push(prepared, "--execute") == 1
    assert "never overwritten" in capsys.readouterr().err and len(bucket.puts()) == before
    assert push(prepared, "--execute", name="prep-2") == 0               # a new name is how changed outputs go up


@pytest.mark.parametrize("name", ["a/b", "..", "", "x" * 65, "prep 1"])
def test_a_name_that_could_leave_its_folder_is_refused(bucket, prepared, capsys, name):
    assert push(prepared, "--execute", name=name) == 1
    assert "name" in capsys.readouterr().err and bucket.puts() == []


def test_a_key_that_cannot_write_is_said_plainly(bucket, prepared, capsys, monkeypatch):
    def denied(**kw):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "Access Denied"},
                           "ResponseMetadata": {"HTTPStatusCode": 403}}, "PutObject")
    monkeypatch.setattr(bucket, "put_object", denied)
    assert push(prepared, "--execute") == 1
    err = capsys.readouterr().err
    assert "write" in err and "TARA_OUTPUTS_ACCESS_KEY_ID" in err


# --- pull -------------------------------------------------------------------------------------

@pytest.mark.parametrize("change", [{"frame_spacing_m": 5}, {"section_length_m": 50},
                                    {"camera": {"utc_offset_hours": 3.0, "view_ahead_m": 8.0}}])
def test_pull_is_refused_when_the_survey_settings_differ(bucket, prepared, fresh, capsys, change):
    assert push(prepared, "--execute") == 0
    edit_yaml(fresh, **change)
    capsys.readouterr()
    assert pull(fresh) == 1
    assert next(iter(change)) in capsys.readouterr().err
    assert not (fresh.parent / "out").exists()


def test_settings_leave_out_where_the_survey_sits_on_this_machine(prepared, fresh):
    a, b = store.settings_of(load_manifest(prepared)), store.settings_of(load_manifest(fresh))
    assert a == b and json.loads(json.dumps(a)) == a
    assert {"chainage_origin", "road_end", "camera", "passes", "section_length_m", "frame_spacing_m",
            "image_format"} <= set(a)
    assert str(prepared.parent) not in json.dumps(a) and str(fresh.parent) not in json.dumps(b)
    assert a["passes"] == [{"id": "first", "primary": True, "gpx": "pass.gpx"}]


def test_pull_does_not_write_over_outputs_that_differ(bucket, prepared, fresh, capsys):
    assert push(prepared, "--execute") == 0
    mine = fresh.parent / "out" / "frames.csv"
    mine.parent.mkdir()
    mine.write_text("made here, with other settings\n")
    gets = len(bucket.gets())
    capsys.readouterr()
    assert pull(fresh) == 1
    assert "frames.csv" in capsys.readouterr().err
    assert mine.read_text() == "made here, with other settings\n"
    assert len(bucket.gets()) == gets + 1 and not (fresh.parent / "out" / "frames").exists()   # the manifest only


def test_pull_refuses_a_file_that_changed_in_the_bucket(bucket, prepared, fresh, capsys):
    assert push(prepared, "--execute") == 0
    key = PREFIX + "files/coverage.json"
    bucket.objects[key] = bucket.objects[key] + b" "
    capsys.readouterr()
    assert pull(fresh) == 1
    assert "coverage.json" in capsys.readouterr().err
    assert not (fresh.parent / "out" / "coverage.json").exists()
    assert not list((fresh.parent / "out").rglob("*.part"))


def test_pull_fetches_only_what_is_missing(bucket, prepared, fresh):
    assert push(prepared, "--execute") == 0
    assert pull(fresh) == 0
    (fresh.parent / "out" / "coverage.json").unlink()
    gets = len(bucket.gets())
    assert pull(fresh) == 0
    assert bucket.gets()[gets:] == [MANIFEST_KEY, PREFIX + "files/coverage.json"]


def test_pull_of_an_unknown_name_says_so(bucket, fresh, capsys):
    assert pull(fresh, name="never-pushed") == 1
    assert "never-pushed" in capsys.readouterr().err


# --- settings, and what may be committed ------------------------------------------------------

@pytest.mark.parametrize("missing", ENV)
def test_a_missing_setting_is_named(monkeypatch, missing):
    for name in ENV:
        monkeypatch.setenv(name, "https://example.invalid" if name == "TARA_STORE_ENDPOINT" else "value")
    monkeypatch.delenv(missing)
    with pytest.raises(store.StoreError, match=missing):
        store.outputs_client_from_env()


def test_outputs_have_their_own_bucket_and_key(monkeypatch):
    monkeypatch.setenv("TARA_STORE_ENDPOINT", "https://account.r2.example.invalid")
    monkeypatch.setenv("TARA_STORE_BUCKET", "footage-bucket")
    monkeypatch.setenv("TARA_STORE_ACCESS_KEY_ID", "read-only-id")
    monkeypatch.setenv("TARA_STORE_SECRET_ACCESS_KEY", "read-only-secret")
    monkeypatch.setenv("TARA_OUTPUTS_BUCKET", "outputs-bucket")
    monkeypatch.setenv("TARA_OUTPUTS_ACCESS_KEY_ID", "outputs-id")
    monkeypatch.setenv("TARA_OUTPUTS_SECRET_ACCESS_KEY", "outputs-secret")
    client, bucket_name = store.outputs_client_from_env()
    assert bucket_name == "outputs-bucket" and client.meta.endpoint_url == "https://account.r2.example.invalid"
    credentials = client._request_signer._credentials.get_frozen_credentials()
    assert credentials.access_key == "outputs-id" and credentials.secret_key == "outputs-secret"


def test_an_outputs_manifest_may_not_be_committed():
    assert tracked_files.reason_for("anywhere/outputs-manifest.json")


# --- the real bucket --------------------------------------------------------------------------

@pytest.mark.skipif(not all(os.environ.get(n) for n in ENV),
                    reason="TARA_STORE_ENDPOINT and TARA_OUTPUTS_* are not all set: real outputs bucket check skipped")
def test_the_real_outputs_bucket_takes_and_returns_a_small_snapshot(tmp_path):
    """Two made-up frames of fixed bytes under survey id ``selftest``: the same objects every run, so a rerun sends nothing."""
    def survey(root: Path, with_outputs: bool) -> Path:
        root.mkdir(parents=True)
        (root / "survey.yaml").write_text(yaml.safe_dump({
            "survey_id": "selftest", "road_name": "No road", "surface_type": "paved_asphalt",
            "chainage_origin": {"lat": 0.0, "lon": 0.0}, "camera": {"utc_offset_hours": 0},
            "passes": [{"id": "only", "clips_dir": "clips", "gpx": "pass.gpx", "primary": True}], "out_dir": "out"}))
        if with_outputs:
            out = root / "out"
            rows = []
            for i in range(2):
                rel = f"frames/only/0_000/{i:07d}.jpg"
                (out / rel).parent.mkdir(parents=True, exist_ok=True)
                (out / rel).write_bytes(bytes([i]) * 4096)
                rows.append({f: "" for f in frames.FIELDS} | {
                    "pass_id": "only", "section_index": 0, "section_id": "0+000", "target_chainage_m": 5 + 10 * i,
                    "status": "ok", "frame_path": rel, "view_path": rel,
                    "view_sha256": hashlib.sha256(bytes([i]) * 4096).hexdigest()})
            with open(out / "frames.csv", "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=frames.FIELDS)
                w.writeheader()
                w.writerows(rows)
            for name in ALWAYS:
                if name != "frames.csv":
                    (out / name).write_text("selftest\n")
        return root / "survey.yaml"

    made, other = survey(tmp_path / "a", True), survey(tmp_path / "b", False)
    args = ["--survey-id", "selftest", "--name", "selftest-v1"]
    assert cli.main(["store", "push-outputs", str(made), *args, "--execute"]) == 0
    assert cli.main(["store", "pull-outputs", str(other), *args]) == 0
    for p in sorted((made.parent / "out").rglob("*")):
        if p.is_file():
            assert sha256(other.parent / "out" / p.relative_to(made.parent / "out")) == sha256(p)
