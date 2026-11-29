"""Keep the compound-change extension anchored to an affirmed original subject."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_compound_change import compound_change_source
from experiments.as_safety_compound_change_evaluation import NEW, evaluate
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate


@pytest.mark.parametrize(
    ("message", "event"),
    [
        ("조명 덮개가 부풀어 보였어요.", "조명 덮개가 부풀어"),
        ("조명 덮개가 부풀어 오르면 가져오겠습니다.", "조명 덮개가 부풀어"),
        ("조명 덮개가 부풀어 오르지 않았습니다.", "조명 덮개가 부풀어 오르지 않았습니다"),
        ("조명 덮개가 부풀어 오른 것 같아요.", "조명 덮개가 부풀어"),
        ("조명 덮개가 부풀어 올랐어요. 다시 확인하니 먼지였어요.", "조명 덮개가 부풀어 올랐어요"),
    ],
)
def test_truncated_or_retracted_change_is_not_approved(message, event):
    clauses = split_clauses(message)
    event = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    owner = anchor_span({"clause_index": 1, "quote": "조명 덮개"}, clauses, field="owner")
    pair = FixedPair(message, clauses, event, SourceCandidate("test", **owner))
    assert compound_change_source(pair, "observed", _kiwi()) is None


def test_frozen_ch_and_es_reproduce_without_regressions():
    result = evaluate()
    paired = result["paired"]["summary"]
    assert paired["baseline"]["missed_approval"] == 7
    assert paired[NEW]["pairs_passed"] == paired[NEW]["pairs_total"] == 12
    assert result["es"]["changed_events"] == [
        "ES03-1",
        "ES04-1",
        "ES08-1",
        "ES10-1",
        "ES12-1",
        "ES16-1",
    ]
    assert result["es"]["outcomes"][NEW] == {
        "correct_unresolved": 1,
        "exact": 10,
        "missed_available": 8,
    }
