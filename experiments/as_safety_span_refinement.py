"""Development-only fixed-end start boundary and abstention ablation."""

from __future__ import annotations

import json
from dataclasses import replace
from functools import lru_cache

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_staged_event_selection import (
    ABSTENTION,
    _stage_inputs,
    _validate_values,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("original", "start", "prune", "reverse")
KIWI_VERSION = "0.23.2"
KIWI_MODEL_VERSION = "0.23.0"

_CRITERIA = (
    "각 사건 묶음은 끝 위치가 고정되어 있습니다. 위험 현상과 발생 판단을 담은 짧고 온전한 "
    "연속 구절을 선택하세요. 앞선 일반 요청·불필요한 수식·별개 사건·후속 행동을 포함하지 말고 "
    "발생·부정·가정·불확실 표현을 누락하지 마세요. 적절한 구절이 없으면 NONE입니다. "
    "발생 상태는 별도 단계입니다. 모든 대표 그룹 ID를 키로 갖는 JSON 객체만 반환하세요. "
)


@lru_cache(maxsize=1)
def _kiwi():
    from importlib.metadata import version

    if kiwipiepy.__version__ != KIWI_VERSION or version("kiwipiepy-model") != KIWI_MODEL_VERSION:
        raise ValueError("fixed Kiwi environment differs")
    return Kiwi(num_workers=1)


@lru_cache(maxsize=256)
def _tokens(clause):
    return tuple(_kiwi().tokenize(clause))


def _fixed_groups(message, lattice, gate_labels, state, fixed_ends):
    groups, active, _, options = _stage_inputs(3, message, lattice, gate_labels, state)
    allowed = {
        rep: (ABSTENTION, *(gid for gid in active if state["clusters"][gid] == rep))
        for rep in options
    }
    _validate_values(fixed_ends, allowed, "fixed_ends")
    return {rep: groups[gid] if gid != ABSTENTION else None for rep, gid in fixed_ends.items()}


def derive_ends(message, lattice, gate_labels, state, baseline_spans):
    groups, active, _, options = _stage_inputs(3, message, lattice, gate_labels, state)
    _validate_values(baseline_spans, options, "baseline_spans")
    lookup = {c.id: gid for gid in active for c in groups[gid].candidates}
    return {
        rep: lookup[pid] if pid != ABSTENTION else ABSTENTION for rep, pid in baseline_spans.items()
    }


def _pruned(group, clause):
    """Only remove structurally suspect starts; preserve short and uncertain alternatives.

    A comma after a connective ending, followed by a clause with its own case
    particle and predicate, supplies a conservative restart boundary. Do not
    treat a connective ending alone as a boundary (e.g. subordinate negation).
    A no-candidate outcome falls back to the complete original group.
    """
    tokens = _tokens(clause)
    floor = 0
    for i, token in enumerate(tokens):
        if token.tag != "SP" or token.form != "," or token.start >= group.end or i == 0:
            continue
        if tokens[i - 1].tag != "EC":
            continue
        after = [t for t in tokens[i + 1 :] if t.start + t.len <= group.end]
        if not after or not any(t.tag in ("JKS", "JKO") for t in after):
            continue
        if not any(t.tag in ("VV", "VA", "XSV", "XSA") for t in after):
            continue
        floor = max(floor, after[0].start)
    retained = []
    for candidate in group.candidates:
        if candidate.start < floor:
            continue
        if any(t.start < candidate.start < t.start + t.len for t in tokens):
            continue
        beginning = [t for t in tokens if t.start == candidate.start]
        if beginning and all(t.tag.startswith(("J", "E", "XS")) for t in beginning):
            continue
        retained.append(candidate)
    return tuple(retained) or group.candidates


def _layout(arm, message, lattice, gate_labels, state, fixed_ends):
    if arm not in ARMS:
        raise ValidationError("refinement_arm_invalid", "arm")
    groups = _fixed_groups(message, lattice, gate_labels, state, fixed_ends)
    clauses = split_clauses(message)
    options = {}
    for rep, group in groups.items():
        if group is None:
            options[rep] = ()
        elif arm == "prune":
            options[rep] = _pruned(group, clauses[group.clause_index - 1])
        elif arm == "reverse":
            options[rep] = group.candidates[::-1]
        else:
            options[rep] = group.candidates
    return groups, options


def candidate_scope(arm, message, lattice, gate_labels, state, fixed_ends):
    _, options = _layout(arm, message, lattice, gate_labels, state, fixed_ends)
    return {rep: tuple(c.id for c in cs) for rep, cs in options.items()}


def _wire(arm, options):
    return {
        rep: {(f"S{c.start:03}" if arm == "start" else c.id): c.id for c in cs}
        for rep, cs in options.items()
    }


def build_request(arm, message, lattice, gate_labels, state, fixed_ends):
    groups, options = _layout(arm, message, lattice, gate_labels, state, fixed_ends)
    if not options:
        return None
    clauses = split_clauses(message)
    numbered = "\n".join(f"{i}. {clause}" for i, clause in enumerate(clauses, 1))
    lines = []
    for rep, group in groups.items():
        if group is None:
            lines.append(f"사건 묶음 {rep}: NONE만 가능")
        elif arm == "start":
            clause = clauses[group.clause_index - 1]
            # Identify actual character boundaries, not arbitrary opaque candidate IDs.
            boundaries = " / ".join(
                f"S{c.start:03}={clause[max(0, c.start - 8) : c.start]}|{clause[c.start : min(group.end, c.start + 8)]}"
                for c in options[rep]
            )
            lines.append(
                f"사건 묶음 {rep} [문장 {group.clause_index}, 끝 {group.end}]: {boundaries}"
            )
        else:
            lines.append(
                f"사건 묶음 {rep}:\n" + _format_group(replace(group, candidates=options[rep]))
            )
    wire = _wire(
        arm,
        {rep: tuple(reversed(cs)) for rep, cs in options.items()} if arm == "reverse" else options,
    )
    instruction = (
        "시작 좌표 S번호를 선택하세요. |는 시작 경계이고 앞뒤 원문 일부를 표시합니다."
        if arm == "start"
        else "해당 끝 그룹 안에서 후보 ID를 선택하세요."
    )
    candidate_set = {c.id for cs in options.values() for c in cs}
    return {
        "messages": [
            {"role": "system", "content": "A/S 원문에서 위험 사건을 단계별로 분석하세요."},
            {
                "role": "user",
                "content": f"번호 문장:\n{numbered}\n\n고정 끝 후보:\n"
                + "\n".join(lines)
                + "\n\n"
                + _CRITERIA
                + instruction,
            },
        ],
        "schema": {
            "type": "object",
            "properties": {rep: {"enum": [ABSTENTION, *choices]} for rep, choices in wire.items()},
            "required": list(wire),
            "additionalProperties": False,
        },
        "group_ids": tuple(options),
        "candidate_ids": tuple(c.id for c in lattice.candidates if c.id in candidate_set),
    }


def validate_response(arm, raw, message, lattice, gate_labels, state, fixed_ends):
    _, options = _layout(arm, message, lattice, gate_labels, state, fixed_ends)
    wire = _wire(arm, options)
    payload = parse_model_json(raw)
    _validate_values(payload, {rep: (ABSTENTION, *ids) for rep, ids in wire.items()}, "spans")
    decoded = {
        rep: wire[rep][value] if value != ABSTENTION else ABSTENTION
        for rep, value in payload.items()
    }
    return {
        "spans": validate_stage_response(
            3, json.dumps(decoded), message, lattice, gate_labels, state
        )["spans"]
    }


def selective_agreement(original, reverse):
    """Abstain on disagreement; not a safety-negative or calibrated confidence."""
    if original.keys() != reverse.keys():
        raise ValidationError("refinement_agreement_keys", "spans")
    return {rep: value if value == reverse[rep] else ABSTENTION for rep, value in original.items()}
