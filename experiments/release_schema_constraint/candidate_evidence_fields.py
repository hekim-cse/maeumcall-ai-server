"""Build and validate candidate-specific source selection for the EV16 comparison."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.hierarchy_fields import (
    _CRITERIA,
    hierarchy_schema,
    parse_hierarchy_decisions,
)
from experiments.release_schema_constraint.role_commitment_fields import role_commitment_messages

_STAGES = ("fit", "certainty")
_SELECTION_INSTRUCTIONS = {
    "fit": "해당 필드와 제안 값을 연결하는 원문 단위 번호를 선택한다.",
    "certainty": "제안 값을 이 필드에 현재 반영하기로 결정한 표현의 원문 단위 번호를 선택한다.",
}


def _check_stage(stage: str) -> None:
    if stage not in _STAGES:
        raise ValueError("Expected fit or certainty stage")


def _unit_ids(units: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    if not isinstance(units, (list, tuple)) or not units:
        raise ValueError("Expected numbered utterance units")
    for expected, unit in enumerate(units, 1):
        if (
            not isinstance(unit, Mapping)
            or type(unit.get("id")) is not int
            or unit["id"] != expected
        ):
            raise ValueError("Utterance unit IDs must be contiguous in source order")
    return tuple(str(unit["id"]) for unit in units)


def project_units(
    units: Sequence[Mapping[str, Any]], user_message: str
) -> list[dict[str, str | int]]:
    """Keep exact source slices and their order. Only whitespace may separate slices."""
    if not isinstance(user_message, str):
        raise ValueError("Expected exact utterance text")
    ids = _unit_ids(units)
    previous_end = 0
    projected = []
    for identifier, unit in zip(ids, units, strict=True):
        start, end, text = unit.get("start"), unit.get("end"), unit.get("text")
        if not (
            type(start) is type(end) is int
            and previous_end <= start < end <= len(user_message)
            and isinstance(text, str)
            and bool(text.strip())
            and text == user_message[start:end]
            and not user_message[previous_end:start].strip()
        ):
            raise ValueError("Numbered units must cover the utterance without changing its text")
        projected.append({"id": identifier, "start": start, "end": end, "text": text})
        previous_end = end
    if user_message[previous_end:].strip():
        raise ValueError("Numbered units omit utterance text")
    return projected


def build_messages(
    operation: str,
    state: str,
    prior_fields: Mapping[str, Any],
    user_message: str,
    proposals: Mapping[str, Mapping[str, Any]],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    select: bool,
) -> list[dict[str, str]]:
    """Share the RC16 rubric and source context across all four conditions."""
    _check_stage(stage)
    messages = role_commitment_messages(
        operation, state, prior_fields, user_message, proposals, stage, focused=True
    )
    numbered = project_units(units, user_message)
    for proposal in proposals.values():
        source = proposal["source"]
        if not any(
            unit["start"] <= source["start"] < source["end"] <= unit["end"] for unit in numbered
        ):
            raise ValueError("Candidate occurrence must belong to one numbered utterance unit")
    criteria_boundary = f"\n{_CRITERIA}\n"
    data, stage_instruction = messages[1]["content"].rsplit(criteria_boundary, 1)
    if select:
        # Keep each semantic criterion and replace only what the model returns.
        stage_instruction = (
            stage_instruction.replace("문자열 1을 출력한다", "근거 번호를 선택한다")
            .replace("문자열 0을 출력한다", "null을 출력한다")
            .replace("1이다", "근거 번호를 선택한다")
            .replace("0이다", "null이다")
        )
        stage_instruction += (
            f" {_SELECTION_INSTRUCTIONS[stage]}"
            " 공통 판정 기준의 1과 0은 판정의 뜻이다."
            " 최종 JSON에서 근거가 있으면 번호를 문자열로, 해당 근거가 없으면 null을 출력한다."
            " 다른 문장이 '그 이름'처럼 제안 값의 정확한 원문 위치를 분명히 가리키면"
            " 그 문장도 근거가 될 수 있다. 다른 위치의 같은 표기나 다른 활동의 표현은 고르지 않는다."
            " 설명이나 새 필드는 출력하지 않는다."
        )
    messages[1]["content"] = (
        f"{data}\n번호가 붙은 현재 발화 단위:\n{json.dumps(numbered, ensure_ascii=False)}"
        f"{criteria_boundary}{stage_instruction}"
    )
    return messages


def build_schema(
    proposals: Mapping[str, Any],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    select: bool,
) -> dict[str, Any]:
    _check_stage(stage)
    schema = hierarchy_schema(proposals, stage)
    if select:
        ids = _unit_ids(units)
        schema["properties"] = {
            key: {"anyOf": [{"type": "string", "enum": list(ids)}, {"type": "null"}]}
            for key in schema["required"]
        }
    return schema


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate evidence response key")
        result[key] = value
    return result


def parse_response(
    raw: str,
    proposals: Mapping[str, Any],
    stage: str,
    *,
    units: Sequence[Mapping[str, Any]],
    select: bool,
) -> tuple[dict[str, str], dict[str, str | None] | None]:
    """Parse selected unit IDs strictly. An explicit null is a valid negative."""
    _check_stage(stage)
    if not select:
        return parse_hierarchy_decisions(raw, proposals, stage), None
    if not isinstance(raw, str):
        raise ValueError("Evidence response must be JSON text")
    keys = hierarchy_schema(proposals, stage)["required"]
    ids = _unit_ids(units)
    payload = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(payload, dict) or set(payload) != set(keys):
        raise ValueError("Evidence response must match exact proposed field keys")
    if any(
        value is not None and (not isinstance(value, str) or value not in ids)
        for value in payload.values()
    ):
        raise ValueError("Evidence must be a valid numbered unit ID or null")
    return (
        {field: "0" if payload[field] is None else "1" for field in keys},
        {field: payload[field] for field in keys},
    )
