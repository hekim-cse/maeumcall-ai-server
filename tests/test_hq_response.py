"""Offline regression coverage for A/S conditional guidance and state preservation."""

import pytest

from services.flow.service_workflow import intake_safety, nodes
from services.flow.service_workflow.contracts import validate_service_workflow_state
from services.flow.support.contracts import (
    SERVICE_REQUEST_SPEC as SPEC,
)
from services.flow.support.contracts import (
    SUPPORT_SERVICE_REQUEST_CONTRACT,
)


@pytest.fixture(autouse=True)
def no_generation(monkeypatch):
    monkeypatch.setattr(
        nodes,
        "analyze_service_workflow_message",
        lambda *a, **kw: pytest.fail("unexpected model call"),
    )


def invoke(text, product="전기 면도기", **state):
    result = SUPPORT_SERVICE_REQUEST_CONTRACT.graph.invoke(
        {
            "conversation_state": SPEC.collecting_state,
            "user_message": text,
            "intent": SPEC.intent,
            "fields": dict.fromkeys(SPEC.field_keys) | {"product_type": product},
            "workflow_status": "in_progress",
            **state,
        }
    )
    validate_service_workflow_state(SPEC, result)
    return result


@pytest.mark.parametrize(
    ("product", "request_text"),
    [
        ("필름 스캐너", "를 수리받고 싶어요."),
        ("전동 블라인드", " 점검 신청하려고요."),
        ("휴대용 라벨기", " 수리 접수할게요."),
        ("재단기", " 수리를 신청합니다."),
        ("휴대용 녹음기", "를 점검받으려고요."),
        ("사진 인화기", "를 수리하고 싶습니다."),
    ],
)
def test_bare_intake_preserves_product(product, request_text):
    result = invoke(product + request_text, None, conversation_state="greeting")
    assert result["fields"] == dict.fromkeys(SPEC.field_keys) | {"product_type": product}


@pytest.mark.parametrize(
    ("message", "required"),
    [
        (
            "설명서에 연기가 나오면 신고하라고 적혀 있던데 이 번호로 전화하나요?",
            ("직접 신고", "대신할 수 없", "서비스센터"),
        ),
        ("스위치에서 스파크가 튈 경우 출장비가 면제될까요?", ("보증", "출장비", "확인")),
        ("오래 두면 배터리가 부풀 수도 있나요?", ("부풀 수 있", "모든 제품")),
        ("전선 피복이 벗겨지면 줄만 교체할 수 있나요?", ("호환 부품", "본체 입고", "확인")),
        ("설명서에는 배터리가 새면 어디에 문의하라고 되어 있나요?", ("제조사", "누액", "점검")),
    ],
)
def test_guidance_before_normal_intake(message, required):
    result = invoke(message)
    assert result["conversation_state"] == SPEC.collecting_state
    assert result["fields"] == dict.fromkeys(SPEC.field_keys) | {"product_type": "전기 면도기"}
    model = next(field for field in SPEC.fields if field.key == "model_name")
    assert result["ai_message"].endswith(model.question)
    assert all(word in result["ai_message"].removesuffix(model.question) for word in required)
    assert result["recommended_replies"] == list(model.replies)


@pytest.mark.parametrize("symptom", ["측정 버튼만 안 눌려요", "녹음 버튼이 안 눌려요"])
def test_preserve_real_symptom_only(symptom):
    result = invoke(f"{symptom}. 건전지가 새면 여기서도 점검받을 수 있나요?")
    assert result["fields"]["symptom"] == symptom
    assert result["fields"]["safety_status"] is None
    assert "누액" in result["ai_message"]


def test_secondary_question_preserves_followup():
    result = invoke(
        "옆에 둔 토스터에서 연기가 났어요. 면도기에도 이런 일이 생기면 어디로 연락하죠?"
    )
    assert result["fields"]["safety_status"] is None
    assert "직접 신고" in result["ai_message"]
    assert "다른 기기" in result["ai_message"]
    assert result["recommended_replies"] == list(intake_safety.OTHER_REPLIES)
    reply = invoke(result["recommended_replies"][1], last_ai_message=result["ai_message"])
    assert reply["fields"]["safety_status"] == "no_safety_issue"


@pytest.mark.parametrize(
    "message",
    [
        "옆에 둔 면도기에서 연기가 났어요. 면도기에도 이런 일이 생기면 어디로 연락하죠?",
        "옆에 둔 토스터에서 연기가 났어요. 면도기에서도 연기가 났어요. 불이 나면 어디로 연락하죠?",
        "면도기에서 연기가 나는데 출장비가 궁금해요.",
        "다른 프린터에서 연기가 났어요. 내 제품이 뜨거워요, 고장나면 어디에 문의하나요?",
        "다른 프린터에서 연기가 났어요. 면도기에도 본체가 뜨거워요, 불이 나면 어디에 문의하나요?",
    ],
)
def test_direct_protection_over_question(message):
    result = invoke(message)
    assert result["fields"]["safety_status"] == "safety_issue"
    assert "즉시 중지" in result["ai_message"]
    assert "출장비" not in result["ai_message"]


@pytest.mark.parametrize("verb", ["수리하는지", "점검받을지", "문의해야 할지"])
def test_unknown_repair_location_keeps_protection(verb):
    result = invoke(f"이 기기에서 불꽃이 튀었어요, 어디서 {verb} 모르겠어요. 어디에 문의하죠?")
    assert result["fields"]["safety_status"] == "safety_issue"


def test_real_fault_in_cost_question_keeps_extraction(monkeypatch):
    def analyze(spec, **kwargs):
        assert "녹음 버튼" in kwargs["user_message"]
        return {
            "fields": {"symptom": "녹음 버튼이 안 눌려요"},
            "user_action": "provide_details",
            "change_field": None,
        }

    monkeypatch.setattr(nodes, "analyze_service_workflow_message", analyze)
    result = invoke(
        "배터리가 오래되면 부풀 수 있다는 얘기를 들었어요. 지금 녹음 버튼이 안 눌려서 점검비가 궁금해요.",
        "휴대용 녹음기",
    )
    assert result["fields"]["symptom"] == "녹음 버튼이 안 눌려요"


@pytest.mark.parametrize("verb", ["새면", "샜으면", "흘러나왔으면"])
def test_conditional_leak_is_not_observed(verb):
    result = invoke(f"만약 건전지에서 액이 {verb} 어떻게 하죠.")
    assert result["fields"]["safety_status"] is None
    assert "누액" in result["ai_message"]
    assert invoke("건전지에서 액이 샜어요.")["fields"]["safety_status"] == "safety_issue"


def test_secondary_fees_not_overridden_by_report():
    result = invoke(
        "다른 프린터에서 불꽃이 튀어 신고했어요. 면도기에도 이런 일이 생기면 출장비가 면제되나요?"
    )
    assert "출장비" in result["ai_message"]
    assert "다른 기기" in result["ai_message"]


@pytest.mark.parametrize("report", ["배터리가 부풀었고", "건전지에서 액이 샜고", "불꽃이 튀었고"])
def test_following_hypothesis_does_not_erase_observed_hazard(report):
    result = invoke(f"{report} 이런 일이 생겼으면 어디로 문의하나요.")
    assert result["fields"]["safety_status"] == "safety_issue"
