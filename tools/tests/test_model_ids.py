"""Claude model IDs are written only in config/parameters.py (docs/MODEL_UPDATES.md, rule 1)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SETTINGS = "config/parameters.py"
SUFFIXES = {".py", ".yml", ".yaml", ".toml", ".sh", ".js"}
MODEL_ID = re.compile(r"\bclaude-(?:[a-z]+-)?\d[\w.-]*")
# Written before this rule. Only this exact ID is excused, so a new one in the same file fails.
EXCUSED = {("agent/orchestrator.py", "claude-opus-4-6")}


def _is_application_file(name: str) -> bool:
    path = Path(name)
    return (path.suffix in SUFFIXES and name != SETTINGS
            and path.parts[0] not in {"acceptance", "docs", "data"} and "tests" not in path.parts)


def test_model_ids_are_only_in_the_settings_file() -> None:
    names = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], check=True, capture_output=True,
                           text=True).stdout.split("\0")
    found = {(name, model) for name in names if name and _is_application_file(name)
             for model in MODEL_ID.findall((REPO / name).read_text(encoding="utf-8"))}
    assert sorted(found - EXCUSED) == [], f"move these model IDs to {SETTINGS}"


def test_the_settings_file_still_holds_model_ids() -> None:
    assert MODEL_ID.search((REPO / SETTINGS).read_text(encoding="utf-8"))


@pytest.mark.parametrize("text", ["claude-opus-5-6", "claude-sonnet-5", "claude-3-haiku-20240307", "claude-newname-7"])
def test_model_ids_are_recognised(text: str) -> None:
    assert MODEL_ID.findall(f'MODEL = "{text}"') == [text]


@pytest.mark.parametrize("text", ["anthropics/claude-code-action@v1", "claude-review.yml", "claude_args"])
def test_other_names_are_not_model_ids(text: str) -> None:
    assert MODEL_ID.findall(text) == []
