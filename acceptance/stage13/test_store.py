"""Stage 13: one verified copy of a survey in a bucket; pulls are checked; nothing unlisted is sent."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from condition import cli, store

from acceptance.stage13.helpers import BUCKET, FakeBucket, make_survey, sha256

SID = "test-survey"
PREFIX = f"surveys/{SID}/"
ENV = ("TARA_STORE_ENDPOINT", "TARA_STORE_BUCKET", "TARA_STORE_ACCESS_KEY_ID", "TARA_STORE_SECRET_ACCESS_KEY")


@pytest.fixture
def bucket(monkeypatch) -> FakeBucket:
    fake = FakeBucket()
    monkeypatch.setattr(store, "client_from_env", lambda: (fake, BUCKET))
    return fake


@pytest.fixture
def survey(tmp_path) -> dict:
    return make_survey(tmp_path / "survey")


def _push(s: dict, *extra: str) -> int:
    return cli.main(["store", "push", str(s["ingest"]), "--clips-dir", str(s["clips_dir"]), "--survey-id", SID, *extra])


def _pull(to: Path, sid: str = SID) -> int:
    return cli.main(["store", "pull", sid, "--to", str(to)])


def test_push_is_a_dry_run_unless_told_to_execute(bucket, survey, capsys):
    assert _push(survey) == 0
    out = capsys.readouterr().out
    assert "dry run" in out.lower() and "--execute" in out
    for name in survey["pass_clips"]:
        assert name in out
    assert bucket.puts() == [] and bucket.objects == {}


def test_push_then_pull_returns_identical_files(bucket, survey, tmp_path):
    assert _push(survey, "--execute") == 0
    clip_keys = sorted(k for k in bucket.objects if k.startswith(PREFIX + "clips/"))
    assert clip_keys == [PREFIX + "clips/" + n for n in survey["pass_clips"]]      # pass clips only
    assert sorted(k for k in bucket.objects if k.startswith(PREFIX + "gpx/")) == sorted(PREFIX + "gpx/" + g.name for g in survey["gpx"])
    assert not any(survey["clutter"] in k or survey["truncated"] in k for k in bucket.objects)
    manifest = json.loads(bucket.objects[PREFIX + "store-manifest.json"])
    assert manifest["survey_id"] == SID
    by_name = {f["name"]: f for f in manifest["files"]}
    assert len(by_name) == len(survey["pass_clips"]) + 2
    for name in survey["pass_clips"]:
        local = survey["clips_dir"] / name
        assert by_name[name]["sha256"] == sha256(local) and by_name[name]["bytes"] == local.stat().st_size
        assert by_name[name]["kind"] == "clip" and by_name[name]["key"] == PREFIX + "clips/" + name
    assert bucket.puts()[-1] == PREFIX + "store-manifest.json"                      # the manifest goes last
    to = tmp_path / "pulled"
    assert _pull(to) == 0
    for name in survey["pass_clips"]:
        assert (to / "clips" / name).read_bytes() == (survey["clips_dir"] / name).read_bytes()
    assert sorted(p.name for p in (to / "gpx").iterdir()) == sorted(g.name for g in survey["gpx"])
    assert sorted(p.name for p in (to / "clips").iterdir()) == survey["pass_clips"]


def test_extra_files_must_be_named_and_known(bucket, survey):
    assert _push(survey, "--execute", "--also", "not_in_the_folder.mp4") != 0
    assert bucket.objects == {}                                                    # refused before anything was sent
    assert _push(survey, "--execute", "--also", survey["truncated"]) == 0
    manifest = json.loads(bucket.objects[PREFIX + "store-manifest.json"])
    extra = [f for f in manifest["files"] if f["kind"] == "extra"]
    assert [f["name"] for f in extra] == [survey["truncated"]]
    assert PREFIX + "clips/" + survey["truncated"] in bucket.objects


def test_an_interrupted_push_leaves_no_manifest_and_resumes(bucket, survey):
    bucket.fail_put_after = 3
    assert _push(survey, "--execute") != 0
    assert PREFIX + "store-manifest.json" not in bucket.objects
    sent_first = set(bucket.puts())
    assert len(sent_first) == 3
    bucket.fail_put_after = None
    assert _push(survey, "--execute") == 0
    assert not sent_first & set(bucket.puts()[3:])                                  # nothing is sent twice
    assert PREFIX + "store-manifest.json" in bucket.objects


def test_a_survey_id_is_never_overwritten_with_different_files(bucket, survey, capsys):
    assert _push(survey, "--execute") == 0
    before = dict(bucket.objects)
    first = survey["clips_dir"] / survey["pass_clips"][0]
    first.write_bytes(first.read_bytes() + b"changed")
    capsys.readouterr()
    assert _push(survey, "--execute") != 0
    assert SID in capsys.readouterr().err
    assert bucket.objects == before


def test_pull_refuses_a_file_that_changed_in_the_bucket(bucket, survey, tmp_path, capsys):
    assert _push(survey, "--execute") == 0
    victim = survey["pass_clips"][1]
    bucket.objects[PREFIX + "clips/" + victim] += b"tampered"
    to = tmp_path / "pulled"
    assert _pull(to) != 0
    assert victim in capsys.readouterr().err
    assert not (to / "clips" / victim).exists()                                    # no unverified copy is left behind


def test_pull_fetches_only_what_is_missing_or_wrong(bucket, survey, tmp_path):
    assert _push(survey, "--execute") == 0
    to = tmp_path / "pulled"
    assert _pull(to) == 0
    bucket.calls.clear()
    assert _pull(to) == 0
    assert bucket.gets() == [PREFIX + "store-manifest.json"]
    damaged = survey["pass_clips"][0]
    (to / "clips" / damaged).write_bytes(b"damaged")
    bucket.calls.clear()
    assert _pull(to) == 0
    assert sorted(bucket.gets()) == sorted([PREFIX + "store-manifest.json", PREFIX + "clips/" + damaged])
    assert sha256(to / "clips" / damaged) == sha256(survey["clips_dir"] / damaged)


def test_pull_of_an_unknown_survey_says_so(bucket, tmp_path, capsys):
    assert _pull(tmp_path / "pulled", "no-such-survey") != 0
    assert "no-such-survey" in capsys.readouterr().err


def test_pull_can_take_one_kind(bucket, survey, tmp_path):
    assert _push(survey, "--execute") == 0
    manifest = store.pull(bucket, BUCKET, SID, tmp_path / "pulled", kinds=("gpx",))
    assert len(manifest["files"]) == len(survey["pass_clips"]) + 2                  # the whole manifest comes back
    assert not (tmp_path / "pulled" / "clips").exists() or not any((tmp_path / "pulled" / "clips").iterdir())
    assert len(list((tmp_path / "pulled" / "gpx").iterdir())) == 2


@pytest.mark.parametrize("missing", ENV)
def test_a_missing_setting_is_named(monkeypatch, missing):
    for name in ENV:
        monkeypatch.setenv(name, "https://example.invalid" if name == "TARA_STORE_ENDPOINT" else "value")
    monkeypatch.delenv(missing)
    with pytest.raises(store.StoreError, match=missing):
        store.client_from_env()


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("TARA_STORE_ENDPOINT", "https://account.r2.example.invalid")
    monkeypatch.setenv("TARA_STORE_BUCKET", "surveys-bucket")
    monkeypatch.setenv("TARA_STORE_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("TARA_STORE_SECRET_ACCESS_KEY", "secret")
    client, bucket_name = store.client_from_env()
    assert bucket_name == "surveys-bucket"
    assert client.meta.endpoint_url == "https://account.r2.example.invalid"


@pytest.mark.skipif(not all(os.environ.get(n) for n in (*ENV, "TARA_STORE_SURVEY_ID")),
                    reason="TARA_STORE_* and TARA_STORE_SURVEY_ID are not all set: real bucket check skipped")
def test_real_bucket_holds_the_survey(tmp_path):
    """Namungoona-Kakiri, 10 Dec 2026, in the real bucket. Pulls the GPX files only; the clips are pulled by acceptance/conftest.py."""
    client, bucket_name = store.client_from_env()
    manifest = store.pull(client, bucket_name, os.environ["TARA_STORE_SURVEY_ID"], tmp_path / "pulled", kinds=("gpx",))
    kinds = [f["kind"] for f in manifest["files"]]
    # The two passes list 42 and 54 clips, but the clip recorded as one pass ended and the next
    # began belongs to both and is stored once: 95 distinct clips.
    assert kinds.count("clip") == 95 and kinds.count("gpx") == 2
    assert "2026_12_10_160800_00.MP4" in [f["name"] for f in manifest["files"] if f["kind"] == "extra"]
    assert len(list((tmp_path / "pulled" / "gpx").glob("*.gpx"))) == 2
