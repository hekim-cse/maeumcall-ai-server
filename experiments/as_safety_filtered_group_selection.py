"""Strict-subset clause gate for development-only paired group selection.

Retaining a clause means possible hazard mention, never a safety or occurrence
judgment. The filtered arm exposes a subset of the control arm's visible
candidate groups, preserving the original P/G IDs and source coordinates.
"""

from __future__ import annotations

import json

from experiments.as_safety_grouped_event_selection import (
    EventGroup,
    group_event_candidates,
    grouped_event_messages,
    grouped_event_schema,
    validate_grouped_events,
)
from experiments.as_safety_hazard_presence_gate import (
    HAZARD_MENTION,
    ORDINARY,
    STATUSES,
    lexical_gate,
    numbered_clauses,
)
from experiments.as_safety_inventory_selection import _checked_lookup
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceLattice


def retained_clause_indices(message: str, gate_labels: dict[str, str]) -> frozenset[int]:
    """Union lexical mentions and the model's mention/uncertain decisions.

    A malformed/incomplete gate is not an empty prediction: reject it. The
    caller must not treat an exception or an empty candidate view as safe.
    """
    clauses = numbered_clauses(message)
    if type(gate_labels) is not dict or set(gate_labels) != set(clauses):
        raise ValidationError("clause_fields_invalid", "clauses")
    for key in clauses:
        value = gate_labels[key]
        if type(value) is not str or value not in STATUSES:
            raise ValidationError("clause_status_invalid", key)
    lexical = lexical_gate(message)
    return frozenset(
        index
        for index, key in enumerate(clauses, 1)
        if lexical[key] == HAZARD_MENTION or gate_labels[key] != ORDINARY
    )


def _format_group(group: EventGroup) -> str:
    options = " / ".join(f"{candidate.id}={candidate.quote}" for candidate in group.candidates)
    return f"{group.id} [문장 {group.clause_index}, 끝 {group.end}]: {options}"


def _groups_for(message: str, lattice: SourceLattice, gate_labels: dict[str, str]):
    _checked_lookup(message, lattice)
    retained = retained_clause_indices(message, gate_labels)
    all_groups = group_event_candidates(lattice)
    return all_groups, tuple(g for g in all_groups if g.clause_index in retained)


def build_filtered_request(
    message: str, lattice: SourceLattice, gate_labels: dict[str, str]
) -> dict | None:
    """Expose only retained groups while preserving source context and control IDs.

    ``None`` means no visible candidate after filtering, not a safety decision;
    callers must record an explicit abstention without making a model call.
    No candidates from the truncated baseline tail are replenished. If all
    groups are retained the actual request messages and schema are identical
    to the baseline. Otherwise only the exact group-list block and schema
    group fields differ; fail closed if the existing prompt format changes.
    """
    all_groups, groups = _groups_for(message, lattice, gate_labels)
    if not groups:
        return None
    group_ids = tuple(group.id for group in groups)
    retained_id_set = {candidate.id for group in groups for candidate in group.candidates}
    candidate_ids = tuple(c.id for c in lattice.candidates if c.id in retained_id_set)
    messages = grouped_event_messages(message, lattice)
    schema = grouped_event_schema(lattice)
    if groups == all_groups:
        return {
            "messages": messages,
            "schema": schema,
            "group_ids": group_ids,
            "candidate_ids": candidate_ids,
        }

    # Verify the complete existing prefix + block, rather than searching for
    # delimiter-looking text that might occur in a source clause or candidate.
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    prefix = f"번호 문장:\n{clauses}\n\n그룹별 원문 후보:\n"
    full_block = "\n".join(_format_group(group) for group in all_groups)
    expected_prefix = prefix + full_block + "\n\n"
    content = messages[1]["content"]
    if not content.startswith(expected_prefix):
        raise ValidationError("group_prompt_format_invalid", "groups")
    messages[1]["content"] = (
        prefix
        + "\n".join(_format_group(group) for group in groups)
        + "\n\n"
        + content[len(expected_prefix) :]
    )
    if schema["required"] != [g.id for g in all_groups] or set(schema["properties"]) != {
        g.id for g in all_groups
    }:
        raise ValidationError("group_schema_format_invalid", "groups")
    schema["required"] = list(group_ids)
    schema["properties"] = {key: schema["properties"][key] for key in group_ids}
    return {
        "messages": messages,
        "schema": schema,
        "group_ids": group_ids,
        "candidate_ids": candidate_ids,
    }


def validate_filtered_events(
    raw: str, message: str, lattice: SourceLattice, gate_labels: dict[str, str]
) -> dict:
    """Reject excluded group keys, then reuse the original exact-span validator."""
    all_groups, groups = _groups_for(message, lattice, gate_labels)
    if not groups:
        raise ValidationError("filtered_groups_empty", "groups")
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != {g.id for g in groups}:
        raise ValidationError("group_fields_invalid", "groups")
    # The full validator still checks exact enum values, source membership,
    # overlap pairs and occurrence. Excluded groups are explicitly null only.
    checked = validate_grouped_events(
        json.dumps({g.id: payload.get(g.id) for g in all_groups}, ensure_ascii=False),
        message,
        lattice,
    )
    checked["group_count"] = len(groups)
    return checked
