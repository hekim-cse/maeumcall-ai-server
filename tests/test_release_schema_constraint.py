"""Development grammar checks; no models or external providers are called."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from unittest.mock import Mock

import pytest

from experiments.release_schema_constraint.schema import (
    _FLAT,
    _WORKFLOW,
    SUPPORTED_OPERATIONS,
    build_schema,
)
from llm.errors import AIResponseValidationError
from llm.structured_output import complete_validated_json
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


def _branches(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return schema["anyOf"] if "anyOf" in schema else [schema]


def _action_values(schema: dict[str, Any]) -> set[str]:
    return {
        action
        for branch in _branches(schema)
        for action in branch["properties"]["user_action"]["enum"]
    }


def _check_exact_keys(shape: dict[str, Any], keys: set[str]) -> None:
    assert shape["type"] == "object"
    assert set(shape["properties"]) == set(shape["required"]) == keys
    assert shape["additionalProperties"] is False


@pytest.mark.parametrize("operation", sorted(_FLAT))
def test_flat_schema_uses_live_exact_keys_and_actions(operation):
    contract = _FLAT[operation]
    for state, actions in contract.actions_by_state.items():
        shape = build_schema(operation, state, conditioned=False)
        _check_exact_keys(shape, set(contract.defaults))
        assert _action_values(shape) == set(actions)
        conditioned = build_schema(operation, state, conditioned=True)
        for branch in _branches(conditioned):
            _check_exact_keys(branch, set(contract.defaults))
        # Alternative-selection branch can be omitted if no offers exist.
        assert _action_values(conditioned) == actions - {"select_alternative_time"}


@pytest.mark.parametrize("operation", sorted(_WORKFLOW))
def test_workflow_schema_uses_live_exact_keys_and_enums(operation):
    spec = _WORKFLOW[operation]
    shape = build_schema(operation, "greeting", conditioned=False)
    _check_exact_keys(shape, {"intent", "fields", "user_action", "change_field"})
    keys = set(spec.field_keys)
    fields_shape = shape["properties"]["fields"]
    _check_exact_keys(fields_shape, keys)
    assert _action_values(shape) == spec.actions_by_state["greeting"]
    for field in spec.fields:
        if field.options:
            assert set(fields_shape["properties"][field.key]["anyOf"][0]["enum"]) == {
                option.value for option in field.options
            }
    conditioned = build_schema(operation, "greeting", conditioned=True)
    assert _action_values(conditioned) == spec.actions_by_state["greeting"]
    for branch in _branches(conditioned):
        _check_exact_keys(branch["properties"]["fields"], keys)
        assert branch["properties"]["change_field"] == {"type": "null"}


def test_operations_count_and_registered_schema():
    assert len(SUPPORTED_OPERATIONS) == 17
    shape = build_schema("registered_scenario_turn", None, conditioned=True)
    _check_exact_keys(shape, {"action", "response", "etiquette_tip"})
    assert set(shape["properties"]["action"]["enum"]) == {"continue", "end"}
    assert shape["properties"]["response"]["minLength"] == 1


def test_unknown_context_fails_closed_without_fallback():
    with pytest.raises(ValueError, match="Unsupported schema comparison operation"):
        build_schema("imagined_extraction", "greeting", conditioned=False)
    with pytest.raises(ValueError, match="Unsupported extraction state"):
        build_schema("hospital_extraction", "nonexistent", conditioned=True)
    with pytest.raises(ValueError, match="requires actual current fields"):
        build_schema(
            "support_service_request_extraction", "collecting_service_request", conditioned=True
        )


def _accepted(schema: Mapping[str, Any], instance: Any) -> bool:
    """Exercise the real pinned parser when installed in the ML environment."""
    lmfe = pytest.importorskip("lmformatenforcer")
    from lmformatenforcer import CharacterLevelParserConfig, JsonSchemaParser
    from lmformatenforcer.consts import COMPLETE_ALPHABET

    assert lmfe is not None
    content = json.dumps(instance, ensure_ascii=False)
    config = CharacterLevelParserConfig(
        alphabet="".join(dict.fromkeys(COMPLETE_ALPHABET + content))
    )
    parser = JsonSchemaParser(dict(schema), config=config)
    for character in content:
        if character not in parser.get_allowed_characters():
            return False
        parser = parser.add_character(character)
    return parser.can_end()


def test_hospital_rejects_action_outside_actual_state_and_conditions_slots():
    shape = build_schema("hospital_extraction", "confirming_info", conditioned=False)
    conditioned = build_schema("hospital_extraction", "confirming_info", conditioned=True)
    payload = dict(hospital_payload := _FLAT["hospital_extraction"].defaults)
    payload.update(intent="reservation", user_action="confirm_reservation_info")
    assert _accepted(shape, payload)
    assert _accepted(conditioned, payload)
    assert _accepted(conditioned, {**payload, "intent": None})
    assert not _accepted(shape, {**payload, "user_action": "go_closing"})
    assert not _accepted(
        shape, {key: value for key, value in payload.items() if key != "department"}
    )
    assert _accepted(shape, {**payload, "date": "다음 주 월요일"})
    assert not _accepted(conditioned, {**payload, "date": "다음 주 월요일"})
    assert _accepted(
        conditioned, {**payload, "user_action": "change_date", "date": "다음 주 월요일"}
    )
    assert dict(hospital_payload)["date"] is None


def test_absence_requires_current_turn_fields_and_rejects_missing_or_extra_keys():
    schema = build_schema(
        "professor_absence_extraction", "collecting_absence_info", conditioned=True
    )
    payload = {**_FLAT["professor_absence_extraction"].defaults, "user_action": "unknown"}
    assert _accepted(schema, payload)
    assert not _accepted(schema, {**payload, "unknown_key": "value"})
    assert not _accepted(
        schema, {key: value for key, value in payload.items() if key != "user_name"}
    )
    assert not _accepted(schema, {**payload, "user_action": "provide_absence_info"})
    assert _accepted(
        schema, {**payload, "user_action": "provide_absence_info", "absence_reason": "몸이 아파요"}
    )


def test_alternative_time_must_be_exactly_offered():
    schema = build_schema(
        "hospital_extraction",
        "reservation_unavailable",
        conditioned=True,
        alternative_times=["오전 10시"],
    )
    payload = {
        **_FLAT["hospital_extraction"].defaults,
        "user_action": "select_alternative_time",
        "selected_time": "오전 10시",
    }
    assert _accepted(schema, payload)
    assert not _accepted(schema, {**payload, "selected_time": "오전 11시"})
    assert not _accepted(schema, {**payload, "selected_time": None})


def test_workflow_action_change_and_provision_conditioned_on_runtime_fields():
    operation = "support_service_request_extraction"
    state = "collecting_service_request"
    current = dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys) | {"product_type": "세탁기"}
    shape = build_schema(operation, state, conditioned=False, current_fields=current)
    constrained = build_schema(operation, state, conditioned=True, current_fields=current)
    base = {
        "intent": SERVICE_REQUEST_SPEC.intent,
        "fields": dict.fromkeys(current),
        "user_action": "unknown",
        "change_field": None,
    }
    assert _accepted(constrained, base)
    provided = {
        **base,
        "user_action": "provide_details",
        "fields": {**base["fields"], "symptom": "전원이 꺼져요"},
    }
    assert _accepted(constrained, provided)
    assert not _accepted(constrained, {**provided, "change_field": "symptom"})
    assert _accepted(shape, {**provided, "change_field": "symptom"})
    assert not _accepted(
        constrained, {**provided, "fields": {**provided["fields"], "product_type": "세탁기"}}
    )
    assert not _accepted(constrained, {**base, "user_action": "provide_details"})
    assert not _accepted(
        constrained, {**base, "user_action": "change_detail", "change_field": "symptom"}
    )
    change = {
        **base,
        "user_action": "change_detail",
        "change_field": "product_type",
        "fields": {**base["fields"], "product_type": "냉장고"},
    }
    assert _accepted(constrained, change)
    assert _accepted(constrained, {**change, "fields": base["fields"]})
    assert not _accepted(constrained, {**change, "fields": {**change["fields"], "symptom": "소음"}})
    assert not _accepted(
        constrained,
        {**provided, "fields": {**provided["fields"], "safety_status": "invented_code"}},
    )
    # Text equality is not encoded in the grammar; the production validator
    # continues to reject replacement values identical to current fields.
    assert _accepted(
        constrained, {**change, "fields": {**change["fields"], "product_type": "세탁기"}}
    )


def test_workflow_blank_provision_fails_runtime_validation_and_retry():
    state = "collecting_service_request"
    current = dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys) | {"product_type": "세탁기"}
    payload = {
        "intent": SERVICE_REQUEST_SPEC.intent,
        "fields": dict.fromkeys(current) | {"symptom": "   "},
        "user_action": "provide_details",
        "change_field": None,
    }
    completion = Mock(return_value=json.dumps(payload, ensure_ascii=False))

    # Exercise native contract validation independently of the optional grammar
    # parser (which may also reject the whitespace-only string).
    with pytest.raises(AIResponseValidationError) as failure:
        complete_validated_json(
            [{"role": "user", "content": "test"}],
            completion=completion,
            validator=lambda parsed: _validate_analysis(
                SERVICE_REQUEST_SPEC,
                parsed,
                conversation_state=state,
                current_fields=current,
            ),
            operation="support_service_request_extraction",
        )

    assert completion.call_count == 2
    assert isinstance(failure.value.__cause__, ValueError)
    assert "provide_details requires at least one current-turn field" in str(
        failure.value.__cause__
    )
