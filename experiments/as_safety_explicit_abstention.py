"""Controlled explicit-abstention encoding for filtered event selection.

The original filtered view, candidate IDs, group IDs and occurrence labels
remain unchanged. Only the representation of a group's abstention differs.
This development adapter must not treat absent/invalid output as abstention.
"""

from __future__ import annotations

import json

from experiments.as_safety_filtered_group_selection import (
    build_filtered_request,
    validate_filtered_events,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.source_lattice import SourceLattice

ABSTENTION = "NONE"
# Match the entire instruction suffix; a source quote may contain the literal
# word 'null', which must remain intact in this controlled comparison.
_NULL_INSTRUCTIONS = (
    "각 그룹에서 위험 현상과 발생 판단을 담은 "
    "짧고 온전한 구절 하나 또는 null을 선택하세요. "
    "일반 고장·동작 불량·수리 요청·구체적인 위험이 없는 질문 또는 "
    "이미 다른 그룹에서 선택한 같은 사건은 null입니다. "
    "다른 제품의 위험도 포함하세요. 실제 발생=observed, "
    "발생 불확실=uncertain, 위험을 가정·부정하거나 해결된 과거 위험=nonoccurring입니다. "
    "단순 고장은 nonoccurring이 아니라 null입니다. "
    "모든 그룹 키를 빠짐없이 JSON 객체에 넣고 각 값은 "
    '"후보ID:발생구분" 문자열 또는 null로만 반환하세요.'
)
_NONE_INSTRUCTIONS = _NULL_INSTRUCTIONS.replace("null", '"NONE"')


def build_explicit_abstention_request(
    message: str, lattice: SourceLattice, gate_labels: dict[str, str]
) -> dict | None:
    """Replace only null abstention branches and instruction literals."""
    view = build_filtered_request(message, lattice, gate_labels)
    if view is None:
        return None
    content = view["messages"][1]["content"]
    suffix = "\n\n" + _NULL_INSTRUCTIONS
    if not content.endswith(suffix):
        raise ValidationError("abstention_prompt_format_invalid", "groups")
    view["messages"][1]["content"] = content[: -len(suffix)] + "\n\n" + _NONE_INSTRUCTIONS
    for group_id, schema in view["schema"]["properties"].items():
        branches = schema.get("anyOf")
        if (
            type(branches) is not list
            or len(branches) != 2
            or branches[0] != {"type": "null"}
            or set(branches[1]) != {"enum"}
            or ABSTENTION in branches[1]["enum"]
        ):
            raise ValidationError("abstention_schema_format_invalid", group_id)
        # Keep both branches, their order, and all non-null values unchanged.
        branches[0] = {"enum": [ABSTENTION]}
    return view


def validate_explicit_abstention_events(
    raw: str, message: str, lattice: SourceLattice, gate_labels: dict[str, str]
) -> dict:
    """Decode exact NONE literals; reuse original strict source-span checks."""
    payload = parse_model_json(raw)
    if type(payload) is not dict:
        raise ValidationError("group_fields_invalid", "groups")
    for group_id, value in payload.items():
        if type(value) is not str:
            raise ValidationError("group_selection_invalid", group_id)
    # The original filtered validator verifies the group keys, candidate
    # membership and occurrence. No other string is silently decoded as null.
    decoded = {key: None if value == ABSTENTION else value for key, value in payload.items()}
    return validate_filtered_events(
        json.dumps(decoded, ensure_ascii=False), message, lattice, gate_labels
    )
