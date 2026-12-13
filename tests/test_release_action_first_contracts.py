"""Development-only staged output contracts; no model calls or external APIs."""

from __future__ import annotations

import json
from typing import Any

import pytest

from experiments.release_action_first.contracts import (
    authorized_fields,
    build_action_schema,
    build_delta_schema,
    parse_action,
    parse_delta,
)
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import SERVICE_REQUEST_SPEC

SPEC = SERVICE_REQUEST_SPEC
STATE = SPEC.collecting_state


def _current(**filled: str) -> dict[str, str | None]:
    return {key: filled.get(key) for key in SPEC.field_keys}


def _entry(value: str | None = None, evidence: str | None = None) -> dict[str, Any]:
    return {"value": value, "evidence": evidence}


def _empty_delta(current: dict[str, str | None]) -> dict[str, dict[str, Any]]:
    return {
        key: _entry() for key in authorized_fields(SPEC, STATE, current, "provide_details", None)
    }


def _branches(schema):
    return schema.get("anyOf", [schema])


def test_action_schema_is_state_and_occupancy_conditioned():
    current = _current(model_name="M-100", product_type="난방기")
    branches = _branches(build_action_schema(SPEC, STATE, current))
    assert all(
        set(branch["required"]) == {"user_action", "change_field", "evidence"}
        for branch in branches
    )
    assert all(branch["additionalProperties"] is False for branch in branches)
    assert {
        branch["properties"]["change_field"]["enum"][0]
        for branch in branches
        if branch["properties"]["user_action"]["enum"] == ["change_detail"]
    } == {"model_name", "product_type"}
    initial = _branches(build_action_schema(SPEC, "greeting", _current()))
    assert {branch["properties"]["user_action"]["enum"][0] for branch in initial} == {
        "provide_details",
        "cancel_workflow",
        "unknown",
    }
    full = _branches(build_action_schema(SPEC, STATE, dict.fromkeys(SPEC.field_keys, "filled")))
    assert all(
        branch["properties"]["user_action"]["enum"] != ["provide_details"] for branch in full
    )


def test_action_requires_current_evidence_and_valid_target():
    current = _current(model_name="M-100")
    utterance = "모델명은 R-200으로 수정해 주세요."
    source = {"user_action": "change_detail", "change_field": "model_name", "evidence": utterance}
    assert parse_action(SPEC, STATE, current, source, utterance) == source
    for bad in (
        {**source, "evidence": None},
        {**source, "evidence": "M-100"},  # previous state is not current evidence
        {**source, "evidence": " "},
        {**source, "change_field": "product_type"},  # missing target
        {**source, "change_field": ["model_name"]},
        {**source, "user_action": "provide_details"},
        {**source, "user_action": "confirm_details"},
        {**source, "extra": "x"},
    ):
        with pytest.raises(ValueError):
            parse_action(SPEC, STATE, current, bad, utterance)
    unknown = {"user_action": "unknown", "change_field": None, "evidence": None}
    assert parse_action(SPEC, STATE, current, unknown, utterance) == unknown


@pytest.mark.parametrize("wrong_context", ["state", "fields"])
def test_wrong_context_fails_closed(wrong_context):
    state = "invented" if wrong_context == "state" else STATE
    fields = {} if wrong_context == "fields" else _current()
    with pytest.raises(ValueError):
        build_action_schema(SPEC, state, fields)


def test_provide_uses_only_missing_fields_and_exact_source():
    current = _current(model_name="M-100", symptom="전원 꺼짐")
    utterance = "출장 서비스를 원하고 이번 주 목요일 저녁이 좋습니다."
    qualified = authorized_fields(SPEC, STATE, current, "provide_details", None)
    assert set(qualified) == set(SPEC.field_keys) - {"model_name", "symptom"}
    schema = build_delta_schema(SPEC, STATE, current, "provide_details", None)
    assert all(set(branch["required"]) == set(qualified) for branch in _branches(schema))
    items = _empty_delta(current)
    items["service_channel"] = _entry("onsite", "출장 서비스를 원하고")
    items["preferred_schedule"] = _entry("이번 주 목요일 저녁", "이번 주 목요일 저녁이 좋습니다.")
    proposed = parse_delta(SPEC, STATE, current, "provide_details", None, items, utterance)
    assert proposed == {
        "intent": SPEC.intent,
        "fields": {
            **dict.fromkeys(SPEC.field_keys),
            "service_channel": "onsite",
            "preferred_schedule": "이번 주 목요일 저녁",
        },
        "user_action": "provide_details",
        "change_field": None,
    }
    # No already collected value is reinserted into the native delta.
    assert proposed["fields"]["model_name"] is None
    assert (
        _validate_analysis(SPEC, proposed, conversation_state=STATE, current_fields=current)
        == proposed
    )
    assert current["model_name"] == "M-100"


@pytest.mark.parametrize(
    "variant",
    [
        "extra_field",
        "missing_field",
        "all_null",
        "invented_value",
        "invented_evidence",
        "wrong_enum",
        "absent_with_evidence",
        "present_without_evidence",
        "extra_entry_key",
        "wrong_type",
    ],
)
def test_invalid_delta_is_not_repaired(variant):
    current = _current(model_name="M-100")
    utterance = "출장 서비스를 원하고 이번 주 목요일 저녁이 좋습니다."
    items = _empty_delta(current)
    items["service_channel"] = _entry("onsite", "출장 서비스를 원하고")
    items["preferred_schedule"] = _entry("이번 주 목요일 저녁", "이번 주 목요일 저녁이 좋습니다.")
    if variant == "extra_field":
        items["model_name"] = _entry("M-100", "M-100")
    elif variant == "missing_field":
        del items["product_type"]
    elif variant == "all_null":
        items = _empty_delta(current)
    elif variant == "invented_value":
        items["preferred_schedule"] = _entry("이번 주 금요일", "이번 주 목요일 저녁")
    elif variant == "invented_evidence":
        items["preferred_schedule"] = _entry("이번 주 금요일", "이번 주 금요일")
    elif variant == "wrong_enum":
        items["service_channel"] = _entry("remote", "출장 서비스")
    elif variant == "absent_with_evidence":
        items["preferred_schedule"] = _entry(None, "이번 주 목요일 저녁")
    elif variant == "present_without_evidence":
        items["preferred_schedule"] = _entry("이번 주 목요일 저녁", None)
    elif variant == "extra_entry_key":
        items["preferred_schedule"]["normalized"] = "목요일"
    elif variant == "wrong_type":
        items["preferred_schedule"] = {"value": 3, "evidence": "이번 주 목요일 저녁"}
    with pytest.raises(ValueError):
        parse_delta(SPEC, STATE, current, "provide_details", None, items, utterance)


def test_change_requires_explicit_nonnull_replacement_but_native_equality_stays_mandatory():
    current = _current(model_name="M-100")
    utterance = "모델 번호를 R-200으로 바꿔 주세요."
    action = "change_detail"
    schema = build_delta_schema(SPEC, STATE, current, action, "model_name")
    assert set(schema["required"]) == {"model_name"}
    items = {"model_name": _entry("R-200", "R-200으로 바꿔 주세요")}
    proposed = parse_delta(SPEC, STATE, current, action, "model_name", items, utterance)
    assert (
        _validate_analysis(SPEC, proposed, conversation_state=STATE, current_fields=current)
        == proposed
    )
    with pytest.raises(ValueError, match="Null replacement"):
        parse_delta(SPEC, STATE, current, action, "model_name", {"model_name": _entry()}, utterance)
    # Source presence cannot establish a meaningful change; the original
    # validator rejects an identical replacement even if it is quoted.
    same = parse_delta(
        SPEC,
        STATE,
        current,
        action,
        "model_name",
        {"model_name": _entry("M-100", "M-100")},
        "M-100입니다.",
    )
    with pytest.raises(ValueError, match="new value"):
        _validate_analysis(SPEC, same, conversation_state=STATE, current_fields=current)


def test_control_actions_skip_generation_with_full_null_native_payload():
    current = _current(model_name="M-100")
    no_delta = parse_delta(SPEC, STATE, current, "unknown", None, None, "모르겠습니다.")
    assert no_delta["fields"] == dict.fromkeys(SPEC.field_keys)
    assert (
        _validate_analysis(SPEC, no_delta, conversation_state=STATE, current_fields=current)
        == no_delta
    )
    assert build_delta_schema(SPEC, STATE, current, "unknown", None)["properties"] == {}
    with pytest.raises(ValueError, match="skip"):
        parse_delta(SPEC, STATE, current, "unknown", None, {}, "모르겠습니다.")


def _parser_accepts(schema: dict[str, Any], instance: Any) -> bool:
    pytest.importorskip("lmformatenforcer")
    from lmformatenforcer import CharacterLevelParserConfig, JsonSchemaParser
    from lmformatenforcer.consts import COMPLETE_ALPHABET

    text = json.dumps(instance, ensure_ascii=False)
    config = CharacterLevelParserConfig(alphabet="".join(dict.fromkeys(COMPLETE_ALPHABET + text)))
    parser = JsonSchemaParser(schema, config=config)
    for char in text:
        if char not in parser.get_allowed_characters():
            return False
        parser = parser.add_character(char)
    return parser.can_end()


def test_actual_pinned_parser_constrains_action_and_delta_shapes():
    current = _current(model_name="M-100")
    action_schema = build_action_schema(SPEC, STATE, current)
    action = {"user_action": "provide_details", "change_field": None, "evidence": "출장 접수"}
    assert _parser_accepts(action_schema, action)
    assert not _parser_accepts(action_schema, {**action, "change_field": "model_name"})
    assert not _parser_accepts(
        action_schema, {**action, "user_action": "change_detail", "change_field": "symptom"}
    )
    delta_schema = build_delta_schema(SPEC, STATE, current, "provide_details", None)
    items = _empty_delta(current)
    assert not _parser_accepts(delta_schema, items)
    items["service_channel"] = _entry("onsite", "출장 접수")
    assert _parser_accepts(delta_schema, items)
    assert not _parser_accepts(delta_schema, {**items, "model_name": _entry("M-100", "M-100")})
    assert not _parser_accepts(delta_schema, {**items, "service_channel": _entry("onsite", None)})
    change_schema = build_delta_schema(SPEC, STATE, current, "change_detail", "model_name")
    assert _parser_accepts(change_schema, {"model_name": _entry("R-200", "R-200")})
    assert not _parser_accepts(change_schema, {"model_name": _entry()})
