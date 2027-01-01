"""Scripted checks for the standing rules in CLAUDE.md.

Each check takes the repository root and returns a list of violations as
``path/from/root.py:LINE: message`` strings. An empty list means the rule holds.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

RATING_IMAGE_MODULES = ("condition/views.py", "condition/frames.py")
RESIZE_CALLS = ("resize", "thumbnail", "pyrDown")
BROAD_EXCEPTIONS = ("Exception", "BaseException")
SEALED_TOKEN = "TARA_SEALED_SURVEY"
SEALED_ALLOWED = "condition/validation/sealed.py"
SKIP_DIRS = frozenset({"venv", ".venv", ".git", "tools", "acceptance", "tests", "__pycache__", "node_modules"})


def _python_files(root: Path, sub: str = "") -> Iterator[Path]:
    """Python files under ``root/sub``, skipping environment, tooling and test folders."""
    for path in sorted((root / sub).rglob("*.py")):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts[:-1]):
            yield path


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def check_native_resolution(root: Path) -> list[str]:
    """Report any call that shrinks an image in the modules that write rating images."""
    root = Path(root)
    found = []
    for rel in RATING_IMAGE_MODULES:
        path = root / rel
        if not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text(), filename=rel)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            if name in RESIZE_CALLS:
                found.append(f"{rel}:{node.lineno}: {name}() in a rating-image module; "
                             "rating images must stay at native resolution")
    return found


def _is_broad(handler: ast.ExceptHandler) -> bool:
    """True for a bare ``except`` or one that names Exception or BaseException."""
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(t, ast.Name) and t.id in BROAD_EXCEPTIONS for t in types)


def check_no_fallbacks(root: Path) -> list[str]:
    """Report broad exception handlers in ``condition/`` that never re-raise."""
    root = Path(root)
    found = []
    for path in _python_files(root, "condition"):
        rel = _rel(root, path)
        for node in ast.walk(ast.parse(path.read_text(), filename=rel)):
            if not isinstance(node, ast.ExceptHandler) or not _is_broad(node):
                continue
            if not any(isinstance(n, ast.Raise) for stmt in node.body for n in ast.walk(stmt)):
                found.append(f"{rel}:{node.lineno}: broad except with no raise; "
                             "a failure must be raised or reported, not replaced")
    return found


def check_sealed_path(root: Path) -> list[str]:
    """Report any reference to the sealed engineer survey outside its one allowed module."""
    root = Path(root)
    found = []
    for path in _python_files(root):
        rel = _rel(root, path)
        if rel == SEALED_ALLOWED:
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if SEALED_TOKEN in line:
                found.append(f"{rel}:{number}: {SEALED_TOKEN} referenced outside {SEALED_ALLOWED}")
    return found


SECRET_ASSIGNMENT = re.compile(
    r"(?i:SECRET_ACCESS_KEY|ACCESS_KEY_ID)[\"']?\s*[=:]\s*[\"']?[A-Za-z0-9/+]{16,}"  # a storage key given a value
    r"|sk-ant-[A-Za-z0-9_-]{16,}"                                                   # a Claude key or token
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"                                          # also inside a JSON key file
)
SECRET_SKIP_DIRS = frozenset({"venv", ".venv", ".git", "node_modules", "__pycache__"})
SECRET_MAX_BYTES = 1_000_000


def check_no_secrets(root: Path) -> list[str]:
    """Report lines in any text file that hold an access key.

    Looks for a name ending in SECRET_ACCESS_KEY or ACCESS_KEY_ID, in either case, followed by
    16 or more key characters, for Claude keys, and for private key blocks. The report gives the place and never repeats the value.
    """
    root = Path(root)
    found = []
    for path in sorted(root.rglob("*")):
        if SECRET_SKIP_DIRS.intersection(path.relative_to(root).parts) or not path.is_file():
            continue
        if path.stat().st_size > SECRET_MAX_BYTES:
            continue
        try:
            lines = path.read_text().splitlines()
        except (UnicodeDecodeError, OSError):
            continue  # not text, or not readable: nothing to scan
        for number, line in enumerate(lines, 1):
            if SECRET_ASSIGNMENT.search(line):
                found.append(f"{_rel(root, path)}:{number}: an access key appears to be written here; "
                             "keys belong in the environment, never in a file")
    return found


ALL_CHECKS = (check_native_resolution, check_no_fallbacks, check_sealed_path, check_no_secrets)
