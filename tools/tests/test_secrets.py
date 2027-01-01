"""Keys that an earlier version of the check let through. The samples are put together here, so this file holds none."""

import pytest

from tools.rule_checks import check_no_secrets

FILLER = "a1B2c3D4" * 4


@pytest.mark.parametrize("text", [
    "sk-" + "ant-api03-" + FILLER,
    '{"private_key": "-----BEGIN ' + 'PRIVATE KEY-----\\nMIIE"}',
    "-----BEGIN RSA " + "PRIVATE KEY-----",
    "aws_secret_" + "access_key = " + FILLER,
    "AWS_SECRET_" + "ACCESS_KEY=" + FILLER,
])
def test_a_key_is_found_and_not_repeated(tmp_path, text):
    (tmp_path / "notes.txt").write_text(text)
    found = check_no_secrets(tmp_path)
    assert len(found) == 1 and found[0].startswith("notes.txt:1:")
    assert FILLER not in found[0]


def test_talking_about_keys_is_allowed(tmp_path):
    (tmp_path / "notes.txt").write_text("grep for sk-" + "ant- keys; set AWS_SECRET_" + "ACCESS_KEY in the environment")
    assert check_no_secrets(tmp_path) == []
