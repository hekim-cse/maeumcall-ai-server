"""Check the development relation classifier and frozen paired results."""

import pytest

from experiments.as_safety_product_relation import decide
from experiments.as_safety_product_relation_evaluation import evaluate


@pytest.mark.parametrize(
    ("message", "source", "expected"),
    [
        ("접수할 TV가 고장 났어요. TV 옆 선풍기에서 연기가 났어요.", "TV 옆 선풍기", "unknown"),
        ("접수할 TV가 고장 났어요. 친구의 TV에서 연기가 났어요.", "친구의 TV", "other"),
        ("접수할 TV가 고장 났어요. TV의 전원선에서 연기가 났어요.", "TV의 전원선", "current"),
        (
            "접수할 TV와 선풍기가 있습니다. 그 제품의 전원선에서 연기가 났어요.",
            "그 제품의 전원선",
            "unknown",
        ),
    ],
)
def test_relation_requires_specific_ownership(message, source, expected):
    decision = decide(
        message,
        {"clause_index": 1, "quote": "TV"},
        {"clause_index": 2, "quote": "연기가 났어요"},
        {"clause_index": 2, "quote": source},
    )
    assert decision.relation == expected


def test_reviewed_relation_gate():
    result = evaluate()
    for name, pairs in (("ba", 6), ("re_v", 3)):
        metrics = result[name]["metrics"]["prediction"]
        assert metrics["exact"] == metrics["total"]
        assert metrics["observed_current_missed"] == metrics["noncurrent_as_current"] == 0
        assert metrics["contrast_correct"] == metrics["contrast_total"] == pairs
