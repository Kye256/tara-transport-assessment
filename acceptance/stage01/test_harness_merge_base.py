"""Stage 1 also corrects the harness: the frozen check must not fail because main moved on."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from tools import verify

REPO = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> None:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


def test_new_specs_merged_to_main_do_not_fail_an_older_build_branch(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(REPO / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "acceptance" / "stage00").mkdir(parents=True)
    (root / "acceptance" / "stage00" / "test_a.py").write_text("def test_ok():\n    assert True\n")
    (root / ".gitignore").write_text("__pycache__/\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "build/stage-00")
    (root / "work.py").write_text("x = 1\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "work")
    # Meanwhile the next stage's spec lands on main.
    _git(root, "checkout", "-q", "main")
    (root / "acceptance" / "stage01").mkdir()
    (root / "acceptance" / "stage01" / "test_b.py").write_text("def test_ok():\n    assert True\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "spec for stage 1")
    _git(root, "checkout", "-q", "build/stage-00")
    assert verify.frozen_violations(root, "main") == []
    # A real edit on the build branch is still caught.
    (root / "acceptance" / "stage00" / "test_a.py").write_text("def test_ok():\n    pass\n")
    assert verify.frozen_violations(root, "main") == ["acceptance/stage00/test_a.py"]
