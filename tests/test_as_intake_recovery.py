"""Exercise the public A/S route with synthetic completions and real state validation."""

import json
from contextlib import closing
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from main import app
from services.flow.service_workflow import structured
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.fixture
def client():
    # Do not start the lifespan model warmup in offline tests.
    with closing(TestClient(app)) as http:
        yield http


@pytest.fixture
def model(monkeypatch):
    completion = Mock(side_effect=AssertionError("unexpected model call"))
    monkeypatch.setattr(structured, "complete_hf_json", completion)
    return completion


def _output(action="provide_details", **fields):
    return json.dumps(
        {
            "intent": SPEC.intent,
            "fields": dict.fromkeys(SPEC.field_keys) | fields,
            "user_action": action,
            "change_field": None,
        },
        ensure_ascii=False,
    )


def _request(text):
    return {
        "category": SPEC.category,
        "title": SPEC.title,
        "description": "A/S 접수 전화 연습",
        "userMessage": text,
        "history": [],
    }


def _chat(client, payload, state):
    response = client.post("/chat", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["conversationState"] == body["scenarioState"]["conversation_state"] == state
    assert body["simulation"]["externalEffect"] is False
    return body


@pytest.mark.parametrize(
    "message,prediction,expected",
    [
        (
            "제습기 수리 부탁드립니다. 토요일 오전에 출장 수리를 원해요.",
            dict(
                product_type="전자 제품",
                model_name="제습기",
                symptom="발열",
                occurred_at="오늘",
                safety_status="safety_issue",
                service_channel="onsite",
                preferred_schedule="토요일 오전",
            ),
            dict(product_type="제습기", service_channel="onsite", preferred_schedule="토요일 오전"),
        ),
        (
            "토요일 오전에 출장 수리를 원해요.",
            {},
            dict(service_channel="onsite", preferred_schedule="토요일 오전"),
        ),
        (
            "화요일 오전에 서비스센터 방문으로 접수해 주세요.",
            dict(
                product_type="화요일 오전에 서비스센터 방문으로",
                service_channel="visit",
                preferred_schedule="화요일 오전",
            ),
            dict(service_channel="visit", preferred_schedule="화요일 오전"),
        ),
        (
            "디지털 도어록 수리 맡길게요. 상담원 검토를 요청해요.",
            dict(product_type="디지털 도어록"),
            dict(product_type="디지털 도어록", service_channel="agent_review"),
        ),
        (
            "디지털 도어록 수리 맡길게요. 상담원 검토를 요청해도 되나요?",
            dict(product_type="디지털 도어록", service_channel="agent_review"),
            dict(product_type="디지털 도어록"),
        ),
        (
            "기사님 방문을 원해요. 날짜는 나중에 말씀드릴게요.",
            {},
            dict(service_channel="onsite"),
        ),
        (
            "무선 청소기 수리 접수할게요. 상담원 검토를 요청해요. "
            "아, 검토 요청만 철회하고 목요일 오전에 센터 방문을 원해요.",
            dict(service_channel="agent_review"),
            dict(
                product_type="무선 청소기",
                service_channel="visit",
                preferred_schedule="목요일 오전",
            ),
        ),
    ],
)
def test_first_turn_updates_only_grounded_fields(client, model, message, prediction, expected):
    model.side_effect = [_output(**prediction)]
    body = _chat(client, _request(message), SPEC.collecting_state)
    model.assert_called_once()
    state = body["scenarioState"]
    assert state["user_action"] == "provide_details"
    assert state["fields"] == dict.fromkeys(SPEC.field_keys) | expected
    assert state["missing_fields"] == [k for k in SPEC.field_keys if k not in expected]


@pytest.mark.parametrize(
    "message",
    [
        "무선 다리미 수리 맡길게요. 이 다리미의 충전대에서 불꽃이 튀었어요.",
        "전기 오븐 수리 맡길게요. 상담원 검토를 요청해요. 오븐 안에서 불길이 치솟아요.",
        "스마트 모니터 수리 접수할게요. 월요일 오후에 출장 수리를 원해요. 방금 모니터 뒤에서 불이 붙었어요.",
        "제습기 수리 부탁드립니다. 토요일 오전에 출장 수리를 원해요. 본체에서 연기가 납니다.",
    ],
)
def test_real_hazard_bypasses_model_before_recovery(client, model, message):
    body = _chat(client, _request(message), "safety_action_required")
    model.assert_not_called()
    assert "즉시 중지" in body["response"]
    assert body["scenarioState"]["fields"]["safety_status"] == "safety_issue"


def test_control_action_is_not_reinterpreted_as_appointment(client, model):
    model.side_effect = [_output("cancel_workflow")]
    body = _chat(
        client, _request("토요일 오전에 출장 수리를 원해요. 접수는 취소합니다."), "cancelled"
    )
    assert body["scenarioState"]["fields"] == dict.fromkeys(SPEC.field_keys)


@pytest.mark.parametrize(
    "message",
    [
        "다음 주 목요일 오후에 출장 수리도 가능한지만 알려 주세요.",
        "화요일 오전에 서비스센터 방문을 할지는 아직 못 정했어요.",
    ],
)
def test_inquiry_without_new_evidence_stays_empty(client, model, message):
    model.side_effect = [_output()]
    body = _chat(client, _request(message), SPEC.collecting_state)
    model.assert_called_once()
    assert body["scenarioState"]["user_action"] == "unknown"
    assert body["scenarioState"]["fields"] == dict.fromkeys(SPEC.field_keys)


def test_unparsed_hazard_report_is_not_stripped(client, model):
    model.side_effect = [_output(safety_status="safety_issue")]
    body = _chat(
        client,
        _request("제습기 수리 부탁드립니다. 토요일 오전에 출장 수리를 원해요. 플러그가 녹았어요."),
        "safety_action_required",
    )
    assert "즉시 중지" in body["response"]


def test_followup_does_not_reuse_first_turn_repair(client, model):
    first = _request("제습기 수리 부탁드립니다.")
    model.side_effect = [_output(product_type="제습기"), _output(), _output("unknown")]
    previous = _chat(client, first, SPEC.collecting_state)
    followup = _request("토요일 오전에 출장 수리를 원해요.")
    followup.update(
        scenarioState=previous["scenarioState"],
        conversationState=previous["conversationState"],
        history=[
            {"role": "user", "text": first["userMessage"]},
            {"role": "assistant", "text": previous["response"]},
        ],
    )
    body = _chat(client, followup, SPEC.collecting_state)
    assert model.call_count == 3
    assert body["scenarioState"]["user_action"] == "unknown"
    assert body["scenarioState"]["fields"] == previous["scenarioState"]["fields"]


def test_malformed_envelope_still_requires_retry(client, model):
    bad = json.loads(_output())
    bad["fields"]["extra"] = "unexpected"
    model.side_effect = [json.dumps(bad)] * 2
    response = client.post("/chat", json=_request("토요일 오전에 출장 수리를 원해요."))
    assert response.status_code == 502
    assert model.call_count == 2


@pytest.mark.parametrize(
    "safety,expected",
    [
        ("안전 이상은 없어요.", "no_safety_issue"),
        ("안전 이상은 아직 확인하지 못했어요.", None),
        ("", None),
    ],
)
def test_complete_fault_report_keeps_only_explicit_safety(client, model, safety, expected):
    model.side_effect = [_output(product_type="전자 제품", service_channel="agent_review")]
    text = f"전자 저울 수리 접수할게요. 모델명은 JS-21입니다. 이틀 전부터 표시창이 깜빡여요. {safety} 상담원 검토를 요청해요."
    fields = _chat(client, _request(text), SPEC.collecting_state)["scenarioState"]["fields"]
    assert fields == dict(
        product_type="전자 저울",
        model_name="JS-21",
        symptom="표시창이 깜빡여요",
        occurred_at="이틀 전부터",
        safety_status=expected,
        service_channel="agent_review",
        preferred_schedule=None,
    )


def test_mixed_fault_report_never_clears_positive_risk(client, model):
    model.side_effect = [_output(safety_status="safety_issue")]
    text = "전자 저울 수리 접수할게요. 모델명은 JS-21입니다. 이틀 전부터 표시창이 깜빡여요. 안전 이상은 없어요. 상담원 검토를 요청해요."
    _chat(client, _request(text), "safety_action_required")


@pytest.mark.parametrize(
    "text",
    [
        "보증 기간 연장 문의입니다. 상담원 검토를 요청해요.",
        "환불하려고요. 상담원 검토를 요청해요.",
        "이거 수리 접수할게요. 모델명은 RT-53입니다. 오늘부터 버튼이 안 돼요. 안전 이상은 없어요. 월요일 오전에 센터 방문을 원해요.",
        "건조기 수리 접수할게요. 모델명은 RT-53입니다. 내일부터 버튼이 안 돼요. 안전 이상은 없어요. 월요일 오전에 센터 방문을 원해요.",
        "건조기 수리 접수할게요. 모델명은 RT-53입니다. 오늘부터 방문 예약이 안 돼요. 안전 이상은 없어요. 월요일 오전에 센터 방문을 원해요.",
    ],
)
def test_ambiguous_report_cannot_trigger_repair(text):
    from services.flow.service_workflow.intake_recovery import recover_first_turn

    raw = json.loads(_output())
    assert recover_first_turn(raw, text, SPEC.field_keys) == raw


def test_fire_in_another_product_is_not_bound_to_intake():
    from services.flow.service_workflow.intake_recovery import explicit_fire

    assert not explicit_fire(
        "건조기 수리 맡길게요. 예전에 쓰던 다른 제품 설명입니다. 건조기 뒤에서 불이 붙었어요."
    )


@pytest.mark.parametrize(
    "text",
    [
        "가정용 건조기 수리 맡길게요. 가정용 건조기 뒤에서 불이 붙었어요.",
        "가정용건조기 수리 맡길게요. 건조기 뒤에서 불이 붙었어요.",
    ],
)
def test_household_appliance_fire(client, model, text):
    _chat(client, _request(text), "safety_action_required")
    model.assert_not_called()


def test_burning_fault_blocks_negative_recovery():
    from services.flow.service_workflow.intake_recovery import recover_first_turn

    text = "건조기 수리 접수할게요. 모델명은 RT-53입니다. 오늘부터 본체가 타서 안 돼요. 안전 이상은 없어요. 월요일 오전에 센터 방문을 원해요."
    raw = json.loads(_output())
    assert recover_first_turn(raw, text, SPEC.field_keys) == raw


@pytest.mark.parametrize(
    "channel,valid", [("   ", True), (" onsite ", True), (" invalid ", False), (False, False)]
)
def test_intake_whitespace(channel, valid):
    from services.flow.service_workflow.intake_recovery import recover_first_turn

    raw = json.loads(_output(**dict.fromkeys(SPEC.field_keys, "   ")))
    raw["change_field"] = "  "
    raw["fields"]["service_channel"] = channel
    result = recover_first_turn(raw, "토요일 오전에 출장 수리를 원해요.", SPEC.field_keys)
    if valid:
        assert result["fields"]["service_channel"] == "onsite"
    else:
        assert result == raw
