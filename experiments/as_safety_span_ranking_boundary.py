"""Frozen-cluster Stage 3 candidate selection alternatives.

These arms differ only in span selection: no occurrence label, reviewed answer,
or stage-1/2 rerun enters their requests. NONE is an explicit abstention, not
an assertion about the safety of the product.
"""

from __future__ import annotations

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_staged_event_selection import (
    ABSTENTION,
    _require_mapping,
    _stage_inputs,
    _validate_values,
    build_stage_request,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("direct", "rank", "boundary")
RANK_SLOTS = (1, 2, 3)

_SPAN_CRITERIA = (
    "위험 현상과 발생 판단의 원문 근거를 담는 짧고 온전한 연속 구절을 선택하세요. "
    "앞선 일반 요청·불필요한 수식·별개의 사건·후속 행동까지 넓히지 말고, 위험 현상과 "
    "발생·부정·가정·불확실을 나타내는 표현은 누락하지 마세요. "
    "발생 상태의 분류는 별도 단계입니다. "
)
_RANK_INSTRUCTIONS = (
    _SPAN_CRITERIA
    + "각 사건 묶음의 구절 후보 중 온전한 위험 구절에 가장 가까운 후보를 순위대로 최대 3개 선택하세요. "
    "1순위가 최종 선택이며 2·3순위는 대안입니다. 적절한 대안이 없으면 NONE으로 채우고, "
    "NONE 이후에는 모두 NONE이어야 하며 같은 후보 ID를 두 번 선택하지 마세요. "
    "각 대표 그룹 ID 뒤에 _R1, _R2, _R3를 붙인 키를 모두 갖는 JSON 객체를 반환하세요. "
    "값은 해당 사건 묶음의 후보 ID 또는 NONE입니다."
)
_END_INSTRUCTIONS = (
    _SPAN_CRITERIA
    + "지금은 각 사건의 끝 위치만 결정하세요. 위험 현상과 발생 판단의 표현을 온전히 담고, "
    "별개의 사건이나 후속 행동은 포함하지 않는 끝 위치의 그룹 ID를 선택하세요. "
    "적절한 끝 위치가 없으면 NONE을 선택하세요. 시작 위치 또는 개별 구절 후보는 선택하지 마세요. "
    "모든 대표 그룹 ID를 키로 하고 같은 사건 묶음에 속한 그룹 ID 또는 NONE을 값으로 반환하세요."
)
_START_INSTRUCTIONS = (
    _SPAN_CRITERIA + "각 사건 묶음의 끝 위치는 이미 선택되어 있습니다. 주어진 끝 그룹 안에서 "
    "의미가 온전한 시작 위치의 구절 후보 하나를 선택하세요. 끝 위치를 바꾸지 마세요. "
    "온전한 구절이 없으면 NONE입니다. 제시된 대표 그룹 ID를 키로 하고 해당 끝 그룹의 후보 ID "
    "또는 NONE을 값으로 하는 JSON 객체만 반환하세요."
)


def _inputs(arm, step, message, lattice, gate_labels, state, partial):
    if arm not in ARMS or type(step) is not int or step not in (1, 2):
        raise ValidationError("span_arm_step_invalid", "step")
    if step == 2 and arm != "boundary":
        raise ValidationError("span_arm_step_invalid", "step")
    if step == 1 and partial is not None:
        raise ValidationError("span_partial_invalid", "partial")
    groups, active, clusters, options = _stage_inputs(3, message, lattice, gate_labels, state)
    members = {
        rep: tuple(gid for gid in active if state["clusters"][gid] == rep) for rep in clusters
    }
    if arm == "rank":
        allowed = {
            f"{rep}_R{rank}": values for rep, values in options.items() for rank in RANK_SLOTS
        }
    elif arm == "boundary":
        ends = {rep: (ABSTENTION, *gids) for rep, gids in members.items()}
        if step == 1:
            allowed = ends
        else:
            _require_mapping(partial, ("ends",), "partial")
            _validate_values(partial["ends"], ends, "ends")
            allowed = {
                rep: (ABSTENTION, *(c.id for c in groups[gid].candidates))
                for rep, gid in partial["ends"].items()
                if gid != ABSTENTION
            }
            # Always retain the original cluster order, regardless of response key order.
            allowed = {rep: allowed[rep] for rep in members if rep in allowed}
    else:
        allowed = options
    return groups, members, allowed


def _copy_with_schema(base, content, options, group_ids, candidate_ids):
    return {
        "messages": [base["messages"][0], {"role": "user", "content": content}],
        "schema": {
            "type": "object",
            "properties": {key: {"enum": list(values)} for key, values in options.items()},
            "required": list(options),
            "additionalProperties": False,
        },
        "group_ids": tuple(group_ids),
        "candidate_ids": candidate_ids,
    }


def build_request(arm, step, message, lattice, gate_labels, state, partial=None):
    """Build an arm's constrained request entirely from validated S1/S2 state."""
    groups, members, options = _inputs(arm, step, message, lattice, gate_labels, state, partial)
    if not options:
        return None
    base = build_stage_request(3, message, lattice, gate_labels, state)
    if arm == "direct":
        return base
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    if arm == "boundary" and step == 2:
        members = {rep: (partial["ends"][rep],) for rep in members if rep in options}
        selected = {
            c.id for gids in members.values() for gid in gids for c in groups[gid].candidates
        }
        candidate_ids = tuple(c.id for c in lattice.candidates if c.id in selected)
        instruction = _START_INSTRUCTIONS
    else:
        candidate_ids = base["candidate_ids"]
        instruction = _RANK_INSTRUCTIONS if arm == "rank" else _END_INSTRUCTIONS
    source_block = "\n".join(
        f"사건 묶음 {rep}:\n" + "\n".join(_format_group(groups[gid]) for gid in gids)
        for rep, gids in members.items()
    )
    content = f"번호 문장:\n{clauses}\n\n원문 후보:\n{source_block}\n\n" + instruction
    return _copy_with_schema(base, content, options, members, candidate_ids)


def validate_response(arm, step, raw, message, lattice, gate_labels, state, partial=None):
    """Validate exact wire fields and return an independent canonical partial state."""
    _, members, allowed = _inputs(arm, step, message, lattice, gate_labels, state, partial)
    if not allowed:
        raise ValidationError("span_step_skipped", "step")
    if arm == "direct":
        return {
            "spans": validate_stage_response(3, raw, message, lattice, gate_labels, state)["spans"]
        }
    payload = parse_model_json(raw)
    _validate_values(payload, allowed, "span_selection")
    if arm == "rank":
        ranks = {}
        for rep in members:
            choices = [payload[f"{rep}_R{rank}"] for rank in RANK_SLOTS]
            nonempty = [choice for choice in choices if choice != ABSTENTION]
            if choices != nonempty + [ABSTENTION] * (len(RANK_SLOTS) - len(nonempty)):
                raise ValidationError("span_rank_nontrailing_none", rep)
            if len(nonempty) != len(set(nonempty)):
                raise ValidationError("span_rank_duplicate", rep)
            ranks[rep] = nonempty
        return {
            "spans": {rep: ids[0] if ids else ABSTENTION for rep, ids in ranks.items()},
            "ranks": ranks,
        }
    if step == 1:
        return {"ends": {rep: payload[rep] for rep in members}}
    return {
        "ends": {rep: partial["ends"][rep] for rep in members},
        "spans": {rep: payload.get(rep, ABSTENTION) for rep in members},
    }


def finalize_boundary(partial, message, lattice, gate_labels, state):
    """Complete an explicitly all-NONE boundary decision without another model call."""
    _, members, options = _inputs("boundary", 2, message, lattice, gate_labels, state, partial)
    if options:
        raise ValidationError("span_boundary_not_skipped", "ends")
    return {
        "ends": {rep: partial["ends"][rep] for rep in members},
        "spans": dict.fromkeys(members, ABSTENTION),
    }
