"""Development-only event selection ablation with shared strict acceptance.

Group IDs describe geometry, not event truth. The output variants differ only
in candidate presentation and decision format. No variant repairs, drops, or
silently approves a predicted source span that the flat contract would reject.
"""

from __future__ import annotations

import json

from experiments.as_safety_inventory_selection import (
    _candidate_lines,
    _checked_lookup,
    event_messages,
    event_schema,
    validate_events,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceLattice
from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v4.contract import OCCURRENCES

STAGES = ("flat", "gate", "grouped_multi", "grouped_single", "explicit")
GATE_DECISIONS = ("event", "no_event", "abstain")
NO_EVENT = "NO_EVENT"
ABSTAIN = "ABSTAIN"
_GATE_SYSTEM = "A/S 발화 전체에 구체적 위험 사건 언급이 있는지 판별하세요."
_GATE_INSTRUCTIONS = (
    "event: 구체적 위험 현상에 대한 관찰·의심·가정·부정·해결된 과거 사건의 언급이 하나라도 있음. "
    "실제로 발생했는지 불확실해도 구체적인 위험 현상 자체를 언급했다면 event입니다. "
    "접수 대상 이외 물건의 위험 사건도 포함하세요. "
    "no_event: 일반 고장이나 수리 요청, 구체적 사건이 없는 안전 사용 질문뿐이며 "
    "구체적으로 언급된 위험 사건이 없음. "
    "abstain: 구체적 사건을 언급한 것인지 원문만으로 판단하기 어려움. "
    "발생 상태·위험 주체·안전 조치는 아직 판단하지 마세요. "
    'JSON 객체 {"decision": "event" 또는 "no_event" 또는 "abstain"}만 반환하세요.'
)
_GROUP_INSTRUCTIONS = (
    "각 그룹은 서로 비슷한 원문 구간의 대안 목록이며 실제 동일 사건을 보장하지 않습니다. "
    "각 위험 사건의 현상과 발생 판단을 나타내는 짧고 정확한 구절을 선택하세요. "
    "발생 observed, 발생 여부 불확실 uncertain, 가정·부정·해결된 과거 위험 "
    "nonoccurring을 구분하세요. 다른 제품의 사건도 포함하세요. "
    "각 그룹에서 구절을 최대 하나 선택하고 서로 다른 사건만 선택하세요. "
    "같은 사건이나 겹치는 구절을 여러 그룹에서 선택하지 마세요. "
    "3개를 초과하는 사건은 앞 3개를 선택하고 overflow=true로 반환하세요. "
    "후보 구절을 복사하거나 새 ID를 만들지 마세요. "
)
_IMPLICIT_SUFFIX = (
    "적합한 후보가 확실하지 않거나 사건이 없으면 null을 선택하세요. "
    '모든 그룹 ID를 키로 하고 각 값은 "후보ID:발생 구분" 문자열 또는 null이며, '
    "overflow 불리언도 포함한 JSON 객체만 반환하세요."
)
_EXPLICIT_SUFFIX = (
    "그룹에 구체적 사건이 없거나 다른 그룹에서 이미 선택한 같은 사건이면 NO_EVENT, "
    "구체적 사건은 가능하지만 적합한 후보를 확정하기 어렵다면 ABSTAIN을 선택하세요. "
    "발생 여부만 불확실하다는 이유로 구체적인 위험 사건을 보류하지 마세요. "
    '모든 그룹 ID를 키로 하고 각 값은 "후보ID:발생 구분", "NO_EVENT" 또는 "ABSTAIN"이며, '
    "overflow 불리언도 포함한 JSON 객체만 반환하세요."
)


def _numbered_clauses(message: str) -> str:
    return "\n".join(f"{index}. {part}" for index, part in enumerate(split_clauses(message), 1))


def _grouped_lines(message: str, lattice: SourceLattice) -> str:
    """Change only the flat candidate visualization, retaining every visible ID."""
    groups = group_candidates(lattice)
    lines = []
    for group in groups:
        lines.append(f"{group.id} [중첩 후보 묶음]")
        lines.extend(
            f"{c.id} [{c.clause_index}:{c.start}-{c.end}] {c.quote}" for c in group.candidates
        )
    return (
        f"번호 문장:\n{_numbered_clauses(message)}\n\n"
        "그룹별 원문 구절 후보 (ID [문장:시작-끝] 구절):\n" + "\n".join(lines)
    )


def _group_options(group) -> list[str]:
    return [
        f"{candidate.id}:{occurrence}"
        for candidate in group.candidates
        for occurrence in sorted(OCCURRENCES)
    ]


def build_request(stage: str, message: str, lattice: SourceLattice) -> tuple[list[dict], dict]:
    """Return only the source-derived request, never reviewed labels."""
    if stage not in STAGES:
        raise ValueError("unknown ablation stage")
    _checked_lookup(message, lattice)
    if stage == "gate":
        return (
            [
                {"role": "system", "content": _GATE_SYSTEM},
                {
                    "role": "user",
                    "content": f"번호 문장:\n{_numbered_clauses(message)}\n\n" + _GATE_INSTRUCTIONS,
                },
            ],
            {
                "type": "object",
                "properties": {"decision": {"enum": list(GATE_DECISIONS)}},
                "required": ["decision"],
                "additionalProperties": False,
            },
        )
    if stage == "flat":
        return event_messages(message, lattice), event_schema(lattice)
    grouped_lines = _grouped_lines(message, lattice)
    if stage == "grouped_multi":
        messages = event_messages(message, lattice)
        prefix = _candidate_lines(message, lattice) + "\n\n"
        content = messages[1]["content"]
        if not content.startswith(prefix):
            raise ValueError("flat baseline candidate prefix differs")
        messages[1]["content"] = grouped_lines + "\n\n" + content[len(prefix) :]
        return messages, event_schema(lattice)
    groups = group_candidates(lattice)
    if stage == "explicit":
        properties = {
            group.id: {"enum": [NO_EVENT, ABSTAIN, *_group_options(group)]} for group in groups
        }
    else:
        properties = {
            group.id: {"anyOf": [{"type": "null"}, {"enum": _group_options(group)}]}
            for group in groups
        }
    properties["overflow"] = {"type": "boolean"}
    return (
        [
            {"role": "system", "content": event_messages(message, lattice)[0]["content"]},
            {
                "role": "user",
                "content": grouped_lines
                + "\n\n"
                + _GROUP_INSTRUCTIONS
                + (_EXPLICIT_SUFFIX if stage == "explicit" else _IMPLICIT_SUFFIX),
            },
        ],
        {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )


def _coordinates(candidate) -> list[int]:
    return [candidate.clause_index, candidate.start, candidate.end]


def _raw_flat_coordinates(payload, lookup: dict) -> list[list[int]]:
    """Use an entire ID-valid list, independent of acceptance/occurrence."""
    if type(payload) is not dict or type(payload.get("events")) is not list:
        return []
    ids = [event.get("event_id") if type(event) is dict else None for event in payload["events"]]
    if any(type(pid) is not str or pid not in lookup for pid in ids):
        return []
    return [_coordinates(lookup[pid]) for pid in ids]


def _decode_group_map(stage: str, payload, groups, lookup: dict, result: dict) -> str:
    """Preserve selected coordinates; canonicalize only unordered map keys."""
    keys = {group.id for group in groups} | {"overflow"}
    if type(payload) is not dict or set(payload) != keys:
        raise ValidationError("group_fields_invalid", "groups")
    # Independent ID-only geometry diagnostic, including a rejected choice
    # referencing a candidate from a different group.
    raw_ids = []
    for group in groups:
        value = payload[group.id]
        if (stage == "explicit" and value in (NO_EVENT, ABSTAIN)) or (
            stage == "grouped_single" and value is None
        ):
            continue
        pid, separator, _ = value.partition(":") if type(value) is str else ("", "", "")
        if not separator or pid not in lookup:
            break
        raw_ids.append(pid)
    else:
        result["raw_coordinates"] = [_coordinates(lookup[pid]) for pid in raw_ids]
    selected = []
    choices = []
    for group in groups:
        value = payload[group.id]
        if stage == "explicit" and value == NO_EVENT:
            choices.append("no_event")
        elif stage == "explicit" and value == ABSTAIN:
            choices.append("abstain")
        elif stage == "grouped_single" and value is None:
            choices.append("implicit_none")
        elif type(value) is str and value in _group_options(group):
            pid, occurrence = value.split(":")
            selected.append({"event_id": pid, "occurrence": occurrence})
            choices.append("selected")
        else:
            raise ValidationError("group_selection_invalid", group.id)
    result["group_choices"] = choices
    # Group map ordering has no semantic meaning. This maps it deterministically
    # into the original array validator, without changing any selected span.
    selected.sort(key=lambda event: _coordinates(lookup[event["event_id"]]))
    return json.dumps({"events": selected, "overflow": payload["overflow"]}, ensure_ascii=False)


def decode(stage: str, raw: str, message: str, lattice: SourceLattice) -> dict:
    """Decode a prediction, retaining independent raw-coordinate diagnostics."""
    if stage not in STAGES:
        raise ValueError("unknown ablation stage")
    lookup = _checked_lookup(message, lattice)
    result = {
        "predictions": [],
        "raw_coordinates": [],
        "gate_decision": None,
        "abstained": None,
        "group_choices": [],
        "status": "ok",
    }
    try:
        payload = parse_model_json(raw)
        if stage == "gate":
            if (
                type(payload) is not dict
                or set(payload) != {"decision"}
                or type(payload["decision"]) is not str
                or payload["decision"] not in GATE_DECISIONS
            ):
                raise ValidationError("gate_decision_invalid", "decision")
            result["gate_decision"] = payload["decision"]
            result["abstained"] = payload["decision"] == "abstain"
            return result
        if stage in ("flat", "grouped_multi"):
            result["raw_coordinates"] = _raw_flat_coordinates(payload, lookup)
            canonical = raw
        else:
            canonical = _decode_group_map(stage, payload, group_candidates(lattice), lookup, result)
        checked = validate_events(canonical, message, lattice)
        result["predictions"] = [
            {
                **{key: event["event_span"][key] for key in ("clause_index", "start", "end")},
                "occurrence": event["occurrence"],
            }
            for event in checked["events"]
        ]
        if stage == "explicit":
            result["abstained"] = "abstain" in result["group_choices"]
    except ValidationError as exc:
        result["status"] = exc.code
    except (ValueError, RecursionError):
        result["status"] = "invalid_json"
    return result
