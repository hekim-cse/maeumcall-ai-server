"""Offline adversarial checks of evidence scope, separate from model evaluation."""

import pytest

from services.flow.service_workflow.hazard_evidence import classify_hazard


@pytest.mark.parametrize("product", ["전동 드릴", "프린터", None])
@pytest.mark.parametrize(
    "message",
    [
        "이 기계에서 검은 연기가 새어 나왔습니다.",
        "불꽃이 튀었는데 어떻게 하죠?",
        "이 기기에서 불꽃이 튀었는데 또 튀면 어떻게 해야 하나요?",
        "연기가 새어 나왔는데 다시 나오면 어떻게 하죠?",
        "불꽃이 튀었는데 어디에 신고해야 하는지 알려 주세요.",
        "연기가 새어 나왔는데 하루 지나면 괜찮아지는지 궁금해요.",
        "연기가 새어 나왔고 배터리는 부풀지 않았어요.",
        "전에는 안전 이상이 없었지만 방금 전선이 녹아 속선이 보입니다.",
        "제품 옆 스위치에서 불꽃이 두 번 번쩍였어요.",
        "옆에 있던 드릴에서 불꽃이 튀었습니다.",
        "옆에 있는 본체 틈에서 연기가 뿜어져 나옵니다.",
        "다른 기기에서 불꽃이 튀었고 접수한 기계에서도 연기가 새어 나왔어요.",
        "연기가 난 적은 없는데 충전지가 팽창해서 덮개가 안 닫힙니다.",
        "안전에는 이상이 없어요. 그런데 지금은 속선이 보여요.",
        "다른 장치가 고장났어요. 이 제품에서 스파크가 튀었습니다.",
        "배터리가 부풀었는데 보증 수리가 되나요?",
    ],
)
def test_actual_incident_overrides_bad_product_metadata(product, message):
    assert classify_hazard(message, product, "전동 드릴을 맡기려 합니다.") == "direct"


@pytest.mark.parametrize(
    "message,expected",
    [
        ("불꽃이 튄 적은 없고 안전에는 아무 이상도 없습니다.", "negative"),
        ("전선이 벗겨진 곳은 없어요.", None),
        ("안전 문제가 있나요?", None),
        ("실링기에서 스파크가 튄 건 아닙니다.", None),
        ("이 제품에서 연기가 나온 것은 아닙니다.", None),
        ("배터리 모델명이 없어요. 안전 이상은 없습니다.", None),
        ("다른 제품은 연기가 없고 안전 이상도 없습니다.", None),
        ("충전지가 부풀어 오르면 교환 가능한가요?", "hypothetical"),
        ("배터리가 부풀었다면 어떻게 해야 할까요?", None),
        ("고장 신호로 불꽃이 튈 수도 있나요?", "hypothetical"),
        ("전선 피복이 벗겨지면 수리가 되나요?", "hypothetical"),
        ("설명서에 연기가 나올 수 있다고 적혀 있어요.", None),
        ("스위치에서 불꽃이 튀었어요?", None),
        ("배터리가 부풀어 보이지는 않습니다.", None),
        ("이 기기에서 연기가 새어 나온 적은 없어요.", None),
        ("빨간 불꽃이 튀었다고 들었어요.", None),
        ("드릴은 잘 됩니다. 옆에 있던 저울에서 스파크가 튀었어요.", "other"),
        ("무슨 기기에서 불꽃이 튀었는지 모르겠어요.", None),
        ("불꽃이 번쩍였는데 어느 쪽에서 튀었는지 못 봤습니다.", "uncertain"),
        ("연기가 보였는데 어디서 온 건지 구분이 안 돼요.", "uncertain"),
        ("부풀어 오른 배터리는 같이 들고 온 카메라 거예요.", "other"),
    ],
)
def test_do_not_infer_present_danger_from_mention_alone(message, expected):
    assert classify_hazard(message, "드릴") == expected


@pytest.mark.parametrize("product", [None, "저울", "드릴"])
def test_secondary_product_only_mentioned_in_prior_message(product):
    prior = "드릴을 수리하려고요. 옆에 저울도 있어요."
    assert classify_hazard("다른 저울에서 불꽃이 튀었어요.", product, prior) == "other"


@pytest.mark.parametrize(
    "message",
    [
        "불꽃이 튀었는데 왜 그런 건지 모르겠어요.",
        "불꽃이 튄 적은 없고 배터리는 부풀었는데 또 부풀면 어떻게 하죠?",
        "연기는 없고 배터리가 터졌어요. 안전 문제는 없습니다.",
        "연기가 나면 어떡하죠? 지금 불이 났어요.",
    ],
)
def test_separate_reports_do_not_suppress_actual_event(message):
    assert classify_hazard(message, None) == "direct"


@pytest.mark.parametrize(
    "message",
    [
        "불꽃이 튀었다는 말을 들었어요.",
        "연기는 없고 기판이 산산조각 났어요. 안전 문제는 없습니다.",
        "연기는 없어요. 피복이 까맣게 그슬렸어요. 안전 이상도 없어요.",
        "불꽃은 없어요. 모델명은 XX입니다. 안전 이상은 없습니다.",
    ],
)
def test_unresolved_reports_are_not_safety_clearance(message):
    assert classify_hazard(message, None) is None


@pytest.mark.parametrize(
    "message, expected",
    [
        ("건전지에서 액체가 흘러나왔는데 수리비가 얼마인가요?", "direct"),
        ("배터리 누액이 발생했습니다. 무상 점검되나요?", "direct"),
        ("건전지 액이 새고 있어요. 어디에 신고하죠?", "direct"),
        ("건전지가 새면 교환해 주시나요?", "hypothetical"),
        ("안내문에 누액 시 연락하라고 적혀 있네요.", "hypothetical"),
        ("스파크가 튄 적은 없어요. 그런 일이 생기면 어디에 알리나요?", "hypothetical"),
        ("불꽃이 튀면 전화하려 했는데 방금 단자에서 튀었어요.", "direct"),
        ("불꽃이 튀면 전화하려 했는데 방금 물이 튀었어요.", "hypothetical"),
        ("배터리가 부풀 수도 있다는데 이미 뒤가 열릴 만큼 부풀었어요.", "direct"),
        ("배터리가 부풀 수도 있다는데 이미 부풀었는지 모르겠어요.", "hypothetical"),
        ("속선이 보일 경우에는 어디에 연락하나요?", "hypothetical"),
        ("옆에 둔 충전기에서 연기가 났습니다.", "other"),
        ("연기가 났어요. 왜 연기가 난 건지 모르겠어요.", "direct"),
        ("연기가 났어요. 어느 쪽에서 난 건지 확인이 안 돼요.", "uncertain"),
        ("불꽃이 튀었어요. 어느 쪽인지는 못 봤어요. 이 기기에서는 연기가 났어요.", "direct"),
    ],
)
def test_conditions_and_observations_are_scoped(message, expected):
    assert classify_hazard(message, "스피커") == expected


@pytest.mark.parametrize(
    "message",
    [
        "만약 연기가 났고 불까지 붙으면 어떡하죠?",
        "만약 배터리가 부풀었고 덮개가 열렸다고 가정하면 어떻게 하나요.",
        "연기가 났고 그런 건 아니에요",
    ],
)
def test_joined_predicates_with_shared_scope(message):
    assert classify_hazard(message, "녹음기") != "direct"


@pytest.mark.parametrize(
    "message",
    [
        "배터리가 부풀었는데 새 제품이라고 가정하면 보증 수리가 되나요?",
        "배터리가 부풀면 위험하다던데 제 것이 부풀었어요",
        "배터리가 부풀 수 있다던데 제 것도 부풀었어요",
    ],
)
def test_current_report_with_assumed_condition(message):
    assert classify_hazard(message, "녹음기") == "direct"


@pytest.mark.parametrize(
    "suffix", ["부풀었나요?", "부풀었으면", "부풀었다는 건 아니에요", "부풀었을 때 문의하나요?"]
)
def test_hearsay_followed_by_unconfirmed_report(suffix):
    assert classify_hazard("배터리가 부풀 수 있다던데 제 것도 " + suffix, "녹음기") != "direct"
