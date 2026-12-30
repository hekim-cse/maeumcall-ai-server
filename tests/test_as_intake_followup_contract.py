"""A/S collection evidence tests, independent of model availability."""

import pytest

from services.flow.service_workflow import intake_recovery, intake_safety, nodes
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def _step(message, fields):
    state = {
        "conversation_state": SPEC.collecting_state if fields else "greeting",
        "fields": dict.fromkeys(SPEC.field_keys) | fields,
        "user_message": message,
    }
    extracted = nodes.build_extract_node(SPEC)(state)
    return extracted["fields"], nodes.build_decide_node(SPEC)(state | extracted)[
        "conversation_state"
    ]


@pytest.fixture(autouse=True)
def no_generation(monkeypatch):
    monkeypatch.setattr(
        nodes,
        "analyze_service_workflow_message",
        lambda *a, **kw: pytest.fail("unexpected generation"),
    )


@pytest.mark.parametrize(
    "product, model, start, symptom",
    [
        ("탁상 알람시계", "ALC-728", "사흘 전부터", "버튼을 눌러도 알람이 울리지 않습니다"),
        ("전자 스피커", "LS-90", "어제부터", "소리가 나오지 않아요"),
        ("모니터", "MK001", "오늘부터", "스위치를 켜도 화면이 켜지지 않습니다"),
    ],
)
def test_compact_report_and_schedule(product, model, start, symptom):
    fields, state = _step(f"{product} {model}인데, {start} {symptom}.", {})
    assert state == SPEC.collecting_state
    assert fields == dict.fromkeys(SPEC.field_keys) | {
        "product_type": product,
        "model_name": model,
        "occurred_at": start,
        "symptom": symptom,
    }
    updated, state = _step(
        "안전 이상은 없습니다. 서비스센터 방문을 원하고 다음 주 화요일 오전이 좋겠습니다.", fields
    )
    assert updated == fields | {
        "safety_status": "no_safety_issue",
        "service_channel": "visit",
        "preferred_schedule": "다음 주 화요일 오전",
    }
    assert state == SPEC.confirming_state


@pytest.mark.parametrize(
    "text",
    [
        "메트로놈 소리가 작아졌지만 안전 이상은 없습니다. 연기나 이상 발열도 없어요.",
        "전자 메트로놈 음량이 약해졌지만, 안전 문제는 없어요.",
    ],
)
def test_whole_product_denial_keeps_fault(text):
    fields, state = _step(text, {"product_type": "전자 메트로놈"})
    assert state == SPEC.collecting_state
    assert fields["safety_status"] == "no_safety_issue"
    assert fields["symptom"] == ("소리가 작아졌어요" if "소리" in text else "음량이 약해졌어요")
    assert fields["product_type"] == "전자 메트로놈"
    assert fields["model_name"] is None


@pytest.mark.parametrize(
    "text",
    [
        "메트로놈 소리가 작아졌지만 안전 이상은 없습니다. 연기가 납니다.",
        "메트로놈 소리가 작아졌지만 안전 이상은 모르겠습니다.",
        "메트로놈 소리가 작아졌지만 연기는 없어요.",
        "메트로놈 소리가 작아졌지만 안전 이상은 없습니다. 발열 여부는 모르겠어요.",
        "스피커 소리가 작아졌지만 안전 이상은 없습니다.",
        "메트로놈 소리가 작아졌지만 안전 이상은 없습니다. 연기나 발열도 없어요?",
    ],
)
def test_incomplete_or_mismatched_denial_requires_analysis(text):
    assert intake_safety.negated_report(text, "전자 메트로놈") is None


def test_affirmative_hazard_outranks_earlier_denial():
    fields, state = _step(
        "메트로놈 소리가 작아졌지만 안전 이상은 없습니다. 연기가 납니다.",
        {"product_type": "전자 메트로놈"},
    )
    assert state == "safety_action_required"
    assert fields["safety_status"] == "safety_issue"


@pytest.mark.parametrize(
    "text",
    [
        "안전 이상은 없습니다. 출장 수리를 원하고 내일 오후가 좋겠습니다. 연기가 납니다.",
        "안전 이상은 미확인입니다. 출장 수리를 원하고 내일 오후가 좋겠습니다.",
        "안전 이상은 없습니다. 출장 수리를 원하고 내일 오후가 좋겠습니다?",
        "안전 이상은 없습니다. 택배를 원하고 내일 오후가 좋겠습니다. 취소할게요.",
    ],
)
def test_incomplete_preference_is_not_accepted(text):
    assert intake_recovery.negative_with_preference(text) is None


@pytest.mark.parametrize(
    "prior",
    [
        {"safety_status": "safety_issue"},
        {"service_channel": "parcel"},
        {"preferred_schedule": "모레"},
    ],
)
def test_followup_never_overwrites_existing_fields(prior):
    fields = dict.fromkeys(SPEC.field_keys) | prior
    assert (
        nodes._intake_details(
            "안전 이상은 없습니다. 방문을 원하고 내일 오후가 좋겠습니다.", fields, initial=False
        )
        is None
    )


def test_clock_alias_cannot_exclude_the_hazard():
    assert (
        intake_safety.separate_smoke_symptom(
            "옆자리 시계에서 연기가 납니다. 이 알람시계는 화면만 안 보여요.", "탁상 알람시계"
        )
        is None
    )
