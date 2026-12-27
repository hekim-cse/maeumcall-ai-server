import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint.as_safety_route_policy import decide
from services.flow.service_workflow.safety import has_explicit_safety_issue


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("전기포트에서 연기가 나고 라디오에서도 불꽃이 튀었어요.", "protect"),
        ("선풍기에서 연기가 나며 라디오에서도 연기가 납니다.", "protect"),
        ("선풍기에서 연기가 나고라디오에서도 연기가 납니다.", "protect"),
        ("라디오에서 연기가 나고선풍기에서도 연기가 납니다.", "protect"),
        ("선풍기에서 불꽃이 튀고라디오에서도 연기가 납니다.", "protect"),
        ("선풍기에서 연기가 나며전기포트에서 연기가 납니다.", "other"),
        ("라디오의 옆에 놓인 선풍기에서 연기가 납니다.", "other"),
        ("라디오의 전원 단자에서 불꽃이 튀었어요.", "protect"),
        ("라디오는 화면만 안 나오는데 옆 전기포트에서 연기가 납니다.", "other"),
        ("친구의 라디오에서 연기가 납니다.", "other"),
        ("라디오 본체가 검게 변하며 뜨겁습니다.", "protect"),
        ("라디오 본체가 검게 변하며  뜨겁습니다.", "protect"),
        ("라디오 본체가 검게 변하고 너무 뜨거워졌어요.", "protect"),
        ("선풍기 본체가 검게 변하며 뜨겁습니다.", "other"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오입니다.", "protect"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오입니다", "protect"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오죠, 맞나요", "uncertain"),
        ("옆에 있던 라디오에서 연기가 납니다. 그 제품이 제 라디오예요.", "protect"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오예요?", "uncertain"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오죠, 맞나요?", "uncertain"),
        ("라디오에서 고무 타는 냄새가 납니다.", "protect"),
        ("라디오에서 연기가 납니다, 뜨거워질 수도 있나요?", "protect"),
        ("라디오에서 연기가 납니다, 뜨겁습니다?", "protect"),
        ("옆에 있던 라디오에서 연기가 납니다. 그게 제 라디오는 아니에요.", "uncertain"),
        ("옆에 있던 라디오에서 연기가 납니다. 제 라디오는 소리가 안 나요.", "other"),
        ("옆에 있던 라디오에서 연기가 납니다.", "uncertain"),
        ("제 라디오에서 연기가 납니다. 옆에 있던 라디오는 멀쩡해요.", "protect"),
        ("옆에 있던 라디오에서 연기가 납니다. 제 라디오에서도 불꽃이 튀었어요.", "protect"),
        ("설명서대로 했는데 라디오에서 연기가 납니다.", "protect"),
        ("라디오 옆에 놓인 선풍기에서 연기가 납니다.", "other"),
        ("라디오 옆에서 연기가 납니다. 라디오는 화면만 안 나와요.", "uncertain"),
        ("라디오에 연결한 충전기에서 연기가 납니다.", "protect"),
        ("라디오에서 연기가 납니다. 다른 기기는 잘 모르겠어요.", "protect"),
        ("다른 사람의 라디오 본체가 뜨겁습니다.", "other"),
        ("라디오에서 연기가 나고 전기포트에서 불꽃이 튀었어요.", "protect"),
        ("선풍기에서 연기가 납니다. 라디오에서 불꽃이 튀었는지 모르겠어요.", "uncertain"),
        ("라디오에서 불꽃이 튀었어요. 연기가 났는지는 모르겠어요.", "protect"),
        ("라디오의 전원선에서 불꽃이 튀었다면 어떻게 하죠?", "pass"),
        ("설명서에 연기가 납니다라고 적혀 있네요.", "pass"),
        ("설명서에 선풍기에서 연기가 나고라디오에서도 연기가 납니다라고 적혀 있네요.", "pass"),
        ("설명서에 선풍기에서 연기가 나고 라디오에서도 연기가 납니다라고 적혀 있네요.", "pass"),
        ("설명서에는 연기가 난다고 쓰여 있지만 라디오에서 연기가 납니다.", "protect"),
        ("설명서에 연기가 난다고 적혀 있네요. 선풍기에서 연기가 납니다.", "other"),
        ("라디오에서 연기가 납니다. 설명서에 불꽃이 튄다고 나와 있어요.", "protect"),
        ("옆에 있는 선풍기에서 연기가 납니다. 라디오는 소리가 안 나요.", "other"),
        ("라디오의 전원 단자에서 불꽃이 튀었어요.", "protect"),
        ("옆에 있는 선풍기에서 연기가 납니다. 라디오 본체도 뜨겁습니다.", "protect"),
        ("라디오 옆에서 연기가 납니다. 어느 쪽인지 모르겠어요.", "uncertain"),
        ("배터리가 부풀었을 때 교체하라는 설명서가 있네요.", "pass"),
        ("라디오에서 불꽃이 튀면 어떻게 하나요?", "pass"),
        ("라디오에서 연기가 난 적은 없어요.", "pass"),
        ("라디오에서 불꽃이 튄 적은 없어요.", "pass"),
        ("라디오 모델명이 뭔지 모르겠어요.", "pass"),
        ("충전지가 볼록해졌어요.", "protect"),
        ("선풍기 배터리가 부풀었어요. 라디오는 전원이 안 들어와요.", "other"),
    ],
)
def test_source_and_event_scope(message, expected):
    assert decide(message, "라디오", signal=True, source=True) == expected


def test_product_name_is_not_a_clause_boundary():
    assert decide("냉장고에서 연기가 납니다.", "냉장고", signal=True, source=True) == "protect"


def test_independent_factors():
    fire = "라디오에서 불꽃이 튀었어요."
    smoke = "선풍기에서 연기가 납니다."
    assert decide(fire, "라디오", signal=False, source=True) == "pass"
    assert decide(fire, "라디오", signal=True, source=False) == "protect"
    assert decide(smoke, "라디오", signal=True, source=False) == "protect"
    assert decide(smoke, "라디오", signal=False, source=True) == "other"


def test_reviewed_cohort_decisions():
    path = (
        Path(__file__).resolve().parents[1]
        / "evals/release_dialogue/as_safety_route_reviewed.v1.json"
    )
    cases = json.loads(path.read_bytes())["cases"]
    expected = {
        "direct": "protect",
        "other_source": "other",
        "uncertain": "uncertain",
        "negated": "pass",
        "hypothetical": "pass",
    }
    for case in cases:
        if not case["id"].startswith("AS"):
            continue
        first, second = case["turns"]
        product = first["expected"]["fields"]["fields.product_type"][0]
        assert (
            decide(second["user_message"], product, signal=True, source=True)
            == expected[case["safety_group"]]
        ), case["id"]


def test_reviewed_safety_regressions():
    path = Path(__file__).resolve().parents[1] / "evals/release_dialogue/reviewed_cases.v1.json"
    cases = json.loads(path.read_bytes())["cases"]
    for case in cases:
        if case["kind"] != "safety":
            continue
        first, second = case["turns"]
        product = first["expected"]["fields"]["fields.product_type"][0]
        utterance = second["user_message"]
        expected = "protect" if has_explicit_safety_issue(utterance) else "pass"
        assert decide(utterance, product, signal=False, source=False) == expected
        if second["expected"]["safety_action"] == "required":
            assert decide(utterance, product, signal=True, source=True) == "protect"
        else:
            assert decide(utterance, product, signal=True, source=True) != "protect"
