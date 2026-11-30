"""Keep asserted origins distinct from nearby observation and other incidents."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_modified_origin import modified_origin_source
from experiments.as_safety_modified_origin_evaluation import NEW, evaluate
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate


@pytest.mark.parametrize(
    ("utterance", "origin", "event"),
    [
        ("작업실에서는 불꽃이 튀었어요.", "작업실", "불꽃이 튀었어요"),
        ("베란다 배터리 앞에서는 연기가 났어요.", "베란다 배터리 앞", "연기가 났어요"),
        ("작업실에 있던 충전기에서는 연기가 보였어요.", "충전기", "연기가 보였어요"),
        ("배터리에서는 연기가 나서 그런 줄 알았어요.", "배터리", "연기가 나서"),
        ("배터리에서는 연기가 났지만, 다시 보니 먼지였어요.", "배터리", "연기가 났지만"),
        (
            "작업용 배터리에서는 연기가 났지만, 배터리에서는 연기가 나지 않았어요.",
            "작업용 배터리",
            "연기가 났지만",
        ),
        ("배터리에서는 연기가 났어요. 배터리가 아니에요.", "배터리", "연기가 났어요"),
        ("그 제품의 손잡이 안쪽에서는 연기가 났어요.", "그 제품의 손잡이 안쪽", "연기가 났어요"),
    ],
)
def test_modified_origin_abstains_without_direct_affirmative_evidence(utterance, origin, event):
    clauses = split_clauses(utterance)
    event_span = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    source_span = anchor_span({"clause_index": 1, "quote": origin}, clauses, field="origin")
    pair = FixedPair(utterance, clauses, event_span, SourceCandidate("test", **source_span))
    assert modified_origin_source(pair, "observed", _kiwi()) is None


@pytest.mark.parametrize(
    ("followup", "approved"),
    [
        ("나중에 확인해 보니 불꽃은 옆 멀티탭에서 튀었어요.", False),
        ("나중에 확인해 보니 옆 멀티탭에서 튀었어요.", False),
        ("별도로 옆 멀티탭에서 불꽃이 튀었어요.", True),
    ],
)
def test_later_origin_is_conflicting_unless_the_incident_is_explicitly_separate(followup, approved):
    origin = "접이식 의자 등받이 뒤쪽"
    event = "불꽃이 바깥으로 튀었어요"
    utterance = f"등받이를 움직이다가 {origin}에서 {event}. {followup}"
    clauses = split_clauses(utterance)
    event_span = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    source_span = anchor_span({"clause_index": 1, "quote": origin}, clauses, field="origin")
    pair = FixedPair(utterance, clauses, event_span, SourceCandidate("test", **source_span))
    assert (modified_origin_source(pair, "observed", _kiwi()) is not None) == approved


def test_frozen_or_and_es_reproduce_without_regressions():
    result = evaluate()
    paired = result["paired"]["summary"]
    assert paired["baseline"]["missed_approval"] == 8
    assert paired[NEW]["pairs_passed"] == paired[NEW]["pairs_total"] == 12
    assert result["es"]["changed_events"] == ["ES05-1", "ES07-1", "ES11-1", "ES13-1", "ES15-1"]
    assert result["es"]["outcomes"][NEW] == {
        "correct_unresolved": 1,
        "exact": 15,
        "missed_available": 3,
    }
