"""Four-stage candidate selection, isolated from service routing.

Use exactly the earlier filtered source inventory. Semantic classification,
coreference of event candidates, source boundary selection and occurrence are
separate model decisions. A valid structural partition is not proof that the
model correctly found or merged events.
"""

from __future__ import annotations

import json

from experiments.as_safety_filtered_group_selection import (
    _format_group,
    _groups_for,
    validate_filtered_events,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v4.contract import OCCURRENCES

STATE_KEYS = ("semantic", "clusters", "spans", "occurrences")
ABSTENTION = "NONE"
SEMANTICS = ("hazard", "ordinary")


def _require_mapping(value, keys, field):
    if type(value) is not dict or set(value) != set(keys):
        raise ValidationError("stage_fields_invalid", field)


def _validate_values(mapping, options, field):
    _require_mapping(mapping, options, field)
    for key, allowed in options.items():
        if type(mapping[key]) is not str or mapping[key] not in allowed:
            raise ValidationError("stage_value_invalid", key)


def _groups_and_state(message, lattice, gate_labels, state):
    _, groups = _groups_for(message, lattice, gate_labels)
    indexed = {g.id: g for g in groups}
    if type(state) is not dict or set(state) != set(STATE_KEYS[: len(state)]):
        raise ValidationError("stage_state_invalid", "state")
    active = ()
    cluster_candidates = {}
    if "semantic" in state:
        _validate_values(state["semantic"], dict.fromkeys(indexed, SEMANTICS), "semantic")
        active = tuple(gid for gid in indexed if state["semantic"][gid] == "hazard")
    if "clusters" in state:
        if not active:
            raise ValidationError("stage_state_invalid", "clusters")
        assignments = state["clusters"]
        _validate_values(assignments, dict.fromkeys(active, active), "clusters")
        if any(assignments[rep] != rep for rep in assignments.values()):
            raise ValidationError("stage_cluster_not_representative", "clusters")
        cluster_candidates = {
            rep: tuple(
                c for gid in active if assignments[gid] == rep for c in indexed[gid].candidates
            )
            for rep in active
            if assignments[rep] == rep
        }
    if "spans" in state:
        _validate_values(
            state["spans"],
            {rep: (ABSTENTION, *(c.id for c in cs)) for rep, cs in cluster_candidates.items()},
            "spans",
        )
    if "occurrences" in state:
        _validate_values(
            state["occurrences"], dict.fromkeys(_selected(state), OCCURRENCES), "occurrences"
        )
    return indexed, active, cluster_candidates


def _selected(state):
    return tuple(pid for pid in state["spans"].values() if pid != ABSTENTION)


def _stage_options(stage, groups, active, cluster_candidates, state):
    if stage == 1:
        return dict.fromkeys(groups, SEMANTICS)
    if stage == 2:
        return dict.fromkeys(active, active)
    if stage == 3:
        return {rep: (ABSTENTION, *(c.id for c in cs)) for rep, cs in cluster_candidates.items()}
    return dict.fromkeys(_selected(state), sorted(OCCURRENCES))


def _stage_inputs(stage, message, lattice, gate_labels, state):
    if type(stage) is not int or not 1 <= stage <= len(STATE_KEYS):
        raise ValidationError("stage_number_invalid", "stage")
    groups, active, cluster_candidates = _groups_and_state(message, lattice, gate_labels, state)
    # An explicitly empty group inventory or all-ordinary stage-1 decision
    # cannot silently be converted into a later model call or a safety verdict.
    if not groups or ("semantic" in state and not active):
        if (stage == 1 and not state) or (stage >= 2 and set(state) <= {"semantic"}):
            return groups, active, cluster_candidates, {}
        raise ValidationError("stage_state_invalid", "state")
    if tuple(STATE_KEYS[: stage - 1]) != tuple(k for k in STATE_KEYS if k in state):
        raise ValidationError("stage_state_invalid", "state")
    return (
        groups,
        active,
        cluster_candidates,
        _stage_options(stage, groups, active, cluster_candidates, state),
    )


_INSTRUCTIONS = {
    1: (
        "각 그룹 끝 위치를 기준으로 구체적 위험 현상을 의미하는 온전한 원문 후보가 "
        "하나라도 있으면 hazard, 없으면 ordinary입니다. 구체적인 위험 사건을 관찰·의심·가정·부정하거나 "
        "해결됐다고 말하는 경우도 hazard입니다. 단순 고장·수리 요청·후속 조치·구체적인 위험이 없는 "
        "질문·위험 사건의 미완성 조각은 ordinary입니다. 다른 제품의 위험도 포함하세요. "
        "발생 상태를 분류하거나 중복을 통합하거나 시작 구간을 선택하지 마세요. "
        '모든 그룹 키를 빠짐없이 JSON 객체에 넣고 값은 "hazard" 또는 "ordinary"로 반환하세요.'
    ),
    2: (
        "위험으로 분류된 그룹을 원문에서 같은 위험 사건을 가리키는 경우에만 통합하세요. "
        "구간 중첩만으로 통합하지 말고 별개의 위험 현상 또는 발생한 별개의 사건은 분리하세요. "
        "각 그룹의 값은 같은 사건을 대표하는 활성 그룹 ID입니다. 대표 그룹 자체는 자기 ID를 값으로 "
        "반환하며, 다른 그룹은 해당 대표를 직접 가리킵니다. 서로를 가리키거나 연쇄 참조하지 마세요. "
        "대표는 사건을 구분하기 위한 키일 뿐 원문 구간의 선택이 아닙니다. "
        "모든 활성 그룹을 키로 하는 JSON 객체만 반환하세요."
    ),
    3: (
        "각 사건 묶음에서 위험 현상과 발생 판단의 원문 근거를 담는 짧고 온전한 연속 구절 하나를 "
        "선택하세요. 앞선 일반 요청·불필요한 수식·별개의 사건·후속 행동까지 넓히지 말고, 위험 현상과 "
        "발생·부정·가정·불확실을 나타내는 표현은 누락하지 마세요. 대표 그룹뿐 아니라 묶음 안의 모든 "
        "그룹 후보 중에서 선택할 수 있습니다. 발생 상태의 분류는 별도 단계입니다. "
        "묶음에 온전한 위험 사건 구절이 없으면 NONE을 선택하세요. "
        "모든 대표 그룹 ID를 키로 하고 각 묶음에 속한 후보 ID 또는 NONE을 값으로 하는 JSON 객체만 반환하세요."
    ),
    4: (
        "주어진 사건 원문 구절을 전체 문맥과 함께 읽고 해당 사건의 발생 상태만 분류하세요. "
        "실제 발생=observed, 발생했는지 불확실=uncertain, 위험을 가정·부정하거나 "
        "해결된 과거 위험=nonoccurring입니다. 현재의 위험 판단이나 접수 대상과의 관계는 분류하지 마세요. "
        "새 사건을 추가하거나 원문 구간을 바꾸지 마세요. "
        "모든 선택 후보 ID를 키로 하고 세 발생 상태 중 하나를 값으로 하는 JSON 객체만 반환하세요."
    ),
}


def build_stage_request(stage, message, lattice, gate_labels, state):
    """Build a deterministic constrained request from validated previous stages."""
    groups, active, cluster_candidates, options = _stage_inputs(
        stage, message, lattice, gate_labels, state
    )
    if not options:
        return None
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    if stage in (1, 2):
        group_ids = tuple(groups) if stage == 1 else active
        source_block = "\n".join(_format_group(groups[gid]) for gid in group_ids)
        candidate_set = {c.id for gid in group_ids for c in groups[gid].candidates}
    elif stage == 3:
        group_ids = tuple(cluster_candidates)
        source_block = "\n".join(
            f"사건 묶음 {rep}:\n"
            + "\n".join(
                _format_group(groups[gid]) for gid in active if state["clusters"][gid] == rep
            )
            for rep in group_ids
        )
        candidate_set = {c.id for cs in cluster_candidates.values() for c in cs}
    else:
        group_ids = tuple(cluster_candidates)
        selected = set(_selected(state))
        source_block = "\n".join(
            f"사건 {rep} {c.id} [문장 {c.clause_index}, 시작 {c.start}, 끝 {c.end}]={c.quote}"
            for rep, candidates in cluster_candidates.items()
            for c in candidates
            if c.id == state["spans"][rep]
        )
        candidate_set = selected
    candidate_ids = tuple(c.id for c in lattice.candidates if c.id in candidate_set)
    return {
        "messages": [
            {"role": "system", "content": "A/S 원문에서 위험 사건을 단계별로 분석하세요."},
            {
                "role": "user",
                "content": f"번호 문장:\n{clauses}\n\n원문 후보:\n{source_block}\n\n"
                + _INSTRUCTIONS[stage],
            },
        ],
        "schema": {
            "type": "object",
            "properties": {key: {"enum": list(values)} for key, values in options.items()},
            "required": list(options),
            "additionalProperties": False,
        },
        "group_ids": group_ids,
        "candidate_ids": candidate_ids,
    }


def validate_stage_response(stage, raw, message, lattice, gate_labels, state):
    """Strictly validate an exact key/enum mapping and return an independent state."""
    _, _, _, options = _stage_inputs(stage, message, lattice, gate_labels, state)
    if not options:
        raise ValidationError("stage_skipped", "stage")
    payload = parse_model_json(raw)
    key = STATE_KEYS[stage - 1]
    _validate_values(payload, options, key)
    ordered_payload = {name: payload[name] for name in options}
    next_state = {**{name: dict(values) for name, values in state.items()}, key: ordered_payload}
    _groups_and_state(message, lattice, gate_labels, next_state)
    return next_state


def final_events(state, message, lattice, gate_labels):
    """Resolve confirmed selections to the existing coordinate-based contract."""
    groups, active, _ = _groups_and_state(message, lattice, gate_labels, state)
    if not groups:
        if state:
            raise ValidationError("stage_state_invalid", "state")
        return {"events": [], "group_count": 0, "selected_count": 0, "overlap_conflicts": []}
    if set(state) == {"semantic"} and not active:
        payload = dict.fromkeys(groups)
    elif set(state) == set(STATE_KEYS[:3]) and active and not _selected(state):
        payload = dict.fromkeys(groups)
    elif set(state) == set(STATE_KEYS) and active and _selected(state):
        selected = set(_selected(state))
        payload = dict.fromkeys(groups)
        for gid, group in groups.items():
            for c in group.candidates:
                if c.id in selected:
                    payload[gid] = f"{c.id}:{state['occurrences'][c.id]}"
    else:
        raise ValidationError("stage_incomplete", "state")
    return validate_filtered_events(json.dumps(payload), message, lattice, gate_labels)
