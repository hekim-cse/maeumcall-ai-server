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
    assert result["ai_message"] == intake_safety.safety_prompt("other")
    assert result["recommended_replies"] == list(intake_safety.OTHER_REPLIES)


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


@pytest.mark.parametrize(
    "text",
    [
        "연기가 나면서 꺼졌어요",
        "지금 연기가 나는데 불이 나면 어떡해요?",
        "불이 났어요.",
        "제습기 본체의 다른 부분에서 연기가 나왔어요",
        "옆에 있던 제습기에서 불꽃이 튀었어요.",
    ],
)
def test_actual_report_is_protected(text):
    result = invoke(
        text,
        fields={"product_type": "제습기"},
        history=[{"role": "user", "text": "제습기는 고장났어요."}],
    )
    assert result["fields"]["safety_status"] == "safety_issue"


@pytest.mark.parametrize(
    "text", ["불이 났으면 어떻게 해야 할지 알려 주세요.", "연기가 나면 어떻게 하죠?"]
)
def test_hypothetical_report_is_not_direct(text):
    assert nodes.classify_hazard(text, "제습기") == "hypothetical"


@pytest.mark.parametrize("stage", [SPEC.confirming_state, SPEC.ready_state])
def test_confirming_source_answer(stage):
    fields = dict.fromkeys(SPEC.field_keys, "기존") | {
        "product_type": "프린터",
        "safety_status": "no_safety_issue",
        "service_channel": "visit",
    }
    result = invoke("어디서 불꽃이 튀었는지 모르겠어요.", stage, fields=fields)
    assert result["recommended_replies"] == list(intake_safety.SOURCE_REPLIES)
    confirmed = invoke(
        result["recommended_replies"][0],
        result["conversation_state"],
        fields=result["fields"],
        last_ai_message=result["ai_message"],
    )
    assert confirmed["fields"]["safety_status"] == "safety_issue"


@pytest.mark.parametrize(
    "text",
    [
        "다른 프린터에서 연기가 나왔는데 청소기도 탄내가 심해요",
        "다른 프린터에서 연기가 나왔는데 청소기는 화면이 안 켜져요",
        "이러다 불이 나면 어떡하죠, 본체가 너무 뜨거운데요",
    ],
)
def test_extra_symptom_keeps_analysis(text, monkeypatch):
    def analyze(spec, **kwargs):
        assert kwargs["user_message"] == text
        return {
            "fields": {"symptom": "추가 증상"},
            "user_action": "provide_details",
            "change_field": None,
        }

    monkeypatch.setattr(nodes, "analyze_service_workflow_message", analyze)
    assert invoke(text, fields={"product_type": "전기 청소기"})["fields"]["symptom"] == "추가 증상"


def test_politely_ended_report_has_no_extra_clause():
    result = invoke("다른 프린터에서 불꽃이 튀었는데요.", fields={"product_type": "청소기"})
    assert result["ai_message"] == intake_safety.safety_prompt("other")


def test_secondary_prior_mention_does_not_hide_current_product():
    assert (
        nodes.classify_hazard(
            "옆에 있던 프린터에서 불꽃이 튀었어요.", "프린터", "다른 제습기는 나중에 수리할게요."
        )
        == "direct"
    )


def test_scheduling_does_not_override_intake():
    assert (
        nodes.classify_hazard(
            "옆에 있던 프린터에서 불꽃이 튀었어요.",
            "전자 제품",
            "프린터 수리 부탁드립니다. 날짜는 나중에 정할게요.",
        )
        == "direct"
    )
