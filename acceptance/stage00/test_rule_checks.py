"""Stage 0: the standing rules are checked by script."""

from __future__ import annotations

from pathlib import Path

from tools import rule_checks

REPO = Path(__file__).resolve().parents[2]

CLEAN_VIEW = "def carriageway_view(frame, crop):\n    return frame[crop.y:crop.y + crop.height, crop.x:crop.x + crop.width]\n"


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def test_repository_passes_every_rule_check():
    assert rule_checks.check_native_resolution(REPO) == []
    assert rule_checks.check_no_fallbacks(REPO) == []
    assert rule_checks.check_sealed_path(REPO) == []


def test_resize_in_a_rating_image_module_is_caught(tmp_path):
    for call in ("cv2.resize(frame, (960, 540))", "image.resize((960, 540))",
                 "image.thumbnail((960, 540))", "cv2.pyrDown(frame)"):
        root = _tree(tmp_path / call[:9].replace(".", "_").replace("(", "_"), {
            "condition/views.py": f"import cv2\n\ndef carriageway_view(frame, crop):\n    return {call}\n",
            "condition/frames.py": "x = 1\n",
        })
        found = rule_checks.check_native_resolution(root)
        assert len(found) == 1 and "condition/views.py:4" in found[0], (call, found)
    root = _tree(tmp_path / "frames", {"condition/views.py": CLEAN_VIEW,
                                        "condition/frames.py": "import cv2\n\ndef f(a):\n    return cv2.resize(a, (1, 1))\n"})
    assert len(rule_checks.check_native_resolution(root)) == 1


def test_resize_outside_rating_image_modules_is_allowed(tmp_path):
    # Thumbnails for contact sheets and motion measurement may shrink frames; ratings may not.
    root = _tree(tmp_path, {
        "condition/views.py": CLEAN_VIEW,
        "condition/frames.py": "x = 1\n",
        "condition/contact.py": "import cv2\n\ndef thumb(a):\n    return cv2.resize(a, (480, 270))\n",
    })
    assert rule_checks.check_native_resolution(root) == []
    assert {"condition/views.py", "condition/frames.py"} <= set(rule_checks.RATING_IMAGE_MODULES)


def test_swallowed_exceptions_are_caught(tmp_path):
    bad = {
        "bare": "def f():\n    try:\n        return g()\n    except:\n        return 'fair'\n",
        "broad": "def f():\n    try:\n        return g()\n    except Exception:\n        return {'iri': 8.0}\n",
        "tuple": "def f():\n    try:\n        return g()\n    except (ValueError, Exception) as e:\n        print(e)\n",
        "base": "def f():\n    for x in y:\n        try:\n            g(x)\n        except BaseException:\n            continue\n",
    }
    for name, src in bad.items():
        root = _tree(tmp_path / name, {"condition/rate.py": src})
        found = rule_checks.check_no_fallbacks(root)
        assert len(found) == 1 and "condition/rate.py" in found[0], (name, found)


def test_honest_exception_handling_is_allowed(tmp_path):
    root = _tree(tmp_path, {
        "condition/a.py": "def f():\n    try:\n        return g()\n    except ValueError as e:\n        return None\n",
        "condition/b.py": "def f():\n    try:\n        return g()\n    except Exception as e:\n        raise RuntimeError('rating failed') from e\n",
        "condition/c.py": "def f():\n    try:\n        return g()\n    except Exception:\n        log()\n        raise\n",
        # Tests and code outside condition/ are not scanned by this rule.
        "condition/tests/test_x.py": "def f():\n    try:\n        g()\n    except Exception:\n        pass\n",
        "video/old.py": "def f():\n    try:\n        g()\n    except Exception:\n        return 'fair'\n",
    })
    assert rule_checks.check_no_fallbacks(root) == []


def test_sealed_survey_is_reachable_from_one_module_only(tmp_path):
    token = rule_checks.SEALED_TOKEN
    assert token == "TARA_SEALED_SURVEY"
    root = _tree(tmp_path, {
        "condition/validation/sealed.py": f"import os\nPATH = os.environ['{token}']\n",
        "condition/rate.py": "x = 1\n",
    })
    assert rule_checks.check_sealed_path(root) == []
    for rel in ("condition/rate.py", "engine/cba.py", "app.py", "scripts/peek.py"):
        r = _tree(tmp_path / rel.replace("/", "_"), {rel: f"import os\np = os.environ.get('{token}')\n"})
        found = rule_checks.check_sealed_path(r)
        assert len(found) == 1 and rel in found[0], (rel, found)
