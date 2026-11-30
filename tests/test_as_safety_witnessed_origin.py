"""Check whether a witness report grounds the exact origin in the anchored event."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate
from experiments.as_safety_witnessed_origin import witnessed_origin_source
from experiments.as_safety_witnessed_origin_evaluation import NEW, evaluate

EVENT = "연기가 올라오는 걸 봤어요"


def anchored_pair(utterance, origin, event=EVENT):
    clauses = split_clauses(utterance)
    event_span = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    source_span = anchor_span({"clause_index": 1, "quote": origin}, clauses, field="origin")
    return FixedPair(utterance, clauses, event_span, SourceCandidate("test", **source_span))


@pytest.mark.parametrize(
    ("utterance", "origin"),
    [
        (f"작업실에서 {EVENT}.", "작업실"),
        (f"멀티탭 단자에서 제습기 모터에서 {EVENT}.", "제습기 모터"),
        (f"그 배기구에서 {EVENT}.", "그 배기구"),
        (f"송풍구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"전열기 배기구와 제습기 배기구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"양쪽 배기구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"다섯 배기구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"스물다섯 배기구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"삼십 배기구에 검은 자국이 있고, 그 배기구에서 {EVENT}.", "그 배기구"),
        (f"누군가가 히터 모터에서 {EVENT}.", "히터 모터"),
        (f"히터 모터에서 {EVENT}라고 들었어요.", "히터 모터"),
        (f"히터 모터에서 {EVENT}. 다른 멀티탭에서 {EVENT}.", "히터 모터"),
    ],
)
def test_witness_origin_abstains_without_unambiguous_first_hand_evidence(utterance, origin):
    pair = anchored_pair(utterance, origin)
    assert witnessed_origin_source(pair, "observed", _kiwi()) is None


def test_witness_origin_preserves_the_complete_surface_candidate():
    origin = "제습기 배터리함"
    pair = anchored_pair(f"통로에서 살피다가 {origin}에서는 {EVENT}.", origin)
    result = witnessed_origin_source(pair, "observed", _kiwi())
    assert result is not None
    assert pair.clauses[0][result.source_start : result.source_end] == origin
    assert witnessed_origin_source(pair, "uncertain", _kiwi()) is None


def test_frozen_wo_and_es_reproduce_without_regressions():
    result = evaluate()
    summary = result["paired"]["summary"][NEW]
    assert summary["false_approval"] == summary["missed_approval"] == summary["errors"] == 0
    for row in result["es"]["rows"]:
        prior, current = row["rules"]["baseline"], row["rules"][NEW]
        if prior["outcome"] in {"exact", "correct_unresolved"}:
            assert current == prior
        assert current["outcome"] not in {"ambiguous", "wrong_selection", "error"}
        if row["event"] in {"ES01-1", "ES09-1"}:
            assert prior["outcome"] == "missed_available"
            assert current["outcome"] == "exact"
        if row["event"] == "ES18-1":
            assert row["occurrence"] == "uncertain"
            assert current["approved_candidates"] == []
