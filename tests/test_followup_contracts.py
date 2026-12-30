import pytest

from services.flow.cityhall.contracts import (
    BULKY_WASTE_SPEC,
    PASSPORT_SPEC,
    RESIDENT_CERTIFICATE_SPEC,
)
from services.flow.delivery.contracts import (
    DELIVERY_DELAY_SPEC,
    ORDER_CHANGE_SPEC,
    REFUND_REDELIVERY_SPEC,
)
from services.flow.service_workflow.collection_clauses import grounded_delta
from services.flow.service_workflow.structured import (
    _validate_analysis,
    analyze_service_workflow_message,
)
from services.flow.support.contracts import (
    NETWORK_CALL_SPEC,
    PLAN_CONTRACT_SPEC,
    SERVICE_REQUEST_SPEC,
)


@pytest.mark.parametrize(
    "spec",
    [
        BULKY_WASTE_SPEC,
        PASSPORT_SPEC,
        RESIDENT_CERTIFICATE_SPEC,
        DELIVERY_DELAY_SPEC,
        ORDER_CHANGE_SPEC,
        REFUND_REDELIVERY_SPEC,
        NETWORK_CALL_SPEC,
        PLAN_CONTRACT_SPEC,
        SERVICE_REQUEST_SPEC,
    ],
)
def test_commands_are_bound_to_state(spec):
    def analyze(stage, text):
        return analyze_service_workflow_message(
            spec,
            conversation_state=stage,
            current_fields=dict.fromkeys(spec.field_keys),
            user_message=text,
        )

    for stage, phrase, action in [
        (spec.confirming_state, "네, 안내해 주신 정보가 맞아요.", "confirm_details"),
        (spec.ready_state, "모의 접수를 진행해 주세요!", "complete_simulation"),
        (spec.completed_state, "이제 상담을 마칠게요.", "go_closing"),
        ("closing", "이만 통화를 끊겠습니다.", "end_call"),
    ]:
        result = analyze(stage, phrase)
        assert result["user_action"] == action
        assert result["fields"] == dict.fromkeys(spec.field_keys)
        assert analyze(spec.collecting_state, phrase)["user_action"] == "unknown"


@pytest.mark.parametrize(
    "spec,text,expected",
    [
        (
            DELIVERY_DELAY_SPEC,
            "왜 늦는지 알려 주세요. 기다릴게요.",
            dict(inquiry_goal="delay_reason", delay_resolution="wait"),
        ),
        (
            ORDER_CHANGE_SPEC,
            "카레의 맵기를 중간맛으로 변경해 주세요.",
            dict(change_type="menu_option", requested_change="카레의 맵기를 중간맛으로 변경"),
        ),
        (
            REFUND_REDELIVERY_SPEC,
            "김밥이 누락됐어요. 사진을 가지고 있습니다.",
            dict(
                issue_type="missing_item",
                issue_detail="김밥이 누락됐어요",
                evidence_status="available",
            ),
        ),
        (PASSPORT_SPEC, "여권을 재발급받고 싶어요.", dict(application_type="reissue")),
        (
            RESIDENT_CERTIFICATE_SPEC,
            "무인발급기를 사용하려고 합니다. 뭘 준비해야 할까요?",
            dict(issuance_channel="kiosk", inquiry_topic="documents"),
        ),
        (
            BULKY_WASTE_SPEC,
            "신청 절차를 알려 주세요. 두 개입니다.",
            dict(quantity="두 개", request_topic="application"),
        ),
        (NETWORK_CALL_SPEC, "원격 점검을 부탁합니다.", dict(next_action="remote_check")),
        (
            PLAN_CONTRACT_SPEC,
            "데이터 용량을 줄이고 싶어요.",
            dict(consultation_goal="데이터 용량을 줄이고 싶어요"),
        ),
    ],
)
def test_complete_clauses_require_model_information_action(spec, text, expected):
    current = dict.fromkeys(spec.field_keys)
    raw = dict(intent=spec.intent, user_action="provide_details", fields={})

    def repair(message, payload=raw):
        return grounded_delta(spec, spec.collecting_state, current, message, payload)

    result = _validate_analysis(
        spec, repair(text), conversation_state=spec.collecting_state, current_fields=current
    )
    assert result["fields"] == current | expected
    assert not repair(text, raw | {"user_action": "unknown"})
    assert not repair(text, raw | {"fields": {"extraneous": None}})
    assert not repair(text + " 아, 그건 취소할게요.")
    assert not repair(text + " " + text)
    current[next(iter(expected))] = "기존 값"
    assert not repair(text)


@pytest.mark.parametrize(
    "text",
    [
        "내용이 맞습니까?",
        "내용이 맞습니다. 하나만 정정할게요.",
        "모의 처리를 진행하지 마세요.",
        "모의 처리를 진행해 주세요?",
        "전화가 끊겼습니다.",
    ],
)
def test_do_not_promote_questions_and_edits(text):
    from services.flow.service_workflow.control_turn import explicit_control

    assert all(
        explicit_control(PASSPORT_SPEC, state, text) is None
        for state in PASSPORT_SPEC.actions_by_state
    )


@pytest.mark.parametrize(
    "message", ["주문번호가 빠졌어요.", "사진이 누락됐습니다.", "결제금액이 빠졌어요."]
)
def test_missing_non_item_is_not_a_food_complaint(message):
    spec = REFUND_REDELIVERY_SPEC
    raw = dict(intent=spec.intent, user_action="provide_details", fields={})
    assert grounded_delta(spec, "greeting", dict.fromkeys(spec.field_keys), message, raw) is None


def test_existing_identifier_correction_is_not_a_new_delta():
    spec = DELIVERY_DELAY_SPEC
    current = dict.fromkeys(spec.field_keys) | {"order_number": "Z-7"}
    raw = dict(
        intent=spec.intent,
        user_action="provide_details",
        fields={"order_number": "Z-8"},
        change_field="order_number",
    )
    assert grounded_delta(spec, spec.collecting_state, current, "기다릴게요.", raw) is None


@pytest.mark.parametrize(
    "identifier,category,ok",
    [
        ("B-52", "menu_option", True),
        ("B-99", "menu_option", False),
        ("B-52", "delivery_address", False),
    ],
)
def test_redundant_pointer_requires_identical_category_and_identifier(identifier, category, ok):
    spec = ORDER_CHANGE_SPEC
    current = dict.fromkeys(spec.field_keys) | {
        "order_number": "B-52",
        "change_type": "menu_option",
    }
    raw = dict(
        intent=spec.intent,
        user_action="provide_details",
        fields={"order_number": identifier, "change_type": category},
        change_field="change_type",
    )
    candidate = grounded_delta(
        spec, spec.collecting_state, current, "피자 크기를 대형으로 변경해 주세요.", raw
    )
    if ok:
        assert candidate["fields"] == dict.fromkeys(spec.field_keys) | {
            "requested_change": "피자 크기를 대형으로 변경"
        }
        assert candidate["change_field"] is None
    else:
        assert candidate is None


@pytest.mark.parametrize("invalid", ["INVALID", "  ", "", True, "X" * 1001])
def test_grounding_cannot_mask_bad_model_value(monkeypatch, invalid):
    import json
    from unittest.mock import Mock

    from llm.errors import AIResponseValidationError
    from services.flow.service_workflow import structured

    spec = PASSPORT_SPEC
    fields = dict.fromkeys(spec.field_keys)
    data = dict(
        intent=spec.intent,
        user_action="provide_details",
        fields=fields | {"application_type": invalid},
        change_field=None,
    )
    mock = Mock(return_value=json.dumps(data))
    monkeypatch.setattr(structured, "complete_hf_json", mock)
    with pytest.raises(AIResponseValidationError):
        analyze_service_workflow_message(
            spec,
            conversation_state=spec.collecting_state,
            current_fields=fields,
            user_message="여권을 재발급받고 싶어요.",
        )
    assert mock.call_count == 2
