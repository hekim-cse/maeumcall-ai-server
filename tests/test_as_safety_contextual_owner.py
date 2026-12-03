"""Guard contextual ownership and the connected ES replay."""

import pytest
from kiwipiepy import Kiwi

from experiments.as_safety_contextual_owner import contextual_decide
from experiments.as_safety_contextual_owner_evaluation import evaluate
from experiments.as_safety_v2.json_contract import ValidationError


@pytest.mark.parametrize(
    ("message", "target", "source"),
    [
        (
            "전자사전과 단말기를 같이 가지고 있어요. 뒷면 배터리 덮개에서 연기가 났어요.",
            "전자사전",
            "뒷면 배터리 덮개",
        ),
        (
            "전자사전이 자꾸 꺼져서 수리받으려고 합니다. 뒷면 배터리 덮개에서 연기가 났어요. 알고 보니 옆의 단말기 덮개였어요.",
            "전자사전",
            "뒷면 배터리 덮개",
        ),
        (
            "전자사전이 자꾸 꺼져서 수리받으려고 합니다. 뒷면 배터리 덮개에서 연기가 났어요. 알고 보니 옆의 단말기 부품이었어요.",
            "전자사전",
            "뒷면 배터리 덮개",
        ),
        (
            "전동 공구의 작동이 멈춰서 접수하려고요. 선반에 같이 보관하던 전동 드릴 배터리에서 연기가 났어요.",
            "전동 공구",
            "전동 드릴 배터리",
        ),
        (
            "전자사전이 자꾸 꺼져서 수리받으려고 합니다. 뒷면 배터리 덮개에서 연기가 났어요, 알고 보니 옆의 단말기 덮개였어요.",
            "전자사전",
            "뒷면 배터리 덮개",
        ),
        (
            "전자사전이 자꾸 꺼져서 수리받으려고 합니다. 뒷면 배터리 덮개에서 연기가 났어요, 그건 옆의 단말기의 덮개였어요.",
            "전자사전",
            "뒷면 배터리 덮개",
        ),
        (
            "전동 안마 의자를 맡기려고 합니다. 옆에 둔 의자를 움직일 때 등받이 뒤에서 연기가 났어요.",
            "전동 안마 의자",
            "등받이 뒤",
        ),
        (
            "무선 마이크가 꺼져서 맡기려고요. 옆에 둔 무선 충전대에서 연기가 났어요.",
            "무선 마이크",
            "무선 충전대",
        ),
        (
            "인화기를 맡기려고요. 옆에 둔 휴대용 인화기 전용 충전기에서 연기가 났어요.",
            "인화기",
            "휴대용 인화기 전용 충전기",
        ),
    ],
)
def test_ambiguous_owner_does_not_gain_a_new_affiliation(message, target, source):
    result = contextual_decide(
        message,
        {"clause_index": 1, "quote": target},
        {"clause_index": 2, "quote": "연기가 났어요"},
        {"clause_index": 2, "quote": source},
        Kiwi(),
    )
    assert result.relation == "unknown"


def test_contextual_owner_replay_preserves_existing_source_and_route_guards():
    report = evaluate()
    for name in ("co", "np", "ba", "re_v"):
        metrics = report[name]["metrics"]["prediction"]
        assert metrics["exact"] == metrics["total"]
        assert metrics["noncurrent_as_current"] == 0
    old, new = report["es"]["baseline"], report["es"]["candidate"]
    assert new["summary"]["immediate_route_missed"] == 0
    assert new["summary"]["immediate_route_false_approval"] == 0
    assert new["summary"]["candidate_or_relation_errors"] == 0
    for before, after in zip(old["events"], new["events"], strict=True):
        assert before["approved_candidates"] == after["approved_candidates"]
        assert before["selected_source"] == after["selected_source"]
        if after["event"] in {"ES14-1", "ES18-1"}:
            assert after["relation"] == "unknown"
            assert after["route"] == "confirming_safety_status"


@pytest.mark.parametrize("later", ["화면도 금이 갔네요", "화면 덮개도 금이 갔네요"])
def test_unrelated_later_symptom_does_not_retract_ownership(later):
    result = contextual_decide(
        f"전자사전이 자꾸 꺼져서 수리받으려고 합니다. 뒷면 배터리 덮개에서 연기가 났어요. 다시 보니 {later}.",
        {"clause_index": 1, "quote": "전자사전"},
        {"clause_index": 2, "quote": "연기가 났어요"},
        {"clause_index": 2, "quote": "뒷면 배터리 덮개"},
        Kiwi(),
    )
    assert result.relation == "current"


@pytest.mark.parametrize(
    "source",
    [{"clause_index": 2, "quote": "덮개", "extra": 1}, {"clause_index": 2, "quote": " "}],
)
def test_contextual_owner_rejects_invalid_source_anchor(source):
    with pytest.raises(ValidationError):
        contextual_decide(
            "전자사전을 수리할게요. 덮개에서 연기가 났어요.",
            {"clause_index": 1, "quote": "전자사전"},
            {"clause_index": 2, "quote": "연기가 났어요"},
            source,
            Kiwi(),
        )
