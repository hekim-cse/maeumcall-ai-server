"""Collection deltas require an unambiguous reading of every clause."""

import pytest

from services.flow.delivery.contracts import DELIVERY_DELAY_SPEC as delay
from services.flow.service_workflow.collection_clauses import grounded_delta
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import NETWORK_CALL_SPEC as network


def _recover(spec, text, saved, pointer=None):
    state = spec.collecting_state if saved else "greeting"
    current = dict.fromkeys(spec.field_keys) | saved
    proposal = {
        "intent": spec.intent,
        "fields": current.copy(),
        "user_action": "provide_details",
        "change_field": pointer,
    }
    delta = grounded_delta(spec, state, current, text, proposal)
    if delta is None:
        return None
    return _validate_analysis(spec, delta, conversation_state=state, current_fields=current)[
        "fields"
    ]


@pytest.mark.parametrize("amount", ["스물세", "열두", "35", "스무"])
def test_reported_delay_is_not_a_request(amount):
    detail = f"도착 예정 시간을 {amount} 분 넘겼습니다"
    saved = {"order_number": "Q210", "delay_detail": detail}
    assert (
        _recover(delay, f"주문번호 Q210이에요. {detail}.", {})
        == dict.fromkeys(delay.field_keys) | saved
    )
    result = _recover(
        delay,
        "도착 예상 시각이 언제인지 알려 주세요. 더 지연되면 상담원 연결을 부탁드립니다.",
        saved,
    )
    assert result == dict.fromkeys(delay.field_keys) | {
        "inquiry_goal": "estimated_arrival",
        "delay_resolution": "agent_handoff",
    }


def test_device_report_and_next_action_are_distinct():
    saved = {
        "service_type": "voice_call",
        "occurred_at": "어제 새벽부터",
        "scope": "single_device",
        "symptom": "잡음",
    }
    assert (
        _recover(
            network,
            "어제 새벽부터 스마트폰 1대에서만 통화 중 잡음이 발생합니다.",
            {},
            "service_type",
        )
        == dict.fromkeys(network.field_keys) | saved
    )
    assert _recover(
        network, "블루투스를 껐어요. 단계별 진단을 요청합니다.", saved, "next_action"
    ) == dict.fromkeys(network.field_keys) | {
        "troubleshooting_done": "블루투스 끄기",
        "next_action": "guided_diagnosis",
    }


@pytest.mark.parametrize(
    "spec,message",
    [
        (delay, "주문번호 M205입니다. 배달 예정 시각을 세 분 넘기지 않았습니다."),
        (delay, "도착 예정 시간이 몇 시인지 알고 싶습니다. 상담원 연결은 원하지 않습니다."),
        (delay, "상담원 연결을 원해요. 기다릴게요."),
        (
            network,
            "오늘 아침부터 휴대폰 한 대에서만 통화 중 울림이 생깁니다. 아니고 다른 기기에서도요.",
        ),
        (network, "블루투스를 꺼 봤습니다. 단계별 진단은 보류합니다."),
        (network, "단계별 진단을 요청합니다?"),
    ],
)
def test_no_partial_recovery(spec, message):
    assert _recover(spec, message, {}) is None


def test_never_replace_prior_choice():
    assert _recover(delay, "상담원 연결을 부탁합니다.", {"delay_resolution": "wait"}) is None


def test_expiry_question_preserves_inquiry_and_cannot_grant_consent():
    from services.flow.support.contracts import PLAN_CONTRACT_SPEC as plan

    question = "약정 만료일을 확인하고 싶습니다"
    result = _recover(plan, question + ".", {})
    assert result == dict.fromkeys(plan.field_keys) | {
        "inquiry_type": "contract_expiry",
        "consultation_goal": question,
    }
    assert _recover(plan, question + ".", {"inquiry_type": "discount"}) is None
    assert (
        _recover(plan, question + ". 본인 확인 후 제 계정을 조회하는 데 동의하지 않습니다.", {})
        is None
    )
