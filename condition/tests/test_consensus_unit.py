"""Consensus details that the stage 9 acceptance tests do not reach."""

import pytest

from condition import consensus
from condition.manifest import load_manifest

from acceptance.stage09 import helpers as h


def test_a_decision_is_not_kept_when_the_record_cannot_be_rebuilt(tmp_path):
    m = load_manifest(h.survey(tmp_path, sections=2))
    h.rate(tmp_path, "a", {("out", 0): {"potholes": h.present(3, 2, count=1)}})
    ratings = h.rate(tmp_path, "b")
    consensus.build(m, h.METHOD, consensus.load_rules(), ["a", "b"], "c1")
    ratings.unlink()
    with pytest.raises(consensus.ConsensusError, match="collected"):
        consensus.record_decision(m.out_dir, h.METHOD, "c1", "0+000", "potholes", {"status": "absent"}, by="A")
    assert not (m.out_dir / "consensus" / "c1" / "decisions.jsonl").exists()
