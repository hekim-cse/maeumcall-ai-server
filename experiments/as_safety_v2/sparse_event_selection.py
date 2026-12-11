"""Development-only factorial contracts for sparse grouped event selection.

The grouping, candidate coordinates, occurrence taxonomy and common approval
contract remain fixed. The two factors are (1) a decoder cardinality ceiling
and (2) retaining only groups not explicitly classified ordinary. A model's
sparse-contract validity is distinct from the historical max-three,
ordered, non-overlapping approval contract. No output is repaired or silently
truncated, and neither geometric grouping nor valid IDs prove event meaning.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from experiments.as_safety_inventory_selection import _checked_lookup, validate_events
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_grouping import CandidateGroup, group_candidates
from experiments.as_safety_v4.contract import MAX_EVENTS, OCCURRENCES

GATE_DECISIONS = ("event", "ordinary", "abstain")
SELECTION_DECISIONS = ("select", "no_event", "abstain")
_GATE_SYSTEM = "A/S 발화의 원문 구절 후보 그룹별로 구체적 위험 사건 언급을 판별하세요."
_GATE_INSTRUCTIONS = (
    "각 그룹은 서로 비슷한 원문 위치의 후보들이며 동일 사건을 보장하지 않습니다. "
    "그룹의 후보들을 전체 발화 문맥과 함께 판별하세요. "
    "event: 그룹 후보 중 구체적인 위험 사건을 나타내는 구절이 하나라도 있음. "
    "실제 관찰뿐 아니라 발생 여부가 불확실하거나 발생하지 않았다고 부정한 경우, "
    "가정하거나 이미 해결된 과거 위험을 언급한 경우도 event입니다. "
    "다른 제품의 위험도 포함하세요. 다른 그룹에도 같은 사건이 나온다는 이유로 제외하지 마세요. "
    "ordinary: 모든 후보가 일반 고장·수리 요청·후속 행동·일반 안전 질문처럼 "
    "구체적 위험 사건의 구절로 사용할 수 없음. "
    "abstain: 후보가 위험 사건을 나타내는지 명확히 판단하기 어려움. "
    "ordinary처럼 제외하지 말고 후속 선택에 남겨야 하는 경우입니다. "
    "발생 상태 자체와 위험 주체 또는 조치는 분류하지 마세요. "
    'JSON 객체의 모든 그룹 ID에 대해 값은 "event", "ordinary", "abstain" 중 하나만 반환하세요.'
)
_SELECTION_SYSTEM = (
    "A/S 발화 전체에서 구체적 위험 사건을 원문 구절 후보 ID로 희소하게 선택하세요. "
    "일반 고장이나 수리 요청은 위험 사건으로 선택하지 마세요."
)
_SELECTION_INSTRUCTIONS = (
    "각 위험 사건의 현상과 발생 판단을 나타내는 짧고 정확한 구절을 선택하세요. "
    "실제 발생 observed, 발생 여부 불확실 uncertain, 가정·부정·해결된 과거 위험 "
    "nonoccurring을 구분하세요. 접수 대상 이외 제품의 사건도 포함하세요. "
    "그룹당 최대 하나이며, 모든 그룹을 채우는 것이 아니라 실제로 적절한 후보만 고르세요. "
    "다른 그룹에서 선택한 동일 사건이나 겹치는 원문 구절은 추가하지 마세요. "
    "원문 순서대로 서로 다른 사건을 선택하고 새 후보 ID를 만들지 마세요. "
    "후보를 선택했으면 select와 비어 있지 않은 events, "
    "구체적 사건이 없으면 no_event와 빈 events, "
    "구체적 사건은 가능하지만 제공된 후보를 확정할 수 없으면 abstain과 빈 events를 반환하세요. "
    "사건 발생 여부만 불확실하다는 이유로 언급 자체를 보류하지 마세요. "
    'JSON 객체 {"decision":"select" 또는 "no_event" 또는 "abstain", '
    '"events":[{"event_id": 후보 ID,"occurrence": 발생 구분}]}만 반환하세요.'
)


def _source_position(candidate: SourceCandidate) -> tuple[int, int, int]:
    return candidate.clause_index, candidate.start, candidate.end


def _groups(
    message: str, lattice: SourceLattice, allowed_groups: Iterable[str] | None = None
) -> tuple[dict[str, SourceCandidate], tuple[CandidateGroup, ...]]:
    lookup = _checked_lookup(message, lattice)
    groups = group_candidates(lattice)
    if allowed_groups is not None:
        if isinstance(allowed_groups, (str, bytes)):
            raise ValueError("allowed groups must be an iterable of group IDs")
        requested = tuple(allowed_groups)
        if any(type(gid) is not str for gid in requested) or len(requested) != len(set(requested)):
            raise ValueError("allowed group IDs must be unique strings")
        requested_ids = set(requested)
        if not requested_ids <= {group.id for group in groups}:
            raise ValueError("allowed group ID outside visible groups")
        groups = tuple(group for group in groups if group.id in requested_ids)
    return lookup, groups


def _view(message: str, groups: tuple[CandidateGroup, ...]) -> str:
    clauses = "\n".join(f"{index}. {part}" for index, part in enumerate(split_clauses(message), 1))
    lines = []
    for group in groups:
        lines.append(f"{group.id} [중첩 후보 묶음]")
        lines.extend(
            f"{c.id} [{c.clause_index}:{c.start}-{c.end}] {c.quote}" for c in group.candidates
        )
    return (
        f"번호 문장:\n{clauses}\n\n"
        "그룹별 원문 구절 후보 (ID [문장:시작-끝] 구절):\n" + "\n".join(lines)
    )


def build_gate_request(message: str, lattice: SourceLattice) -> tuple[list[dict], dict]:
    """Ask for a tri-state, independent per-group decision without gold labels."""
    _, groups = _groups(message, lattice)
    properties = {group.id: {"enum": list(GATE_DECISIONS)} for group in groups}
    return (
        [
            {"role": "system", "content": _GATE_SYSTEM},
            {"role": "user", "content": _view(message, groups) + "\n\n" + _GATE_INSTRUCTIONS},
        ],
        {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )


def decode_gate(raw: str, message: str, lattice: SourceLattice) -> dict:
    """Validate every group key and enum exactly; do not accept partial gates."""
    _, groups = _groups(message, lattice)
    ids = [group.id for group in groups]
    try:
        payload = parse_finite_model_json(raw)
        if type(payload) is not dict or set(payload) != set(ids):
            raise ValidationError("gate_fields_invalid", "groups")
        if any(type(value) is not str or value not in GATE_DECISIONS for value in payload.values()):
            raise ValidationError("gate_decision_invalid", "groups")
        return {"status": "ok", "decisions": {gid: payload[gid] for gid in ids}}
    except ValidationError as exc:
        return {"status": exc.code, "decisions": {}}
    except (ValueError, RecursionError):
        return {"status": "invalid_json", "decisions": {}}


def _selection_groups(message, lattice, allowed_groups, capped):
    if type(capped) is not bool:
        raise ValueError("capped must be a boolean")
    lookup, groups = _groups(message, lattice, allowed_groups)
    if not groups:
        raise ValueError("no eligible groups: no selection request may be issued")
    maximum = min(MAX_EVENTS, len(groups)) if capped else len(groups)
    return lookup, groups, maximum


def build_selection_request(
    message: str,
    lattice: SourceLattice,
    *,
    allowed_groups: Iterable[str] | None = None,
    capped: bool = False,
) -> tuple[list[dict], dict]:
    """Use the same prompt/schema shape, changing only maxItems for the cap."""
    _, groups, maximum = _selection_groups(message, lattice, allowed_groups, capped)
    return (
        [
            {"role": "system", "content": _SELECTION_SYSTEM},
            {"role": "user", "content": _view(message, groups) + "\n\n" + _SELECTION_INSTRUCTIONS},
        ],
        {
            "type": "object",
            "properties": {
                "decision": {"enum": list(SELECTION_DECISIONS)},
                "events": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "event_id": {
                                "enum": [c.id for group in groups for c in group.candidates]
                            },
                            "occurrence": {"enum": sorted(OCCURRENCES)},
                        },
                        "required": ["event_id", "occurrence"],
                        "additionalProperties": False,
                    },
                    "minItems": 0,
                    "maxItems": maximum,
                },
            },
            "required": ["decision", "events"],
            "additionalProperties": False,
        },
    )


def _raw_coordinates(payload, lookup):
    """Retain full ID-resolved arrays even for excluded groups/contract failure."""
    if type(payload) is not dict or type(payload.get("events")) is not list:
        return []
    ids = [event.get("event_id") if type(event) is dict else None for event in payload["events"]]
    if any(type(pid) is not str or pid not in lookup for pid in ids):
        return []
    return [list(_source_position(lookup[pid])) for pid in ids]


def decode_selection(
    raw: str,
    message: str,
    lattice: SourceLattice,
    *,
    allowed_groups: Iterable[str] | None = None,
    capped: bool = False,
) -> dict:
    """Decode sparse contract first, then apply a common historical approval.

    Uncapped outputs may satisfy their sparse array ceiling and yet be
    rejected by the common MAX_EVENTS approval. The same applies to overlap
    across distinct candidate groups. An explicit abstention needs a valid,
    empty event array and cannot authorize predictions.
    """
    lookup, groups, maximum = _selection_groups(message, lattice, allowed_groups, capped)
    eligible = {candidate.id: group.id for group in groups for candidate in group.candidates}
    result = {
        "status": "ok",
        "selection_valid": False,
        "decision": None,
        "raw_coordinates": [],
        "predictions": [],
        "abstained": None,
    }
    try:
        payload = parse_finite_model_json(raw)
        result["raw_coordinates"] = _raw_coordinates(payload, lookup)
        if type(payload) is not dict or set(payload) != {"decision", "events"}:
            raise ValidationError("selection_fields_invalid", "selection")
        decision, events = payload["decision"], payload["events"]
        if type(decision) is not str or decision not in SELECTION_DECISIONS:
            raise ValidationError("selection_decision_invalid", "decision")
        if type(events) is not list or len(events) > maximum:
            raise ValidationError("selection_count_invalid", "events")
        if (decision == "select") != bool(events):
            raise ValidationError("selection_decision_conflict", "events")
        seen_groups = set()
        previous_position = None
        for index, event in enumerate(events):
            field = f"events[{index}]"
            if type(event) is not dict or set(event) != {"event_id", "occurrence"}:
                raise ValidationError("event_fields_invalid", field)
            event_id = event["event_id"]
            if type(event_id) is not str or event_id not in lookup:
                raise ValidationError("candidate_id_invalid", field)
            if event_id not in eligible:
                raise ValidationError("candidate_group_excluded", field)
            occurrence = event["occurrence"]
            if type(occurrence) is not str or occurrence not in OCCURRENCES:
                raise ValidationError("occurrence_invalid", field)
            group_id = eligible[event_id]
            if group_id in seen_groups:
                raise ValidationError("selection_group_duplicate", field)
            seen_groups.add(group_id)
            position = _source_position(lookup[event_id])
            if previous_position is not None and position < previous_position:
                raise ValidationError("selection_order_invalid", field)
            previous_position = position
        result["selection_valid"] = True
        result["decision"] = decision
        # This is a structural adapter only: the new sparse response declares
        # no overflow flag, and no ID, order, occurrence, or array size is
        # changed to make historical approval succeed. Explicit no_event and
        # abstain both have a structurally valid empty list, but remain distinct
        # in the recorded decision.
        checked = validate_events(
            json.dumps({"events": events, "overflow": False}, ensure_ascii=True, allow_nan=False),
            message,
            lattice,
        )
        result["predictions"] = [
            {
                **{key: event["event_span"][key] for key in ("clause_index", "start", "end")},
                "occurrence": event["occurrence"],
            }
            for event in checked["events"]
        ]
        result["abstained"] = decision == "abstain"
    except ValidationError as exc:
        result["status"] = exc.code
    except (ValueError, RecursionError):
        result["status"] = "invalid_json"
    return result
