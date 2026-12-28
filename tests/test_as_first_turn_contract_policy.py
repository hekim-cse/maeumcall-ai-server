"""A/S contract recovery never bypasses native response validation."""

from copy import deepcopy

import pytest

from experiments.release_schema_constraint.as_first_turn_contract_policy import recover
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def _payload(**values):
    return {
        "intent": SPEC.intent,
        "user_action": "provide_details",
        "change_field": None,
        "fields": dict.fromkeys(SPEC.field_keys) | {"product_type": "청소기"} | values,
    }


def _validate(data):
    return _validate_analysis(
        SPEC, data, conversation_state="greeting", current_fields=dict.fromkeys(SPEC.field_keys)
    )


@pytest.mark.parametrize("keys", [False, True])
@pytest.mark.parametrize("channel", [False, True])
def test_joint_error_requires_both_repairs(keys, channel):
    data = _payload(service_channel="방문", model_name="C-81")
    del data["fields"]["preferred_schedule"]
    before = deepcopy(data)
    output = recover(data, "내일 오후에 다시 전화할게요.", keys=keys, channel=channel)
    assert data == before
    assert ("preferred_schedule" in output["fields"]) == keys
    assert output["fields"]["service_channel"] == (None if channel else "방문")
    if keys and channel:
        assert _validate(output) == _payload(model_name="C-81")
    else:
        with pytest.raises(ValueError):
            _validate(output)


@pytest.mark.parametrize(
    "message,expected,schedule",
    [
        ("내일 오후에 다시 연락하겠습니다.", None, None),
        ("내일 오후에 방문해도 되나요?", None, None),
        ("내일 오후에 방문하고 싶습니다.", "visit", "내일 오후"),
        ("내일 오전에 출장 수리를 원해요.", "onsite", "내일 오전"),
        ("택배로 접수해 주세요.", "parcel", None),
        ("상담원 검토를 원합니다.", "agent_review", None),
    ],
)
def test_source_over_local_label(message, expected, schedule):
    data = _payload(service_channel="방문", preferred_schedule="일요일")
    output = recover(data, message, keys=False, channel=True)
    assert _validate(output) == _payload(service_channel=expected, preferred_schedule=schedule)


@pytest.mark.parametrize(
    "bad",
    [
        _payload(service_channel="web"),
        _payload(service_channel=["방문"]),
        _payload(service_channel="방문", preferred_schedule=2),
        _payload(service_channel="방문", safety_status="안전"),
        _payload(service_channel="방문", extra="x"),
        _payload(service_channel="방문") | {"intent": "wrong"},
        _payload(service_channel="방문") | {"user_action": "unknown"},
        _payload(service_channel="방문") | {"user_action": "cancel_workflow"},
        _payload(service_channel="방문") | {"change_field": "symptom"},
        _payload(service_channel="방문") | {"fields": []},
        {"fields": {"service_channel": "방문"}},
    ],
)
def test_non_target_errors_stay_invalid(bad):
    output = recover(bad, "방문을 원합니다.", keys=True, channel=True)
    assert output == bad
    with pytest.raises(ValueError):
        _validate(output)


def test_guard_conflict_and_positive_safety():
    message = "청소기 본체에서 연기가 났어요."
    data = _payload(safety_status="no_safety_issue")
    del data["fields"]["occurred_at"]
    assert recover(data, message, keys=True, channel=True) == data
    data["fields"]["safety_status"] = "safety_issue"
    fixed = recover(data, message, keys=True, channel=True)
    assert _validate(fixed)["fields"]["safety_status"] == "safety_issue"


@pytest.mark.parametrize("code", ["visit", "onsite", "parcel", "agent_review", None])
def test_native_channel_untouched(code):
    data = _payload(service_channel=code, preferred_schedule="금요일")
    assert recover(data, "방문을 원합니다.", keys=True, channel=True) == data
