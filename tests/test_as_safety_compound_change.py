"""Keep the compound-change extension anchored to an affirmed original subject."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_compound_change import compound_change_source
from experiments.as_safety_compound_change_evaluation import NEW, evaluate
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate


@pytest.mark.parametrize(
    ("message", "event", "approved"),
    [
        ("조명 덮개가 부풀어 보였어요.", "조명 덮개가 부풀어", False),
        ("조명 덮개가 부풀어 오르면 가져오겠습니다.", "조명 덮개가 부풀어", False),
        ("조명 덮개가 부풀어 오르지 않았습니다.", "조명 덮개가 부풀어 오르지 않았습니다", False),
        ("조명 덮개가 부풀어 있지 않았어요.", "조명 덮개가 부풀어 있지 않았어요", False),
        ("조명 덮개가 부풀어 오른 것 같아요.", "조명 덮개가 부풀어", False),
        (
            "조명 덮개가 부풀어 올랐어요. 다시 확인하니 먼지였어요.",
            "조명 덮개가 부풀어 올랐어요",
            False,
        ),
        (
            "조명 덮개가 부풀어 나사가 빠졌는데 다시 확인하니 덮개는 부풀지 않았어요.",
            "조명 덮개가 부풀어 나사가 빠졌는데",
            False,
        ),
        (
            "조명 덮개가 부풀어 나사가 빠졌는데,다시 확인하니 덮개는 부풀지 않았어요.",
            "조명 덮개가 부풀어 나사가 빠졌는데",
            False,
        ),
        (
            "조명 덮개가 부풀어 나사가 빠졌는데 수리가 가능한지는 알 수 없어요.",
            "조명 덮개가 부풀어 나사가 빠졌는데",
            True,
        ),
    ],
)
def test_change_assertion_is_decided_in_the_event_context(message, event, approved):
    clauses = split_clauses(message)
    event = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    owner = anchor_span({"clause_index": 1, "quote": "조명 덮개"}, clauses, field="owner")
    pair = FixedPair(message, clauses, event, SourceCandidate("test", **owner))
    assert (compound_change_source(pair, "observed", _kiwi()) is not None) == approved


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
