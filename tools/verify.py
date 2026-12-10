"""Prove that a build stage is finished: ``python tools/verify.py --stage N``.

Runs the frozen-file check (on build branches), the rule checks, the unit tests
and the acceptance tests of stage N and of every stage already built
(``docs/build/built.txt``). The last line of output is
``STAGE N PASS`` or ``STAGE N FAIL``.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import rule_checks  # noqa: E402

FROZEN_DIRS = ("acceptance", "docs/build")
UNIT_TESTS = "condition/tests"
BUILT_LIST = "docs/build/built.txt"


def frozen_check_applies(branch: str) -> bool:
    """The frozen check runs on build branches only; spec branches are where frozen files change."""
    return branch.startswith("build/")


def _is_frozen(rel: str) -> bool:
    """Everything under acceptance/, and stage briefs in docs/build/ except BLOCKED notes."""
    if rel.startswith("acceptance/"):
        return True
    name = rel.rsplit("/", 1)[-1]
    return (rel.startswith("docs/build/") and fnmatch.fnmatch(name, "stage-*.md")
            and not name.endswith("-BLOCKED.md"))


def _git_lines(root: Path, *args: str) -> list[str]:
    result = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return [line for line in result.stdout.splitlines() if line]


def frozen_violations(root: Path, base: str) -> list[str]:
    """Frozen files this branch changed since it left the git ref ``base``.

    The working tree is compared with the merge-base of ``base`` and HEAD, so a
    spec merged to ``base`` later does not count against an older build branch.
    Changed, deleted, committed and untracked files all count. Returns sorted
    paths relative to the root.
    """
    fork = _git_lines(root, "merge-base", base, "HEAD")[0]
    changed = _git_lines(root, "diff", "--name-only", fork, "--", *FROZEN_DIRS)
    untracked = _git_lines(root, "ls-files", "--others", "--exclude-standard", "--", *FROZEN_DIRS)
    return sorted({rel for rel in changed + untracked if _is_frozen(rel)})


def built_stages(root: Path) -> set[int] | None:
    """Stage numbers listed in docs/build/built.txt, or None when the file does not exist."""
    path = Path(root) / BUILT_LIST
    if not path.is_file():
        return None
    return {int(line) for line in (raw.strip() for raw in path.read_text().splitlines()) if line.isdigit()}


def test_dirs(root: Path, stage: int) -> list[str]:
    """The test folders for a stage: unit tests, then acceptance folders in numeric order.

    With a built list, those are the stages already built plus the stage asked
    for, so a stage can be built out of numeric order. Without one, every stage
    from 0 up to the stage asked for.
    """
    built = built_stages(root)
    stages = set(range(stage + 1)) if built is None else built | {stage}
    return [UNIT_TESTS] + [f"acceptance/stage{n:02d}" for n in sorted(stages)
                           if (Path(root) / "acceptance" / f"stage{n:02d}").is_dir()]


def current_branch(root: Path) -> str:
    """The branch being verified: the pull request's head in CI, otherwise the checked-out branch."""
    return os.environ.get("GITHUB_HEAD_REF") or _git_lines(root, "rev-parse", "--abbrev-ref", "HEAD")[0]


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns 0 on pass, 1 on fail, 2 when the stage has no acceptance tests."""
    parser = argparse.ArgumentParser(prog="python tools/verify.py", description=__doc__)
    parser.add_argument("--stage", type=int, required=True, help="stage number, e.g. 0")
    stage = parser.parse_args(argv).stage
    stage_dir = f"stage{stage:02d}"
    if not (ROOT / "acceptance" / stage_dir).is_dir():
        print(f"ERROR: no acceptance tests for stage {stage}: acceptance/{stage_dir} does not exist")
        return 2

    problems: list[str] = []
    branch = current_branch(ROOT)
    if frozen_check_applies(branch):
        base = os.environ.get("VERIFY_BASE", "origin/main")
        problems += [f"{rel}: frozen file changed on build branch '{branch}' (compared with {base})"
                     for rel in frozen_violations(ROOT, base)]
    else:
        print(f"Frozen check skipped: '{branch}' is not a build branch.")

    for check in rule_checks.ALL_CHECKS:
        problems += check(ROOT)

    dirs = test_dirs(ROOT, stage)
    sys.stdout.flush()
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--import-mode=importlib", *dirs],
        cwd=ROOT)
    if tests.returncode != 0:
        problems.append(f"pytest exited {tests.returncode} over {' '.join(dirs)}")

    for problem in problems:
        print(f"FAIL: {problem}")
    print(f"STAGE {stage} {'FAIL' if problems else 'PASS'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
