"""Names that come from the bucket, or are typed, cannot place a file outside the survey's own folder."""

import io
import json

import pytest

from condition.store import StoreError, pull, survey_prefix


class Bucket:
    """Serves one stored manifest and refuses to hand over anything else."""

    def __init__(self, name: str) -> None:
        entry = {"key": "k", "kind": "clip", "name": name, "bytes": 1, "sha256": "x"}
        self.manifest = json.dumps({"files": [entry]}).encode()
        self.reads = 0

    def get_object(self, Bucket: str, Key: str) -> dict:
        self.reads += 1
        assert self.reads == 1, "a file was downloaded"
        return {"Body": io.BytesIO(self.manifest)}


@pytest.mark.parametrize("name", ["../../escaped.txt", "/tmp/escaped.txt", "a/../../b.mp4", "..\\\\b.mp4", "", "."])
def test_a_name_outside_the_folder_is_refused_before_any_download(tmp_path, name):
    with pytest.raises(StoreError, match="not a file inside"):
        pull(Bucket(name), "bucket", "survey", tmp_path / "to")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("survey_id", ["", "..", "../other", "a/b", "a b", ".hidden"])
def test_a_survey_id_is_one_plain_name(survey_id):
    with pytest.raises(StoreError, match="not a survey id"):
        survey_prefix(survey_id)
