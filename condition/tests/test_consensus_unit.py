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


def test_a_consensus_from_before_each_pass_kept_its_value_is_named_as_such(tmp_path):
    base = tmp_path / "consensus" / "old"
    base.mkdir(parents=True)
    (base / "summary.json").write_text("{}")
    (base / "consensus.jsonl").write_text('{"section_id": "0+000", "distresses": {}}\n')
    with pytest.raises(consensus.ConsensusError, match="another name"):
        consensus.load(tmp_path, "old")


def test_a_decision_for_several_passes_uses_the_length_each_of_them_saw(tmp_path):
    m = load_manifest(h.survey(tmp_path, sections=2, usable={("back", 0): 7}))
    h.rate(tmp_path, "a", {(p, 0): {"edge_break": h.present(5, 5)} for p in ("out", "back")})
    h.rate(tmp_path, "b")
    consensus.build(m, h.METHOD, consensus.load_rules(), ["a", "b"], "c1")

    def decide(metres: float) -> dict:
        given = {"status": "present", "degree": 3, "affected_length_m": metres}
        consensus.record_decision(m.out_dir, h.METHOD, "c1", "0+000", "edge_break", given, by="A")
        return h.records(tmp_path)["0+000"]["distresses"]["edge_break"]["passes"]

    passes = decide(45.0)
    assert {p: (d["assessed_length_m"], d["extent"]) for p, d in passes.items()} == {"out": (100.0, 4), "back": (70.0, 5)}
    with pytest.raises(consensus.ConsensusError, match="back.*70"):
        decide(80.0)                    # more than the shorter pass saw
