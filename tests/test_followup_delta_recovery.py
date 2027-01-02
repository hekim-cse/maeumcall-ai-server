import pytest

from services.flow.delivery.contracts import REFUND_REDELIVERY_SPEC as spec
from services.flow.service_workflow.output_recovery import recover_collection
from services.flow.service_workflow.structured import _validate_analysis


def _inputs():
    current = dict.fromkeys(spec.field_keys) | {
        "order_number": "K-329",
        "issue_type": "damaged_or_quality",
        "issue_detail": "국물이 쏟아졌어요",
    }
    raw = {
        "intent": spec.intent,
        "user_action": "provide_details",
        "change_field": None,
        "fields": current
        | {"evidence_status": "unavailable", "resolution_preference": "redelivery"},
    }
    return current, raw


@pytest.mark.parametrize(
    "text,proof,choice",
    [
        (
            "사진이나 영수증은 남아 있지 않습니다. 같은 상품을 다시 보내 주시면 좋겠어요.",
            "unavailable",
            "redelivery",
        ),
        ("사진은 없어요.", "unavailable", None),
        ("재배달해주세요.", None, "redelivery"),
    ],
)
def test_exact_echo_keeps_only_evidenced_new_fields(text, proof, choice):
    current, raw = _inputs()
    result = recover_collection(spec, raw, spec.collecting_state, current, text)
    validated = _validate_analysis(
        spec, result, conversation_state=spec.collecting_state, current_fields=current
    )
    assert validated["fields"] == dict.fromkeys(spec.field_keys) | {
        "evidence_status": proof,
        "resolution_preference": choice,
    }
    assert raw["fields"]["order_number"] == current["order_number"] == "K-329"


@pytest.mark.parametrize(
    "message",
    [
        "주문번호 K-391입니다. 재배달해주세요.",
        "사진은 없어요. 재배달은 취소할게요.",
        "사진은 없어요. 재배달은 고민입니다.",
        "사진은 없어요. 재배달은 아직 생각 중이에요.",
        "사진은 없어요. 재배달을 고려 중입니다.",
        "재배달 가능한가요?",
    ],
)
def test_ambiguous_echo_is_not_repaired(message):
    current, raw = _inputs()
    assert recover_collection(spec, raw, spec.collecting_state, current, message) is raw


def test_conflicting_echo_rejected():
    current, raw = _inputs()
    raw["fields"]["issue_type"] = "wrong_item"
    assert recover_collection(spec, raw, spec.collecting_state, current, "재배달해주세요.") is raw


def test_no_evidence_does_not_hide_contract_failure():
    current, raw = _inputs()
    assert recover_collection(spec, raw, spec.collecting_state, current, "확인했습니다.") is raw


@pytest.mark.parametrize(
    "stage,choice,text,action",
    [
        (spec.confirming_state, "refund", "문제 내용과 환불 요청이 맞습니다.", "confirm_details"),
        (spec.confirming_state, "refund", "문제 내용과 재배달 요청이 맞습니다.", "unknown"),
        (spec.ready_state, "refund", "모의 환불 요청을 진행해 주세요.", "complete_simulation"),
        (spec.ready_state, None, "모의 환불 요청을 진행해 주세요.", "unknown"),
        (spec.confirming_state, "refund", "모의 환불 요청을 진행해 주세요.", "unknown"),
        (spec.ready_state, "refund", "모의 환불 요청을 진행해 주세요. 아뇨, 보류할게요.", None),
    ],
)
def test_named_resolution_requires_matching_stage_and_choice(stage, choice, text, action):
    from services.flow.service_workflow.control_turn import explicit_control

    assert explicit_control(spec, stage, text, resolution=choice) == action


def test_named_agent_review_is_a_resolution():
    current, raw = _inputs()
    raw["fields"]["resolution_preference"] = "agent_review"
    result = recover_collection(
        spec, raw, spec.collecting_state, current, "사진은 없어요. 상담원 검토를 원해요."
    )
    assert result["fields"] == dict.fromkeys(spec.field_keys) | {
        "resolution_preference": "agent_review",
        "evidence_status": "unavailable",
    }
    assert (
        recover_collection(
            spec, raw, spec.collecting_state, current, "사진은 없어요. 상담원 검토는 검토 중이에요."
        )
        is raw
    )
