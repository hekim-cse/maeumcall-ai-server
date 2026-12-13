from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from experiments.release_action_first.contracts import authorized_fields
from experiments.release_action_first.pipeline import analyze_action_first
from experiments.release_action_first.runner import gold_delta, select_requests
from llm.errors import AIResponseValidationError
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


def test_pipeline_uses_current_message_and_native_validator():
    spec = SERVICE_REQUEST_SPEC
    current = dict.fromkeys(spec.field_keys)
    current["model_name"] = "PRIVATE-OLD-VALUE"
    text = "안전 이상은 없습니다."
    stages = []

    def completion(stage, messages, schema):
        stages.append(stage)
        assert "PRIVATE-OLD-VALUE" not in json.dumps(messages, ensure_ascii=False)
        assert text in json.dumps(messages, ensure_ascii=False)
        if stage == "action":
            return json.dumps(
                {"user_action": "provide_details", "change_field": None, "evidence": text},
                ensure_ascii=False,
            )
        eligible = authorized_fields(spec, spec.collecting_state, current, "provide_details", None)
        fields = {k: {"value": None, "evidence": None} for k in eligible}
        fields["safety_status"] = {"value": "no_safety_issue", "evidence": text}
        return json.dumps(fields, ensure_ascii=False)

    actual = analyze_action_first(
        spec,
        conversation_state=spec.collecting_state,
        current_fields=current,
        user_message=text,
        completion=completion,
    )
    assert stages == ["action", "delta"]
    assert actual["fields"]["model_name"] is None
    assert actual["fields"]["safety_status"] == "no_safety_issue"


def test_action_not_grounded_fails_without_second_call():
    spec = SERVICE_REQUEST_SPEC
    completion = Mock(
        return_value=json.dumps(
            {"user_action": "provide_details", "change_field": None, "evidence": "없는 문장"},
            ensure_ascii=False,
        )
    )
    with pytest.raises(AIResponseValidationError):
        analyze_action_first(
            spec,
            conversation_state="greeting",
            current_fields=dict.fromkeys(spec.field_keys),
            user_message="안녕하세요",
            completion=completion,
        )
    assert completion.call_count == 1


def test_unknown_skips_delta_without_fake_values():
    spec = SERVICE_REQUEST_SPEC
    completion = Mock(
        return_value=json.dumps({"user_action": "unknown", "change_field": None, "evidence": None})
    )
    result = analyze_action_first(
        spec,
        conversation_state="greeting",
        current_fields=dict.fromkeys(spec.field_keys),
        user_message="안녕하세요",
        completion=completion,
    )
    assert completion.call_count == 1
    assert result["user_action"] == "unknown"
    assert all(v is None for v in result["fields"].values())


def test_gold_delta_keeps_original_prior_expectation():
    case = {
        "turns": [
            {"expected": {"fields": {"fields.product": ["정답"], "fields.safety": [None]}}},
            {
                "expected": {
                    "fields": {"fields.product": ["정답"], "fields.safety": ["safety_issue"]}
                }
            },
        ]
    }
    assert gold_delta(case, 2) == {"fields.safety": ["safety_issue"]}
    assert gold_delta(case, 1) == case["turns"][0]["expected"]["fields"]


def test_fixed_requests_include_successful_controls():
    row = {"case_id": "RS01", "turn": 2, "http_status": 200}
    assert select_requests([row], [["RS01", 2]]) == [row]
    with pytest.raises(ValueError):
        select_requests([row, row], [["RS01", 2]])
