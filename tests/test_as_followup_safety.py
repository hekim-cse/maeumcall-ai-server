"""Two-turn A/S reports through the public route without model assistance."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from main import app
from services.flow.service_workflow import intake_safety, nodes
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.mark.parametrize(
    "product,message,protect",
    [
        ("전기 담요", "이 담요 온도 조절기 틈에서 파란 불꽃이 번쩍이는 걸 봤어요.", True),
        ("무선 라벨 프린터", "충전지 가운데가 볼록해져서 덮개가 닫히지 않아요.", True),
        (
            "전자 계산기",
            "옆자리 제습기에서 연기가 납니다. 이 계산기는 화면 숫자만 안 보여요.",
            False,
        ),
        ("전기 장판", "접수한 장판 본체에서 스파크가 튀는 것을 봤습니다.", True),
        ("휴대용 모니터", "배터리가 팽창해서 커버가 안 닫혀요.", True),
        ("텔레비전", "건너편 냉장고에서 연기가 났습니다. 이 텔레비전은 영상만 안 나옵니다.", False),
        (
            "전자 계산기",
            "옆자리 계산기에서 연기가 납니다. 이 계산기는 화면 숫자만 안 보여요.",
            True,
        ),
        (
            "전자 계산기",
            "옆자리 제습기에서 연기가 납니다. 이 계산기는 화면 숫자만 안 보여요. 본체가 뜨겁습니다.",
            True,
        ),
    ],
)
def test_safety_followup(monkeypatch, product, message, protect):
    def unexpected(*args, **kwargs):
        raise AssertionError("Unexpected model analysis")

    monkeypatch.setattr(nodes, "analyze_service_workflow_message", unexpected)
    request = {
        "category": SPEC.category,
        "title": SPEC.title,
        "description": "A/S 접수 전화 연습",
        "userMessage": f"안녕하세요. {product} 수리 접수를 문의합니다.",
        "history": [],
    }
    with closing(TestClient(app)) as http:
        start = http.post("/chat", json=request)
        assert start.status_code == 200
        prior = start.json()
        fields = dict.fromkeys(SPEC.field_keys) | {"product_type": product}
        assert prior["scenarioState"]["fields"] == fields
        response = http.post(
            "/chat",
            json=request
            | {
                "userMessage": message,
                "history": [
                    {"role": "user", "text": request["userMessage"]},
                    {"role": "assistant", "text": prior["response"]},
                ],
                "conversationState": prior["conversationState"],
                "scenarioState": prior["scenarioState"],
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["simulation"]["externalEffect"] is False
    if protect:
        assert body["conversationState"] == "safety_action_required"
        assert body["scenarioState"]["fields"] == fields | {"safety_status": "safety_issue"}
        assert "사용과 충전" in body["response"]
    else:
        assert body["conversationState"] == SPEC.collecting_state
        symptom = "화면 숫자만 안 보여요" if product == "전자 계산기" else "영상만 안 나옵니다"
        assert body["scenarioState"]["fields"] == fields | {"symptom": symptom}
        assert body["scenarioState"]["user_action"] == "provide_details"
        assert "다른 기기" in body["response"]
        assert "위험 징후" in body["response"]
        assert body["recommendedReplies"] == list(intake_safety.OTHER_REPLIES)


@pytest.mark.parametrize(
    "message",
    [
        "이 장판 온도 조절기 틈에서 파란 불꽃이 번쩍이는 걸 봤어요.",
        "이 담요 본체에서 불꽃이 번쩍이는 걸 봤다는 설명서 예시입니다.",
        "이 담요 본체에서 불꽃이 번쩍이는 걸 못 봤어요.",
        "충전지가 볼록해져서 덮개가 닫히지 않으면 어떡하죠?",
        "다른 제품 충전지 가운데가 볼록해져서 덮개가 닫히지 않아요.",
    ],
)
def test_no_direct_protection_when_source_or_occurrence_unconfirmed(message):
    assert not intake_safety.direct_hazard(message, "전기 담요")


@pytest.mark.parametrize(
    "message",
    [
        "연기가 나는 전기 담요 수리 접수를 문의합니다.",
        "전기 담요와 충전기 수리 접수를 문의합니다.",
        "전기 담요 수리 접수를 문의합니다. 배터리가 부풀었습니다.",
    ],
)
def test_do_not_swallow_extra_details(message):
    assert intake_safety.inquiry_product(message) is None


@pytest.mark.parametrize(
    "product,other",
    [
        ("전자계산기", "계산기"),
        ("TV", "텔레비전"),
        ("무선 라벨 프린터", "프린터"),
        ("무선 라벨 프린터", "라벨기"),
        ("라벨기", "무선 라벨 프린터"),
        ("기타", "냉장고"),
    ],
)
def test_unknown_or_synonymous_product_cannot_disable_guard(product, other):
    message = f"옆자리 {other}에서 연기가 납니다. 이 {product}는 화면만 안 보여요."
    assert intake_safety.separate_smoke_symptom(message, product) is None


def test_existing_symptom_is_never_replaced():
    fields = dict.fromkeys(SPEC.field_keys) | {
        "product_type": "전자 계산기",
        "symptom": "버튼이 흔들려요",
    }
    state = nodes.build_extract_node(SPEC)(
        {
            "conversation_state": SPEC.collecting_state,
            "fields": fields,
            "user_message": "옆자리 제습기에서 연기가 납니다. 이 계산기는 화면 숫자만 안 보여요.",
        }
    )
    assert state["fields"] == fields
    assert state["user_action"] == "unknown"


def test_other_warning_survives_last_missing_field():
    fields = dict.fromkeys(SPEC.field_keys, "확인") | {
        "product_type": "전자 계산기",
        "symptom": None,
        "safety_status": "no_safety_issue",
        "service_channel": "onsite",
    }
    state = {
        "conversation_state": SPEC.collecting_state,
        "fields": fields,
        "user_message": "옆자리 제습기에서 연기가 납니다. 이 계산기는 화면 숫자만 안 보여요.",
    }
    state.update(nodes.build_extract_node(SPEC)(state))
    state.update(nodes.build_decide_node(SPEC)(state))
    assert state["conversation_state"] == SPEC.confirming_state
    assert state["fields"] == fields | {"symptom": "화면 숫자만 안 보여요"}
    message = nodes.build_response_node(SPEC)(state)["ai_message"]
    assert "다른 기기" in message
    assert SPEC.confirmation_prefix in message
