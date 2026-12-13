"""Build experimental JSON schemas exclusively from live service contracts.

The shape-only arm requires keys, types, intent and state-action enums.  The
conditioned arm additionally enforces action/field relationships.  Neither
arm substitutes for the production validator or authenticates extracted values.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from llm.structured_output import ActionFieldRule
from services.flow.cityhall.contracts import (
    BULKY_WASTE_SPEC,
    PASSPORT_SPEC,
    RESIDENT_CERTIFICATE_SPEC,
)
from services.flow.delivery.contracts import (
    DELIVERY_DELAY_SPEC,
    ORDER_CHANGE_SPEC,
    REFUND_REDELIVERY_SPEC,
)
from services.flow.professor.absence import llm_structured as absence
from services.flow.professor.appointment import llm_structured as appointment
from services.flow.professor.assignment import llm_structured as assignment
from services.flow.reservation.common.structured_contract import (
    HOSPITAL_ALTERNATIVE_SELECTION_STATES,
    STANDARD_ALTERNATIVE_SELECTION_STATES,
)
from services.flow.reservation.hair_salon import llm_structured as hair_salon
from services.flow.reservation.hospital import llm_structured as hospital
from services.flow.reservation.restaurant import llm_structured as restaurant
from services.flow.reservation.study_room import llm_structured as study_room
from services.flow.service_workflow.contracts import (
    MAX_WORKFLOW_FIELD_LENGTH,
    ServiceWorkflowSpec,
)
from services.flow.service_workflow.structured_contract import build_service_workflow_turn_contract
from services.flow.support.contracts import (
    NETWORK_CALL_SPEC,
    PLAN_CONTRACT_SPEC,
    SERVICE_REQUEST_SPEC,
)

Schema = dict[str, Any]
_UNSET = object()


def _object(properties: Mapping[str, Schema]) -> Schema:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(properties),
        "additionalProperties": False,
    }


def _enum(values: Collection[str]) -> Schema:
    if not values:
        raise ValueError("An empty enum would make decoding impossible")
    return {"type": "string", "enum": sorted(set(values))}


def _null() -> Schema:
    return {"type": "null"}


def _text(*, max_length: int | None = None) -> Schema:
    shape: Schema = {"type": "string", "minLength": 1}
    if max_length is not None:
        shape["maxLength"] = max_length
    return shape


def _nullable(nonnull: Schema | None) -> Schema:
    return {"anyOf": [nonnull, _null()]} if nonnull is not None else _null()


def _union(branches: list[Schema]) -> Schema:
    if not branches:
        raise ValueError("No feasible action branches for the runtime contract")
    return branches[0] if len(branches) == 1 else {"anyOf": branches}


@dataclass(frozen=True)
class _FlatSpec:
    defaults: Mapping[str, Any]
    actions_by_state: Mapping[str, frozenset[str]]
    rules: Mapping[str, ActionFieldRule]
    field_names: frozenset[str]
    alternative_states: frozenset[str] = frozenset()
    allows_null_intent: bool = False


_FLAT = {
    "hospital_extraction": _FlatSpec(
        hospital.DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        hospital.HOSPITAL_ACTIONS_BY_STATE,
        hospital.HOSPITAL_ACTION_FIELD_CONTRACT,
        hospital.HOSPITAL_FIELD_NAMES,
        HOSPITAL_ALTERNATIVE_SELECTION_STATES,
        allows_null_intent=True,
    ),
    "restaurant_extraction": _FlatSpec(
        restaurant.DEFAULT_RESTAURANT_STRUCTURED_RESULT,
        restaurant.RESTAURANT_ACTIONS_BY_STATE,
        restaurant.RESTAURANT_ACTION_FIELD_CONTRACT,
        restaurant.RESTAURANT_FIELD_NAMES,
        STANDARD_ALTERNATIVE_SELECTION_STATES,
    ),
    "hair_salon_extraction": _FlatSpec(
        hair_salon.DEFAULT_HAIR_SALON_STRUCTURED_RESULT,
        hair_salon.HAIR_SALON_ACTIONS_BY_STATE,
        hair_salon.HAIR_SALON_ACTION_FIELD_CONTRACT,
        hair_salon.HAIR_SALON_FIELD_NAMES,
        STANDARD_ALTERNATIVE_SELECTION_STATES,
    ),
    "study_room_extraction": _FlatSpec(
        study_room.DEFAULT_STUDY_ROOM_STRUCTURED_RESULT,
        study_room.STUDY_ROOM_ACTIONS_BY_STATE,
        study_room.STUDY_ROOM_ACTION_FIELD_CONTRACT,
        study_room.STUDY_ROOM_FIELD_NAMES,
        STANDARD_ALTERNATIVE_SELECTION_STATES,
    ),
    "professor_absence_extraction": _FlatSpec(
        absence.DEFAULT_ABSENCE_STRUCTURED_RESULT,
        absence.PROFESSOR_ABSENCE_ACTIONS_BY_STATE,
        absence.PROFESSOR_ABSENCE_ACTION_FIELD_CONTRACT,
        absence.PROFESSOR_ABSENCE_FIELD_NAMES,
    ),
    "professor_appointment_extraction": _FlatSpec(
        appointment.DEFAULT_APPOINTMENT_STRUCTURED_RESULT,
        appointment.PROFESSOR_APPOINTMENT_ACTIONS_BY_STATE,
        appointment.PROFESSOR_APPOINTMENT_ACTION_FIELD_CONTRACT,
        appointment.PROFESSOR_APPOINTMENT_FIELD_NAMES,
    ),
    "professor_assignment_extraction": _FlatSpec(
        assignment.DEFAULT_ASSIGNMENT_STRUCTURED_RESULT,
        assignment.PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE,
        assignment.PROFESSOR_ASSIGNMENT_ACTION_FIELD_CONTRACT,
        assignment.PROFESSOR_ASSIGNMENT_FIELD_NAMES,
    ),
}
_WORKFLOW = {
    f"{spec.graph_name}_extraction": spec
    for spec in (
        ORDER_CHANGE_SPEC,
        DELIVERY_DELAY_SPEC,
        REFUND_REDELIVERY_SPEC,
        PASSPORT_SPEC,
        RESIDENT_CERTIFICATE_SPEC,
        BULKY_WASTE_SPEC,
        NETWORK_CALL_SPEC,
        PLAN_CONTRACT_SPEC,
        SERVICE_REQUEST_SPEC,
    )
}
SUPPORTED_OPERATIONS = frozenset({*_FLAT, *_WORKFLOW, "registered_scenario_turn"})


def _actions(actions_by_state: Mapping[str, frozenset[str]], state: str | None) -> frozenset[str]:
    if state is None or state not in actions_by_state:
        raise ValueError(f"Unsupported extraction state: {state!r}")
    return actions_by_state[state]


def _field_branches(
    possible: Mapping[str, Schema | None], rule: ActionFieldRule
) -> list[dict[str, Schema]]:
    """Represent allowed/required fields and require-any with a linear union."""
    eligible = {
        key
        for key, nonnull in possible.items()
        if nonnull is not None and key in rule.allowed_fields
    }
    if not rule.required_fields <= eligible:
        return []
    base = {
        key: (_nullable(nonnull) if key in eligible else _null())
        for key, nonnull in possible.items()
    }
    for key in rule.required_fields:
        nonnull = possible[key]
        assert nonnull is not None
        base[key] = nonnull
    if not rule.require_any or rule.required_fields:
        return [base]
    # At least one eligible field is guaranteed non-null, without enumerating
    # every possible subset of fields.  The domain validator still checks trim.
    branches: list[dict[str, Schema]] = []
    for key in sorted(eligible):
        nonnull = possible[key]
        assert nonnull is not None
        branches.append({**base, key: nonnull})
    return branches


def _flat_schema(
    flat: _FlatSpec,
    state: str | None,
    alternative_times: Sequence[str] | None,
    *,
    conditioned: bool,
) -> Schema:
    allowed_actions = _actions(flat.actions_by_state, state)
    if set(flat.defaults) != {*flat.field_names, "intent", "user_action"}:
        raise ValueError("Default extraction keys no longer match the live field contract")
    default_intent = flat.defaults["intent"]
    intent = _enum(["reservation" if flat.allows_null_intent else default_intent])
    if flat.allows_null_intent:
        intent = _nullable(intent)
    possible: dict[str, Schema | None] = {
        name: _text() for name in flat.defaults if name in flat.field_names
    }
    if "selected_time" in possible:
        # No branch can invent a server-offered alternative.
        offered = tuple(alternative_times or ())
        if any(not isinstance(value, str) or not value.strip() for value in offered):
            raise ValueError("Alternative times must be nonblank strings")
        possible["selected_time"] = (
            _enum(offered) if state in flat.alternative_states and offered else None
        )

    def complete(fields: Mapping[str, Schema], actions: Collection[str]) -> Schema:
        choices = {"intent": intent, "user_action": _enum(actions), **fields}
        return _object({name: choices[name] for name in flat.defaults})

    if not conditioned:
        return complete({key: _nullable(value) for key, value in possible.items()}, allowed_actions)
    branches = []
    for action in sorted(allowed_actions):
        for fields in _field_branches(possible, flat.rules[action]):
            branches.append(complete(fields, [action]))
    return _union(branches)


def _workflow_schema(
    spec: ServiceWorkflowSpec,
    state: str | None,
    current_fields: Mapping[str, str | None] | None,
    *,
    conditioned: bool,
) -> Schema:
    allowed_actions = _actions(spec.actions_by_state, state)
    possible = {
        field.key: (
            _enum([option.value for option in field.options])
            if field.options
            else _text(max_length=MAX_WORKFLOW_FIELD_LENGTH)
        )
        for field in spec.fields
    }

    def complete(fields: Mapping[str, Schema], actions: Collection[str], change: Schema) -> Schema:
        return _object(
            {
                "intent": _enum([spec.intent]),
                "fields": _object(fields),
                "user_action": _enum(actions),
                "change_field": change,
            }
        )

    if not conditioned:
        return complete(
            {key: _nullable(value) for key, value in possible.items()},
            allowed_actions,
            _nullable(_enum(spec.field_keys)),
        )
    if current_fields is None:
        if state != "greeting":
            raise ValueError("Conditioned workflow schema requires actual current fields")
        current_fields = dict.fromkeys(spec.field_keys)
    if set(current_fields) != set(spec.field_keys) or any(
        value is not None and not isinstance(value, str) for value in current_fields.values()
    ):
        raise ValueError("Current fields must match the workflow field contract")
    turn = build_service_workflow_turn_contract(spec)
    branches = []
    for action in sorted(allowed_actions):
        rule = turn.action_field_contract[action]
        if action == turn.change_action:
            for target in spec.field_keys:
                if current_fields[target] is None:
                    continue
                target_schema = possible[target]
                # Finite options let us exclude an identical replacement; the
                # free-text equality check remains in the production validator.
                if "enum" in target_schema:
                    alternatives = set(target_schema["enum"]) - {current_fields[target]}
                    replacement = _enum(alternatives) if alternatives else None
                else:
                    replacement = target_schema
                fields = {
                    key: _nullable(replacement) if key == target else _null()
                    for key in spec.field_keys
                }
                branches.append(complete(fields, [action], _enum([target])))
        else:
            eligible: dict[str, Schema | None] = {
                key: (
                    None
                    if action == turn.provide_action and current_fields[key] is not None
                    else value
                )
                for key, value in possible.items()
            }
            for fields in _field_branches(eligible, rule):
                branches.append(complete(fields, [action], _null()))
    return _union(branches)


def build_schema(
    operation: str,
    conversation_state: str | None,
    scenario_state: Mapping[str, Any] | None = None,
    *,
    conditioned: bool,
    current_fields: Mapping[str, str | None] | None = None,
    alternative_times: Sequence[str] | None | object = _UNSET,
) -> Schema:
    """Return a fresh schema; no data labels or previous model outputs are used.

    Prefer the actual analyzer's validator closure context. The optional
    scenario snapshot is a fallback where the experiment has no closure value.
    """
    state = scenario_state or {}
    if conversation_state is None:
        conversation_state = state.get("conversation_state")
    if alternative_times is _UNSET:
        alternative_times = state.get("alternative_times")
    if operation in _FLAT:
        if alternative_times is not None and (not isinstance(alternative_times, (list, tuple))):
            raise ValueError("Alternative times must be a list or tuple")
        return _flat_schema(
            _FLAT[operation], conversation_state, alternative_times, conditioned=conditioned
        )
    if operation in _WORKFLOW:
        if current_fields is None:
            current_fields = state.get("fields")
        return _workflow_schema(
            _WORKFLOW[operation],
            conversation_state,
            current_fields,
            conditioned=conditioned,
        )
    if operation == "registered_scenario_turn":
        # This intentionally does not infer the appropriate action from user
        # utterance or impose semantic requirements absent from the validator.
        return _object(
            {
                "action": _enum(["continue", "end"]),
                "response": _text(),
                "etiquette_tip": _nullable(_text()),
            }
        )
    raise ValueError(f"Unsupported schema comparison operation: {operation!r}")
