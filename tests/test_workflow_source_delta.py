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
