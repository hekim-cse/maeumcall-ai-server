"""Offline checks for the real A/S graph. Do not count these as Kanana generations."""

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
        nodes, "analyze_service_workflow_message", lambda *a, **kw: pytest.fail("model called")
    )


def invoke(text, stage=SPEC.collecting_state, **state):
    result = SUPPORT_SERVICE_REQUEST_CONTRACT.graph.invoke(
        {
            "conversation_state": stage,
            "user_message": text,
            "intent": SPEC.intent,
            "fields": dict.fromkeys(SPEC.field_keys),
            "workflow_status": "in_progress",
            **state,
        }
    )
    validate_service_workflow_state(SPEC, result)
    return result


@pytest.mark.parametrize("stage", [SPEC.collecting_state, SPEC.confirming_state, SPEC.ready_state])
def test_new_danger_overrides_previous_clearance(stage):
    fields = dict.fromkeys(SPEC.field_keys, "기존 정보") | {
        "product_type": "printer",
        "safety_status": "no_safety_issue",
        "service_channel": "visit",
    }
    result = invoke(
        "이 기기 내부에서 회색 연기가 새어 나왔습니다.",
        stage,
        fields=fields,
        workflow_status="ready" if stage == SPEC.ready_state else "in_progress",
    )
    assert result["fields"] == fields | {"safety_status": "safety_issue"}
    assert result["conversation_state"] == "safety_action_required"
    assert result["workflow_status"] == "blocked"
    assert "즉시 중지" in result["ai_message"]


def test_followup_from_uncertain_source():
    result = invoke("어디서 불꽃이 튀었는지 모르겠어요.")
    assert result["conversation_state"] == SPEC.collecting_state
    assert "어느 기기" in result["ai_message"]
    assert result["fields"]["safety_status"] is None
    answer = invoke(result["recommended_replies"][0], last_ai_message=result["ai_message"])
    assert answer["conversation_state"] == "safety_action_required"


@pytest.mark.parametrize(
    "text",
    [
        "전선이 녹은 제습기 수리 부탁드립니다.",
        "전기 주전자와 가습기 수리 부탁드립니다.",
        "연기가 나는 기기 수리 부탁드립니다.",
    ],
)
def test_product_request_never_swallows_reports(text):
    assert intake_safety.repair_product(text) is None


def test_different_device_preserves_report_and_gives_separate_warning():
    result = invoke(
        "계량기는 수치 표시만 안 됩니다. 옆에 있던 커피포트에서 불꽃이 튀었어요.",
        fields={"product_type": "계량기"},
    )
    assert result["conversation_state"] == SPEC.collecting_state
    assert result["fields"]["symptom"] == "계량기는 수치 표시만 안 됩니다"
    assert result["fields"]["safety_status"] is None
    assert "다른 기기" in result["ai_message"]


def test_repair_request_rejects_fault_modifier():
    assert intake_safety.repair_product("녹아버린 제습기 수리 부탁드립니다.") is None


def test_subject_without_particle_must_still_match_product():
    assert (
        intake_safety.routine_fault(
            "저울 표시만 안 됩니다. 옆에 있던 커피포트에서 불꽃이 튀었어요.", "프린터"
        )
        is None
    )


def test_other_warning_offers_clearance_and_does_not_repeat():
    result = invoke(
        "프린터는 표시만 안 됩니다. 옆에 있던 커피포트에서 불꽃이 튀었어요.",
        fields={"product_type": "프린터"},
    )
    assert result["recommended_replies"] == list(intake_safety.OTHER_REPLIES)
    cleared = invoke(
        result["recommended_replies"][1],
        last_ai_message=result["ai_message"],
        fields=result["fields"],
    )
    assert cleared["fields"]["safety_status"] == "no_safety_issue"
    assert cleared["ai_message"] != result["ai_message"]


def test_confirming_includes_separate_warning():
    fields = dict.fromkeys(SPEC.field_keys, "기존") | {
        "product_type": "프린터",
        "symptom": None,
        "safety_status": "no_safety_issue",
        "service_channel": "visit",
    }
    result = invoke(
        "프린터는 표시만 안 됩니다. 옆에 있던 커피포트에서 불꽃이 튀었어요.", fields=fields
    )
    assert result["conversation_state"] == SPEC.confirming_state
    assert "다른 기기" in result["ai_message"] and SPEC.confirmation_prefix in result["ai_message"]


def test_extra_detail_uses_full_analysis(monkeypatch):
    def analyze(spec, **kwargs):
        assert "모델명" in kwargs["user_message"]
        return {
            "fields": {"model_name": "ABC"},
            "change_field": None,
            "user_action": "provide_details",
        }

    monkeypatch.setattr(nodes, "analyze_service_workflow_message", analyze)
    assert invoke("연기가 나오면 어떻게 하죠? 모델명은 ABC입니다.")["fields"]["model_name"] == "ABC"


def test_general_denial_with_subject_particle():
    from services.flow.service_workflow.intake_safety import standalone_context

    assert standalone_context("연기가 난 적은 없어요. 안전에는 문제가 없습니다.", "negative")
