"""Staged, source-grounded contracts for a development-only Kanana experiment.

These helpers never classify an utterance with heuristics or modify prior state.
An exact quote proves source presence, not semantic equivalence or safety.  The
caller must still run the existing native extraction validator on the payload.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from llm.structured_output import require_exact_keys
from services.flow.service_workflow.contracts import (
    MAX_WORKFLOW_FIELD_LENGTH,
    FieldContract,
    ServiceWorkflowSpec,
)
from services.flow.service_workflow.structured_contract import (
    build_service_workflow_turn_contract,
)

Schema = dict[str, Any]


def _object(properties: Mapping[str, Schema]) -> Schema:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(properties),
        "additionalProperties": False,
    }


def _enum(values: tuple[str, ...] | list[str]) -> Schema:
    if not values:
        raise ValueError("Cannot encode an empty enum")
    return {"type": "string", "enum": sorted(set(values))}


def _null() -> Schema:
    return {"type": "null"}


def _text(*, max_length: int | None = None) -> Schema:
    shape: Schema = {"type": "string", "minLength": 1}
    if max_length is not None:
        shape["maxLength"] = max_length
    return shape


def _union(branches: list[Schema]) -> Schema:
    if not branches:
        raise ValueError("No feasible branch for current workflow context")
    return branches[0] if len(branches) == 1 else {"anyOf": branches}


def _validate_context(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
) -> frozenset[str]:
    if set(current_fields) != set(spec.field_keys):
        raise ValueError("current_fields must match workflow field keys")
    if any(value is not None and not isinstance(value, str) for value in current_fields.values()):
        raise ValueError("current_fields must contain only strings or null")
    if state not in spec.actions_by_state:
        raise ValueError("Unsupported workflow conversation state")
    return spec.actions_by_state[state]


def _present_evidence(quote: Any, user_message: str) -> str:
    # Do not normalize, infer, repair, or search other turns for a match.
    if not isinstance(quote, str) or not quote.strip() or quote not in user_message:
        raise ValueError("Evidence must be a nonblank exact current-utterance substring")
    return quote


def authorized_fields(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
    action: str,
    change_field: str | None,
) -> tuple[str, ...]:
    """Compute only the field keys stage two is permitted to extract."""
    allowed = _validate_context(spec, state, current_fields)
    if not isinstance(action, str) or action not in allowed:
        raise ValueError("user_action is not allowed in this workflow state")

    turn = build_service_workflow_turn_contract(spec)
    rule = turn.action_field_contract[action]
    if action == turn.provide_action:
        if change_field is not None:
            raise ValueError("change_field must be null for provide_details")
        missing = tuple(
            key
            for key in spec.field_keys
            if key in rule.allowed_fields and current_fields[key] is None
        )
        if not missing:
            raise ValueError("provide_details cannot extract already collected fields")
        return missing
    if action == turn.change_action:
        if (
            not isinstance(change_field, str)
            or change_field not in rule.allowed_fields
            or current_fields[change_field] is None
        ):
            raise ValueError("change_detail must target exactly one previously collected field")
        return (change_field,)
    if action not in turn.control_actions or change_field is not None:
        raise ValueError("Control actions must not specify a change_field")
    return ()


def build_action_schema(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
) -> Schema:
    """Build an action-only grammar from the live state and field occupancy."""
    allowed = _validate_context(spec, state, current_fields)
    turn = build_service_workflow_turn_contract(spec)
    branches: list[Schema] = []
    for action in sorted(allowed):
        targets: tuple[str | None, ...]
        if action == turn.change_action:
            targets = tuple(
                key
                for key in spec.field_keys
                if key in turn.action_field_contract[action].allowed_fields
                and current_fields[key] is not None
            )
        else:
            targets = (None,)
        for target in targets:
            try:
                authorized_fields(spec, state, current_fields, action, target)
            except ValueError:
                # A structurally permitted state action can still be infeasible
                # for the actual field occupancy (e.g. all fields collected).
                continue
            evidence = _union([_text(), _null()]) if action == "unknown" else _text()
            branches.append(
                _object(
                    {
                        "user_action": _enum([action]),
                        "change_field": _enum([target]) if target is not None else _null(),
                        "evidence": evidence,
                    }
                )
            )
    return _union(branches)


def parse_action(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
    parsed: Any,
    user_message: str,
) -> dict[str, Any]:
    """Validate action/target compatibility and evidence from this utterance."""
    if not isinstance(parsed, dict):
        raise ValueError("Action result must be an object")
    require_exact_keys(parsed, {"user_action", "change_field", "evidence"})
    action, target, evidence = parsed["user_action"], parsed["change_field"], parsed["evidence"]
    authorized_fields(spec, state, current_fields, action, target)
    if evidence is not None or action != "unknown":
        _present_evidence(evidence, user_message)
    return {"user_action": action, "change_field": target, "evidence": evidence}


def _present_entry(field: FieldContract) -> Schema:
    value = (
        _enum([option.value for option in field.options])
        if field.options
        else _text(max_length=MAX_WORKFLOW_FIELD_LENGTH)
    )
    return _object({"value": value, "evidence": _text()})


def _absent_entry() -> Schema:
    return _object({"value": _null(), "evidence": _null()})


def build_delta_schema(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
    action: str,
    change_field: str | None,
) -> Schema:
    """Build a grammar containing only the fields allowed by stage one.

    A provide action must emit at least one grounded value.  This candidate
    deliberately excludes a null change target (intentional field reset or
    recollection is outside scope), to avoid clearing state based solely on
    action-stage classification.  Controls require no model extraction.
    """
    eligible = authorized_fields(spec, state, current_fields, action, change_field)
    fields = {field.key: field for field in spec.fields}
    if not eligible:
        return _object({})
    present = {key: _present_entry(fields[key]) for key in eligible}
    if action == "change_detail":
        return _object(present)
    nullable = {key: _union([present[key], _absent_entry()]) for key in eligible}
    # One explicitly nonnull entry in each branch; all others may be null.
    # This enforces require_any without an exponential subset enumeration.
    return _union([_object({**nullable, key: present[key]}) for key in eligible])


def parse_delta(
    spec: ServiceWorkflowSpec,
    state: str,
    current_fields: Mapping[str, str | None],
    action: str,
    change_field: str | None,
    parsed: Any,
    user_message: str,
) -> dict[str, Any]:
    """Validate source evidence then assemble the unmodified native delta shape.

    The native validator remains mandatory for domain semantics, including
    equality with the previously collected value and the action-field contract.
    Evidence-backed enum classification is a model judgment; exact quote
    containment alone cannot prove that the enum is the correct interpretation.
    """
    eligible = authorized_fields(spec, state, current_fields, action, change_field)
    native_fields: dict[str, str | None] = dict.fromkeys(spec.field_keys)
    if not eligible:
        if parsed is not None:
            raise ValueError("Control actions must skip the delta stage")
    else:
        if not isinstance(parsed, dict):
            raise ValueError("Delta result must be an object")
        require_exact_keys(parsed, set(eligible))
        field_contracts = {field.key: field for field in spec.fields}
        for key in eligible:
            entry = parsed[key]
            if not isinstance(entry, dict):
                raise ValueError("Delta field entry must contain value and evidence")
            require_exact_keys(entry, {"value", "evidence"})
            value, evidence = entry["value"], entry["evidence"]
            if value is None:
                if evidence is not None:
                    raise ValueError("An absent field must have null evidence")
                if action == "change_detail":
                    raise ValueError("Null replacement is outside this experimental candidate")
                continue
            if (
                not isinstance(value, str)
                or not value.strip()
                or len(value) > MAX_WORKFLOW_FIELD_LENGTH
            ):
                raise ValueError("Delta value must be a nonblank in-range string")
            source = _present_evidence(evidence, user_message)
            field = field_contracts[key]
            if field.options:
                if value not in {option.value for option in field.options}:
                    raise ValueError("Delta enum value is outside the field contract")
            elif value not in source:
                raise ValueError("Free-text delta value must be an exact source span")
            native_fields[key] = value
        if not any(native_fields[key] is not None for key in eligible):
            raise ValueError("Field-extraction action requires at least one grounded value")
    return {
        "intent": spec.intent,
        "fields": native_fields,
        "user_action": action,
        "change_field": change_field,
    }
