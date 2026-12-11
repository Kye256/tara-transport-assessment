"""A run too large for one batch is split; only a single request over the budget is refused, before any spend."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from condition import method as M
from condition import rater
from config import parameters as P


def _jobs(root, sections: int = 2) -> list[dict]:
    rows = []
    for s in range(sections):
        rel = f"views/outbound/{s:04d}/00.jpg"
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(path), np.full((180, 320, 3), 128, dtype=np.uint8))
        rows.append({"pass_id": "outbound", "section_index": str(s), "section_id": f"0+{s * 100:03d}",
                     "target_chainage_m": str(s * 100 + 5), "status": "ok", "flags": "", "view_width": "320",
                     "view_height": "180", "view_path": rel, "view_sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return rater.jobs(rows, 100.0, 10.0)[0]


def test_a_request_over_the_budget_is_refused_and_nothing_is_reserved(tmp_path, monkeypatch):
    method = M.load_method()
    prompt = M.render_prompt(method)
    job_list = _jobs(tmp_path)
    created = []
    client = NS(messages=NS(batches=NS(create=lambda requests: created.append(requests))))
    monkeypatch.setattr(P, "RATING_BATCH_BUDGET_BYTES", 1000)
    with pytest.raises(rater.RaterError, match="one batch"):
        rater.run(tmp_path, method, prompt, job_list, "claude-opus-5-5", "big", cap_usd=50.0, execute=True, client=client)
    assert created == [] and not (tmp_path / "ratings").exists()


def test_a_run_over_the_budget_is_split_not_refused(tmp_path, monkeypatch):
    method = M.load_method()
    prompt = M.render_prompt(method)
    job_list = _jobs(tmp_path)
    one = rater.request_bytes(rater.build_request(method, prompt, job_list[0], "claude-opus-5-5", tmp_path))
    monkeypatch.setattr(P, "RATING_BATCH_BUDGET_BYTES", int(one * 1.5))
    record = rater.run(tmp_path, method, prompt, job_list, "claude-opus-5-5", "split")
    assert [b["custom_ids"] for b in record["batches"]] == [["outbound-0"], ["outbound-1"]]


def test_a_dry_run_records_the_batch_size(tmp_path):
    method = M.load_method()
    prompt = M.render_prompt(method)
    record = rater.run(tmp_path, method, prompt, _jobs(tmp_path), "claude-opus-5-5", "dry")
    assert 0 < record["batch_bytes"] < 2**20
