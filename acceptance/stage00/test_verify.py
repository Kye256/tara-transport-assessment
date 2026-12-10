"""Stage 0: one command proves a stage is finished, and acceptance tests cannot be edited to pass."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools import verify

REPO = Path(__file__).resolve().parents[2]
PASSING = "def test_ok():\n    assert True\n"
FAILING = "def test_bad():\n    assert False\n"


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    env.pop("GITHUB_HEAD_REF", None)
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


@pytest.fixture
def mini(tmp_path) -> Path:
    """A small repository with this repository's tools/, one passing unit test and a stage 0 test."""
    root = tmp_path / "repo"
    shutil.copytree(REPO / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    _write(root, "condition/__init__.py", "")
    _write(root, "condition/views.py", "x = 1\n")
    _write(root, "condition/frames.py", "x = 1\n")
    _write(root, "condition/tests/__init__.py", "")
    _write(root, "condition/tests/test_unit.py", PASSING)
    _write(root, "acceptance/stage00/test_a.py", PASSING)
    _write(root, "docs/build/stage-00-harness.md", "brief\n")
    _write(root, ".gitignore", "__pycache__/\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _verify(root: Path, stage: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, VERIFY_BASE="main")
    env.pop("GITHUB_HEAD_REF", None)
    return subprocess.run([sys.executable, "tools/verify.py", "--stage", stage],
                          cwd=root, env=env, capture_output=True, text=True)


def _last_line(r: subprocess.CompletedProcess) -> str:
    return r.stdout.strip().splitlines()[-1]


def test_pass_and_fail_are_reported_on_the_last_line(mini):
    r = _verify(mini, "0")
    assert r.returncode == 0 and _last_line(r) == "STAGE 0 PASS", r.stdout + r.stderr
    _write(mini, "acceptance/stage00/test_b.py", FAILING)
    r = _verify(mini, "0")
    assert r.returncode == 1 and _last_line(r) == "STAGE 0 FAIL"
    assert "test_b.py" in r.stdout


def test_a_failing_unit_test_fails_the_stage(mini):
    _write(mini, "condition/tests/test_unit.py", FAILING)
    r = _verify(mini, "0")
    assert r.returncode == 1 and _last_line(r) == "STAGE 0 FAIL"


def test_a_stage_includes_every_earlier_stage(mini):
    _write(mini, "acceptance/stage01/test_a.py", PASSING)
    assert _verify(mini, "1").returncode == 0
    _write(mini, "acceptance/stage00/test_b.py", FAILING)
    r = _verify(mini, "1")
    assert r.returncode == 1 and _last_line(r) == "STAGE 1 FAIL"
    # A later stage's tests do not run for an earlier stage.
    (mini / "acceptance/stage00/test_b.py").unlink()
    _write(mini, "acceptance/stage01/test_b.py", FAILING)
    assert _verify(mini, "0").returncode == 0
    assert _verify(mini, "1").returncode == 1


def test_a_stage_with_no_acceptance_tests_is_an_error_not_a_pass(mini):
    r = _verify(mini, "5")
    assert r.returncode == 2 and "stage05" in (r.stdout + r.stderr)
    assert "PASS" not in r.stdout


def test_a_rule_violation_fails_the_stage(mini):
    _write(mini, "condition/views.py", "import cv2\n\ndef v(a):\n    return cv2.resize(a, (1, 1))\n")
    r = _verify(mini, "0")
    assert r.returncode == 1 and _last_line(r) == "STAGE 0 FAIL" and "condition/views.py" in r.stdout


def test_frozen_check_applies_to_build_branches_only():
    assert verify.frozen_check_applies("build/stage-03")
    assert verify.frozen_check_applies("build/stage-00-harness")
    assert not verify.frozen_check_applies("spec/stage-03")
    assert not verify.frozen_check_applies("main")


def test_changed_acceptance_test_fails_on_a_build_branch(mini):
    _git(mini, "checkout", "-q", "-b", "build/stage-00")
    assert _verify(mini, "0").returncode == 0  # nothing frozen has changed yet
    _write(mini, "acceptance/stage00/test_a.py", "def test_ok():\n    pass  # loosened\n")
    r = _verify(mini, "0")
    assert r.returncode == 1 and _last_line(r) == "STAGE 0 FAIL"
    assert "acceptance/stage00/test_a.py" in r.stdout
    # Committing the change does not hide it.
    _git(mini, "commit", "-q", "-am", "loosen")
    assert verify.frozen_violations(mini, "main") == ["acceptance/stage00/test_a.py"]


def test_frozen_paths(mini):
    _git(mini, "checkout", "-q", "-b", "build/stage-00")
    _write(mini, "condition/new.py", "x = 2\n")                       # ordinary work
    _write(mini, "docs/build/stage-00-BLOCKED.md", "cannot do X\n")   # the one file a goal may add here
    _write(mini, "docs/build/gate-A.md", "answers\n")                 # gate notes are not briefs
    assert verify.frozen_violations(mini, "main") == []
    _write(mini, "acceptance/stage00/test_new.py", PASSING)           # new, untracked
    _write(mini, "docs/build/stage-00-harness.md", "easier brief\n")  # edited brief
    (mini / "acceptance" / "stage00" / "test_a.py").unlink()          # deleted test
    assert verify.frozen_violations(mini, "main") == [
        "acceptance/stage00/test_a.py", "acceptance/stage00/test_new.py", "docs/build/stage-00-harness.md"]


def test_the_same_change_is_allowed_on_a_spec_branch(mini):
    _git(mini, "checkout", "-q", "-b", "spec/stage-01")
    _write(mini, "acceptance/stage01/test_a.py", PASSING)
    r = _verify(mini, "1")
    assert r.returncode == 0 and "frozen check skipped" in r.stdout.lower()
