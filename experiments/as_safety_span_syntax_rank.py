"""Development-only stable, membership-preserving syntax ranking ablation."""

from __future__ import annotations

from dataclasses import replace

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_span_refinement import (
    _layout,
    _pruned,
)
from experiments.as_safety_span_refinement import (
    build_request as refinement_request,
)
from experiments.as_safety_span_refinement import (
    validate_response as refinement_validate,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("original", "repeat", "syntax_rank", "syntax_rank_repeat")


def _options(arm, message, lattice, gate_labels, state, fixed_ends):
    if arm not in ARMS:
        raise ValidationError("syntax_rank_arm_invalid", "arm")
    groups, original = _layout("original", message, lattice, gate_labels, state, fixed_ends)
    if arm in ("original", "repeat"):
        return groups, original, original
    clauses = split_clauses(message)
    ranked = {}
    for rep, group in groups.items():
        candidates = original[rep]
        if group is None:
            ranked[rep] = candidates
            continue
        # Reuse the frozen syntax rule as a preference, never as an exclusion.
        preferred = {c.id for c in _pruned(group, clauses[group.clause_index - 1])}
        ranked[rep] = tuple(c for c in candidates if c.id in preferred) + tuple(
            c for c in candidates if c.id not in preferred
        )
    return groups, original, ranked


def candidate_scope(arm, message, lattice, gate_labels, state, fixed_ends):
    _, _, ranked = _options(arm, message, lattice, gate_labels, state, fixed_ends)
    return {rep: tuple(c.id for c in candidates) for rep, candidates in ranked.items()}


def _format_groups(groups, options):
    return "\n".join(
        f"사건 묶음 {rep}: NONE만 가능"
        if group is None
        else f"사건 묶음 {rep}:\n" + _format_group(replace(group, candidates=options[rep]))
        for rep, group in groups.items()
    )


def build_request(arm, message, lattice, gate_labels, state, fixed_ends):
    args = (message, lattice, gate_labels, state, fixed_ends)
    groups, original, ranked = _options(arm, *args)
    baseline = refinement_request("original", *args)
    if baseline is None or ranked == original:
        return baseline
    # Reorder only the candidate display block. Reuse the original wire schema,
    # IDs, prompt criterion, and all other fields without modification.
    numbered = "\n".join(f"{i}. {clause}" for i, clause in enumerate(split_clauses(message), 1))
    header = f"번호 문장:\n{numbered}\n\n고정 끝 후보:\n"
    before = header + _format_groups(groups, original) + "\n\n"
    content = baseline["messages"][1]["content"]
    if not content.startswith(before):
        raise ValidationError("syntax_rank_prompt_layout_changed", "messages")
    after = header + _format_groups(groups, ranked) + "\n\n" + content[len(before) :]
    return {
        **baseline,
        "messages": [baseline["messages"][0], {**baseline["messages"][1], "content": after}],
    }


def validate_response(arm, raw, message, lattice, gate_labels, state, fixed_ends):
    if arm not in ARMS:
        raise ValidationError("syntax_rank_arm_invalid", "arm")
    # All arms have identical candidate membership and wire/schema ordering.
    return refinement_validate("original", raw, message, lattice, gate_labels, state, fixed_ends)
