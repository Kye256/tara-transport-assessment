"""Real-footage checks without the Mac: pull the survey from the store when one is configured.

If TARA_SURVEY_DIR is not set and the store settings and TARA_STORE_SURVEY_ID are, the survey is
pulled (and verified) into a cache folder before tests are collected, and TARA_SURVEY_DIR is pointed
at it. A failed pull is an error, never a skip. The cache folder is TARA_STORE_CACHE, or
~/.cache/tara-surveys.
"""

from __future__ import annotations

import os
from pathlib import Path

STORE_VARS = ("TARA_STORE_ENDPOINT", "TARA_STORE_BUCKET", "TARA_STORE_ACCESS_KEY_ID",
              "TARA_STORE_SECRET_ACCESS_KEY", "TARA_STORE_SURVEY_ID")


def pytest_configure(config) -> None:
    if os.environ.get("TARA_SURVEY_DIR") or not all(os.environ.get(v) for v in STORE_VARS):
        return
    from condition import store
    survey_id = os.environ["TARA_STORE_SURVEY_ID"]
    cache = Path(os.environ.get("TARA_STORE_CACHE", Path.home() / ".cache" / "tara-surveys")) / survey_id
    client, bucket = store.client_from_env()
    store.pull(client, bucket, survey_id, cache)
    os.environ["TARA_SURVEY_DIR"] = str(cache)
