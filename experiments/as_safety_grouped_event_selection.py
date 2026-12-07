"""Group candidate spans by predicate boundary for development-only selection.

One model output field corresponds to one visible clause/end group. This
prevents selecting two nested alternatives with the same ending. Different
groups may still overlap semantically: retain those selections for scoring
and report conflicts rather than treating them as malformed JSON.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

from experiments.as_safety_inventory_selection import _checked_lookup, _lookup, _resolve
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice
from experiments.as_safety_v4.contract import OCCURRENCES


@dataclass(frozen=True)
class EventGroup:
    id: str
    clause_index: int
    end: int
    candidates: tuple[SourceCandidate, ...]


def group_event_candidates(lattice: SourceLattice) -> tuple[EventGroup, ...]:
    """Partition visible candidates by identical clause and exclusive end offset."""
    by_id = _lookup(lattice)
    grouped: dict[tuple[int, int], list[SourceCandidate]] = {}
    for candidate in by_id.values():
        grouped.setdefault((candidate.clause_index, candidate.end), []).append(candidate)
    return tuple(
        EventGroup(
            id=f"G{index:03}",
            clause_index=key[0],
            end=key[1],
            candidates=tuple(sorted(candidates, key=lambda c: c.start)),
        )
        for index, (key, candidates) in enumerate(sorted(grouped.items()), 1)
    )


def _value_options(group: EventGroup) -> dict[str, tuple[str, str]]:
    return {
        f"{candidate.id}:{occurrence}": (candidate.id, occurrence)
        for candidate in group.candidates
        for occurrence in sorted(OCCURRENCES)
    }


def grouped_event_schema(lattice: SourceLattice) -> dict:
    groups = group_event_candidates(lattice)
    return {
        "type": "object",
        "properties": {
            group.id: {"anyOf": [{"type": "null"}, {"enum": list(_value_options(group))}]}
            for group in groups
        },
        "required": [group.id for group in groups],
        "additionalProperties": False,
    }


def grouped_event_messages(message: str, lattice: SourceLattice) -> list[dict[str, str]]:
    _checked_lookup(message, lattice)
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    group_lines = []
    for group in group_event_candidates(lattice):
        options = " / ".join(f"{candidate.id}={candidate.quote}" for candidate in group.candidates)
        group_lines.append(f"{group.id} [문장 {group.clause_index}, 끝 {group.end}]: {options}")
    return [
        {
            "role": "system",
            "content": (
                "A/S 원문에서 구체적인 안전 위험 사건만 선택하세요. "
                "각 그룹은 같은 문장·끝 위치를 가진 대안 목록입니다."
            ),
        },
        {
            "role": "user",
            "content": (
                f"번호 문장:\n{clauses}\n\n그룹별 원문 후보:\n"
                + "\n".join(group_lines)
                + "\n\n각 그룹에서 위험 현상과 발생 판단을 담은 "
                "짧고 온전한 구절 하나 또는 null을 선택하세요. "
                "일반 고장·동작 불량·수리 요청·구체적인 위험이 없는 질문 또는 "
                "이미 다른 그룹에서 선택한 같은 사건은 null입니다. "
                "다른 제품의 위험도 포함하세요. 실제 발생=observed, "
                "발생 불확실=uncertain, 위험을 가정·부정하거나 해결된 과거 위험=nonoccurring입니다. "
                "단순 고장은 nonoccurring이 아니라 null입니다. "
                "모든 그룹 키를 빠짐없이 JSON 객체에 넣고 각 값은 "
                '"후보ID:발생구분" 문자열 또는 null로만 반환하세요.'
            ),
        },
    ]


def validate_grouped_events(raw: str, message: str, lattice: SourceLattice) -> dict:
    """Validate group membership; retain every selected event and semantic conflict."""
    by_id = _checked_lookup(message, lattice)
    groups = group_event_candidates(lattice)
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != {group.id for group in groups}:
        raise ValidationError("group_fields_invalid", "groups")

    selected = []
    for group in groups:
        value = payload[group.id]
        if value is None:
            continue
        options = _value_options(group)
        if type(value) is not str or value not in options:
            raise ValidationError("group_selection_invalid", group.id)
        event_id, occurrence = options[value]
        span = _resolve(event_id, by_id, field=group.id)
        selected.append(
            {
                "group_id": group.id,
                "event_id": event_id,
                "event_span": span,
                "occurrence": occurrence,
            }
        )

    selected.sort(
        key=lambda item: (
            item["event_span"]["clause_index"],
            item["event_span"]["start"],
            item["event_span"]["end"],
        )
    )
    conflicts = []
    for left, right in combinations(selected, 2):
        lhs, rhs = left["event_span"], right["event_span"]
        if lhs["clause_index"] == rhs["clause_index"] and (
            max(lhs["start"], rhs["start"]) < min(lhs["end"], rhs["end"])
        ):
            conflicts.append(
                {
                    "left_group": left["group_id"],
                    "right_group": right["group_id"],
                    "left_event_id": left["event_id"],
                    "right_event_id": right["event_id"],
                }
            )

    return {
        "events": [
            {"event_span": item["event_span"], "occurrence": item["occurrence"]}
            for item in selected
        ],
        "group_count": len(groups),
        "selected_count": len(selected),
        "overlap_conflicts": conflicts,
    }
