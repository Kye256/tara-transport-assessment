"""Stage 13 also adds a secrets rule check and lets stages be built out of numeric order."""

from __future__ import annotations

from pathlib import Path

from tools import rule_checks, verify

REPO = Path(__file__).resolve().parents[2]
KEY = "0123456789abcdef0123456789abcdef"


def test_a_committed_key_is_caught(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / ".env").write_text(f"TARA_STORE_SECRET_ACCESS_KEY={KEY}{KEY}\n")
    (tmp_path / "config" / "settings.py").write_text(f'TARA_STORE_ACCESS_KEY_ID = "{KEY}"\n')
    (tmp_path / "notes.md").write_text("Set TARA_STORE_SECRET_ACCESS_KEY=<your secret> in the environment.\n"
                                       "TARA_STORE_ACCESS_KEY_ID=\n")
    found = rule_checks.check_no_secrets(tmp_path)
    assert len(found) == 2
    assert any(f.startswith(".env:1:") for f in found) and any(f.startswith("config/settings.py:1:") for f in found)
    assert not any(KEY in f for f in found)                    # the report never repeats the secret


def test_the_repository_holds_no_keys_and_the_check_is_wired_in():
    assert rule_checks.check_no_secrets in rule_checks.ALL_CHECKS
    assert rule_checks.check_no_secrets(REPO) == []
    ignored = (REPO / ".gitignore").read_text().splitlines()
    assert ".env" in ignored


def _mini(tmp_path: Path, built: str) -> Path:
    for n in (0, 1, 2, 13):
        (tmp_path / "acceptance" / f"stage{n:02d}").mkdir(parents=True)
    (tmp_path / "docs" / "build").mkdir(parents=True)
    (tmp_path / "docs" / "build" / "built.txt").write_text(built)
    return tmp_path


def test_verify_runs_the_stage_asked_for_plus_the_stages_already_built(tmp_path):
    root = _mini(tmp_path, "# stages whose build is merged\n0\n1\n")
    assert verify.test_dirs(root, 13) == ["condition/tests", "acceptance/stage00", "acceptance/stage01", "acceptance/stage13"]
    assert verify.test_dirs(root, 2) == ["condition/tests", "acceptance/stage00", "acceptance/stage01", "acceptance/stage02"]
    assert verify.test_dirs(root, 1) == ["condition/tests", "acceptance/stage00", "acceptance/stage01"]
    (root / "docs" / "build" / "built.txt").write_text("0\n1\n13\n")
    assert verify.test_dirs(root, 2) == ["condition/tests", "acceptance/stage00", "acceptance/stage01",
                                         "acceptance/stage02", "acceptance/stage13"]


def test_the_built_list_records_this_stage():
    built = {int(line) for line in (REPO / "docs" / "build" / "built.txt").read_text().split() if line.isdigit()}
    assert {0, 1, 13} <= built
    assert not verify._is_frozen("docs/build/built.txt")
