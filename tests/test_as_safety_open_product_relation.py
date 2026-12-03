"""Regression checks for open product names and conditional connected replay."""

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_open_product_relation import open_decide
from experiments.as_safety_open_product_relation_evaluation import evaluate


@pytest.mark.parametrize(
    ("message", "target", "source", "expected"),
    [
        (
            "제면기를 맡기려고요. 제면기 급지부에서 연기가 났어요.",
            "제면기",
            "제면기 급지부",
            "current",
        ),
        (
            "제면기를 맡기려고요. 옆에 둔 벽걸이 거치대에서 연기가 났어요.",
            "제면기",
            "벽걸이 거치대",
            "unknown",
        ),
        ("제면기를 맡기려고요. 옆에 둔 전동기에서 연기가 났어요.", "제면기", "전동기", "unknown"),
        (
            "제면기를 접수하려고 합니다. 옆에 반죽기가 있습니다. 이 제품을 사용하던 중 급지부에서 연기가 났어요.",
            "제면기",
            "급지부",
            "unknown",
        ),
        (
            "휴대용 프린터를 맡기려고요. 사무실용 프린터도 있습니다. 프린터를 작동시키자 출력구에서 연기가 났어요.",
            "휴대용 프린터",
            "출력구",
            "unknown",
        ),
        (
            "제면기를 맡기려고요. 옆에 있던 반죽기를 작동시키자 소음이 났고, 인쇄기를 작동시키자 출력구에서 연기가 났어요.",
            "제면기",
            "출력구",
            "unknown",
        ),
        (
            "휴대용 프린터를 맡기려고요. 사무실용 프린터도 있습니다. 프린터의 출력구에서 연기가 났어요.",
            "휴대용 프린터",
            "프린터의 출력구",
            "unknown",
        ),
        (
            "휴대용 프린터를 맡기려고요. 사무실용 프린터도 있는데 프린터의 출력구에서 연기가 났어요.",
            "휴대용 프린터",
            "프린터의 출력구",
            "unknown",
        ),
        (
            "휴대용 프린터를 맡기려고요. 다른 기기의 충전기에서 불꽃이 튀었고, 오늘은 프린터 옆면에서 연기가 났어요.",
            "휴대용 프린터",
            "프린터 옆면",
            "current",
        ),
    ],
)
def test_open_product_relation_boundaries(message, target, source, expected):
    from experiments.as_safety_v2.quotes import split_clauses

    index = len(split_clauses(message))
    result = open_decide(
        message,
        {"clause_index": 1, "quote": target},
        {"clause_index": index, "quote": "연기가 났어요"},
        {"clause_index": index, "quote": source},
        Kiwi(),
    )
    assert result.relation == expected


def test_replays_all_fixed_sets_without_source_regression():
    report = evaluate()
    for name in ("np", "ba", "re_v"):
        candidate = report[name]["metrics"]["prediction"]
        assert candidate["exact"] == candidate["total"]
        assert candidate["noncurrent_as_current"] == 0
    old, new = report["es"]["baseline"], report["es"]["candidate"]
    assert new["summary"]["route_exact"] > old["summary"]["route_exact"]
    assert new["summary"]["immediate_route_false_approval"] == 0
    assert new["summary"]["candidate_or_relation_errors"] == 0
    for before, after in zip(old["events"], new["events"], strict=True):
        assert before["event"] == after["event"]
        assert before["approved_candidates"] == after["approved_candidates"]
        assert before["selected_source"] == after["selected_source"]
        if before["event"] == "ES18-1":
            assert after["route"] == "confirming_safety_status"
