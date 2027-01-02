import json

import pytest

from services.flow.delivery.contracts import REFUND_REDELIVERY_SPEC as spec
from services.flow.service_workflow import structured
from services.flow.service_workflow.source_delta import grounded_collection


@pytest.mark.parametrize(
    "text,status,choice,expected",
    [
        ("유리병이 깨졌어요.", "unavailable", "refund", (None, None)),
        ("사진은 없습니다. 재배달 부탁합니다.", "available", "redelivery", (None, "redelivery")),
        ("확인 자료는 없습니다.", "unavailable", "refund", ("unavailable", None)),
        (
            "사진이 있습니다. 환불 말고 다시 보내 주세요.",
            "available",
            "refund",
            ("available", None),
        ),
        ("영수증이 있어야 하나요?", "available", "refund", (None, None)),
        (
            "사진이 있습니다. 환불 말고 다시 보내 주세요.",
            "available",
            "redelivery",
            ("available", "redelivery"),
        ),
    ],
)
def test_choice_and_proof_need_independent_evidence(monkeypatch, text, status, choice, expected):
    current = dict.fromkeys(spec.field_keys) | {"order_number": "Q54"}
    raw = dict(
        intent=spec.intent,
        user_action="provide_details",
        change_field=None,
        fields=dict.fromkeys(spec.field_keys)
        | {"resolution_preference": choice, "evidence_status": status},
    )
    monkeypatch.setattr(structured, "complete_hf_json", lambda _: json.dumps(raw))
    result = structured.analyze_service_workflow_message(
        spec, conversation_state=spec.collecting_state, current_fields=current, user_message=text
    )
    assert (
        result["fields"]["evidence_status"],
        result["fields"]["resolution_preference"],
    ) == expected
    assert result["user_action"] == ("provide_details" if any(expected) else "unknown")
    assert result["fields"]["order_number"] is None and current["order_number"] == "Q54"


def test_change_is_outside_collection_policy():
    change = {"user_action": "change_detail", "fields": {"resolution_preference": None}}
    assert grounded_collection(spec, spec.collecting_state, "바꿀게요", change) is change


@pytest.mark.parametrize(
    "message,expected",
    [
        ("사진을 찍어야 하나요?", None),
        ("포장이 찢어져 있어요.", None),
        ("사진이 필요해서 찍어뒀습니다.", "available"),
        ("영수증을 가지고 있어요.", "available"),
    ],
)
def test_proof_availability_requires_a_report(message, expected):
    from services.flow.service_workflow.source_delta import _proof_status

    assert _proof_status(message) == expected


def test_unrelated_negation_is_not_a_withdrawal():
    from services.flow.service_workflow.source_delta import _supported

    assert _supported("resolution_preference", "refund", "음식이 오지 않아 환불해 주세요.")


@pytest.mark.parametrize(
    "text",
    ["환불해 주세요. 방금 요청은 철회합니다.", "환불은 안 할게요.", "환불도 재배달도 고민입니다."],
)
def test_no_approval_for_withdrawn_or_unresolved_choice(text):
    from services.flow.service_workflow.source_delta import _supported

    assert not _supported("resolution_preference", "refund", text)


@pytest.mark.parametrize(
    "message,expected",
    [
        ("두 개입니다. 어디에 내놓으면 될까요?", True),
        ("두 개입니다. 장소는 미정입니다.", False),
        ("두 개입니다. 수수료가 얼마인가요?", False),
    ],
)
def test_sparse_delta_recovers_only_explicit_topic(message, expected):
    from services.flow.service_workflow.source_delta import explicit_topic

    assert explicit_topic("request_topic", "place_and_schedule", message) is expected


@pytest.mark.parametrize("message", ["몇 분 뒤에 도착하나요?", "도착까지 몇 시간 남았나요?"])
def test_remaining_time_is_arrival_evidence(message):
    from services.flow.service_workflow.source_delta import _supported, explicit_topic

    assert _supported("inquiry_goal", "estimated_arrival", message)
    assert explicit_topic("inquiry_goal", "estimated_arrival", message)
    assert not _supported("inquiry_goal", "delay_reason", message)


@pytest.mark.parametrize(
    "message,expected",
    [
        ("사진은 있고 영수증은 없어요.", "available"),
        ("사진은 없어요. 영수증은 있어요.", "available"),
        ("영수증은 없고 사진은 있습니다.", "available"),
        ("사진은 있어요. 다시 보니 사진은 없어요.", "unavailable"),
        ("사진은 있어요. 영수증은 있어요. 사진은 지워서 없어요.", "available"),
    ],
)
def test_proof_corrections_apply_per_item(message, expected):
    from services.flow.service_workflow.source_delta import _supported

    assert _supported("evidence_status", expected, message)
    assert not _supported(
        "evidence_status", "unavailable" if expected == "available" else "available", message
    )


@pytest.mark.parametrize(
    "message",
    [
        "음식이 오지 않으니 환불해 주세요.",
        "재배달은 필요 없고 환불해 주세요.",
        "재배달은 원하지 않고 환불해 주세요.",
    ],
)
def test_refund_request_survives_negation_of_other_clause(message):
    from services.flow.service_workflow.source_delta import _supported

    assert _supported("resolution_preference", "refund", message)
    assert not _supported("resolution_preference", "redelivery", message)


def test_elapsed_delay_is_not_arrival_estimate():
    from services.flow.service_workflow.source_delta import _supported, explicit_topic

    for check in (_supported, explicit_topic):
        message = "왜 몇 분이나 늦었나요?"
        assert not check("inquiry_goal", "estimated_arrival", message)
        assert check("inquiry_goal", "delay_reason", message)


def test_unresolved_choice_in_following_clause():
    from services.flow.service_workflow.source_delta import _supported

    assert not _supported(
        "resolution_preference", "refund", "환불도 생각하고 있고 아직 고민 중이에요."
    )


@pytest.mark.parametrize(
    "message,expected",
    [
        ("사진은 있어요. 확인 자료는 전부 버려서 없어요.", "unavailable"),
        ("사진은 있어요. 영수증은 전부 버려서 없어요.", "available"),
        ("사진은 없고 영수증은 있는지 모르겠어요.", None),
        ("사진은 있고 영수증은 있는지 모르겠어요.", "available"),
        ("사진은 없고 영수증은 있는지 모르겠어요. 영수증을 가지고 있어요.", "available"),
    ],
)
def test_global_denial_and_unknown_proof_are_distinct(message, expected):
    from services.flow.service_workflow.source_delta import _proof_status

    assert _proof_status(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        "예정 시간이 지났으니 언제 도착하나요?",
        "언제 와요?",
        "도착 예정 시간이 몇 시인지 알고 싶어요.",
    ],
)
def test_explicit_arrival_question(message):
    from services.flow.service_workflow.source_delta import _supported

    assert _supported("inquiry_goal", "estimated_arrival", message)


@pytest.mark.parametrize(
    "message,expected",
    [
        ("주문 취소하고 환불해 주세요", True),
        ("배달이 안 와서 취소하고 환불 부탁드려요", True),
        ("음식을 받지 않았으니 환불해 주세요", True),
        ("환불은 취소할게요", False),
    ],
)
def test_cancellation_target(message, expected):
    from services.flow.service_workflow.source_delta import _supported

    assert _supported("resolution_preference", "refund", message) is expected


@pytest.mark.parametrize(
    "text,expected", [("네 있어요.", "available"), ("없습니다.", "unavailable"), ("네", None)]
)
def test_short_reply_only_for_active_evidence_prompt(text, expected):
    current = dict.fromkeys(spec.field_keys, "known") | {"evidence_status": None}
    proposal = {
        "user_action": "provide_details",
        "fields": {"evidence_status": expected or "available"},
    }
    assert (
        grounded_collection(spec, spec.collecting_state, text, proposal, current=current)["fields"][
            "evidence_status"
        ]
        == expected
    )
    current["order_number"] = None
    assert (
        grounded_collection(spec, spec.collecting_state, text, proposal, current=current)["fields"][
            "evidence_status"
        ]
        is None
    )


@pytest.mark.parametrize(
    "text,value",
    [
        ("사진은 안 가지고 있어요.", "unavailable"),
        ("사진은 안 갖고 있습니다.", "unavailable"),
        ("포장재가 있습니다.", "available"),
        ("포장재가 없습니다.", "unavailable"),
    ],
)
def test_negated_possession_and_packaging_material(text, value):
    from services.flow.service_workflow.source_delta import _proof_status

    assert _proof_status(text) == value
