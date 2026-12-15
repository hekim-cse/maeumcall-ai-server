"""EV16 evidence selection with crossed display and absence representations."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint import candidate_evidence_fields as ev
from experiments.release_schema_constraint.hierarchy_fields import _CRITERIA

NO_EVIDENCE = "근거 없음"
_MENU_HEADER = "\n번호가 붙은 현재 발화 단위:\n"
_CRITERIA_BOUNDARY = f"\n{_CRITERIA}\n"


def build_messages(
    operation: str,
    state: str,
    prior_fields: Mapping[str, Any],
    user_message: str,
    proposals: Mapping[str, Mapping[str, Any]],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    reverse: bool,
    explicit_none: bool,
) -> list[dict[str, str]]:
    """Keep EV16 text and mutate only the rendered menu and output spelling."""
    messages = ev.build_messages(
        operation, state, prior_fields, user_message, proposals, stage, units=units, select=True
    )
    context, instructions = messages[1]["content"].rsplit(_CRITERIA_BOUNDARY, 1)
    if reverse:
        utterance, menu = context.rsplit(_MENU_HEADER, 1)
        context = utterance + _MENU_HEADER + json.dumps(json.loads(menu)[::-1], ensure_ascii=False)
    if explicit_none:
        instructions = instructions.replace("null", json.dumps(NO_EVIDENCE, ensure_ascii=False))
    messages[1]["content"] = context + _CRITERIA_BOUNDARY + instructions
    return messages


def build_schema(
    proposals: Mapping[str, Any],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    reverse: bool,
    explicit_none: bool,
) -> dict[str, Any]:
    """Keep canonical ID order and the absence branch's position fixed."""
    schema = ev.build_schema(proposals, stage, units=units, select=True)
    if explicit_none:
        for prop in schema["properties"].values():
            prop["anyOf"][1] = {"type": "string", "enum": [NO_EVIDENCE]}
    return schema


def parse_response(
    raw: str,
    proposals: Mapping[str, Any],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    reverse: bool,
    explicit_none: bool,
) -> tuple[dict[str, str], dict[str, str | None]]:
    """Normalize valid absence spellings, without converting contract failures."""
    schema = build_schema(
        proposals, stage, units=units, reverse=reverse, explicit_none=explicit_none
    )
    if not isinstance(raw, str):
        raise ValueError("Evidence response must be JSON text")
    keys = schema["required"]
    payload = json.loads(raw, object_pairs_hook=ev._unique_object)
    if not isinstance(payload, dict) or set(payload) != set(keys):
        raise ValueError("Evidence response must match exact proposed field keys")
    ids = ev._unit_ids(units)
    absent = NO_EVIDENCE if explicit_none else None
    if any(value != absent and value not in ids for value in payload.values()):
        raise ValueError(
            "Evidence must be a valid numbered unit ID or the configured absence value"
        )
    evidence = {field: None if payload[field] == absent else payload[field] for field in keys}
    return {field: "0" if value is None else "1" for field, value in evidence.items()}, evidence
