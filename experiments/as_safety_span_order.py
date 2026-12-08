"""Stage 3 presentation-order ablation over the frozen S1/S2 candidates.

Only the order of candidates within an end group changes. Group and cluster
order, candidate IDs and coordinates, full source context, instructions and
schema are identical across arms. Gold labels are not inputs.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import replace

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_staged_event_selection import (
    _stage_inputs,
    build_stage_request,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("original", "reverse", "shuffle")
SHUFFLE_SEED = 20261209


def _group_order(arm, message, group):
    candidates = group.candidates
    if arm == "reverse":
        candidates = tuple(reversed(candidates))
    elif arm == "shuffle":
        # Local RNG and canonical SHA-derived seed: independent of global
        # random state, evaluation order and Python's salted string hash.
        raw = json.dumps([SHUFFLE_SEED, message, group.id], ensure_ascii=False).encode("utf-8")
        rng = random.Random(int.from_bytes(hashlib.sha256(raw).digest(), "big"))
        shuffled = list(candidates)
        rng.shuffle(shuffled)
        candidates = tuple(shuffled)
    return replace(group, candidates=candidates)


def _clusters(arm, message, lattice, gate_labels, state):
    if arm not in ARMS:
        raise ValidationError("span_order_arm_invalid", "arm")
    groups, active, clusters, options = _stage_inputs(3, message, lattice, gate_labels, state)
    if not options:
        return {}
    return {
        rep: tuple(
            _group_order(arm, message, groups[gid])
            for gid in active
            if state["clusters"][gid] == rep
        )
        for rep in clusters
    }


def _source_block(clusters):
    return "\n".join(
        f"사건 묶음 {rep}:\n" + "\n".join(_format_group(group) for group in groups)
        for rep, groups in clusters.items()
    )


def ordered_candidate_ids(arm, message, lattice, gate_labels, state):
    """Audit the displayed candidate ID sequence for every visible end group."""
    return {
        g.id: tuple(c.id for c in g.candidates)
        for groups in _clusters(arm, message, lattice, gate_labels, state).values()
        for g in groups
    }


def build_request(arm, message, lattice, gate_labels, state):
    """Reconstruct and verify the complete baseline prefix before reordering."""
    clusters = _clusters(arm, message, lattice, gate_labels, state)
    baseline = build_stage_request(3, message, lattice, gate_labels, state)
    if baseline is None:
        return None
    if arm == "original":
        return baseline
    original = _clusters("original", message, lattice, gate_labels, state)
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    header = f"번호 문장:\n{clauses}\n\n원문 후보:\n"
    original_prefix = header + _source_block(original) + "\n\n"
    # Do not search for markers or replace matching text: the original source
    # or a candidate quote could itself include delimiter-like strings.
    content = baseline["messages"][1]["content"]
    if not content.startswith(original_prefix):
        raise ValidationError("span_order_prefix_mismatch", "messages")
    new_content = header + _source_block(clusters) + "\n\n" + content[len(original_prefix) :]
    return {
        **baseline,
        "messages": [baseline["messages"][0], {**baseline["messages"][1], "content": new_content}],
    }


def validate_response(arm, raw, message, lattice, gate_labels, state):
    """Reuse the original selection contract; presentation order is not a label."""
    if arm not in ARMS:
        raise ValidationError("span_order_arm_invalid", "arm")
    return {"spans": validate_stage_response(3, raw, message, lattice, gate_labels, state)["spans"]}
