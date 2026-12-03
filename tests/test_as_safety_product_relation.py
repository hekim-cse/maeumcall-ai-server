"""Check the development relation classifier and frozen paired results."""

import pytest

from experiments.as_safety_product_relation import decide
from experiments.as_safety_product_relation_evaluation import evaluate
from experiments.as_safety_v2.json_contract import ValidationError


@pytest.mark.parametrize(
    ("message", "source", "expected"),
    [
        ("접수할 TV가 고장 났어요. TV 옆 선풍기에서 연기가 났어요.", "TV 옆 선풍기", "unknown"),
        ("제 TV가 고장 나서 접수해요. 친구의 TV에서 연기가 났어요.", "친구의 TV", "other"),
        ("친구의 TV가 고장 나서 접수해요. 친구의 TV에서 연기가 났어요.", "친구의 TV", "current"),
        ("접수할 TV가 고장 났어요. TV의 전원선에서 연기가 났어요.", "TV의 전원선", "current"),
        (
            "접수할 TV와 선풍기가 있습니다. 그 제품의 전원선에서 연기가 났어요.",
            "그 제품의 전원선",
            "unknown",
        ),
        (
            "선풍기와 TV가 있습니다. 그 제품의 전원선에서 연기가 났어요.",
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


def test_operation_uses_the_actor_adjacent_to_the_source():
    message = "접수할 믹서기를 작동시키자 소음이 났고 토스터를 작동시키자 손잡이에서 연기가 났어요."
    result = decide(
        message,
        {"clause_index": 1, "quote": "믹서기"},
        {"clause_index": 1, "quote": "연기가 났어요"},
        {"clause_index": 1, "quote": "손잡이"},
    )
    assert result.relation == "other"


@pytest.mark.parametrize(
    "target",
    [{"clause_index": 1, "quote": "TV", "extra": 1}, {"clause_index": 1, "quote": " "}],
)
def test_invalid_anchor_is_rejected(target):
    with pytest.raises(ValidationError):
        decide("TV에서 연기가 났어요.", target, None, None)


def test_missing_anchor_is_unknown():
    result = decide("TV에서 연기가 났어요.", None, None, None)
    assert (result.relation, result.reason) == ("unknown", "missing_anchor")
