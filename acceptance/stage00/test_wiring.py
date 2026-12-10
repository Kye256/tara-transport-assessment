"""Stage 0: Makefile, CI workflow and CLAUDE.md are wired to the verify command."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_make_verify_calls_the_verify_tool():
    r = subprocess.run(["make", "-n", "verify", "STAGE=3"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "tools/verify.py --stage 3" in r.stdout
    r = subprocess.run(["make", "-n", "verify"], cwd=REPO, capture_output=True, text=True)
    assert r.returncode != 0, "make verify without STAGE must stop with an error, not pick a stage"


def test_ci_runs_verify_on_every_pull_request():
    wf = REPO / ".github" / "workflows" / "ci.yml"
    doc = yaml.safe_load(wf.read_text())
    triggers = doc.get("on", doc.get(True))  # YAML reads a bare `on` key as True
    assert "pull_request" in triggers
    text = wf.read_text()
    assert "tools/verify.py --stage" in text
    assert "fetch-depth: 0" in text, "the frozen check needs origin/main in the checkout"
    assert "ANTHROPIC_API_KEY" not in text, "CI makes no paid calls"


def test_claude_md_states_the_standing_rules():
    text = (REPO / "CLAUDE.md").read_text()
    assert "## Standing rules" in text
    for phrase in ("make verify STAGE=", "acceptance/", "TARA_SEALED_SURVEY", "docs/build/",
                   "native resolution", "dry run"):
        assert phrase in text, phrase
