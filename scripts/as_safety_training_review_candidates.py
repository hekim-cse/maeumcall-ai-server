"""Draft structural boundary alternatives for human review only.

The canonical event lattice is generated on the raw message before reference
coordinates are consulted. Existing relation/source annotations remain
references, not event-boundary gold. No output is a usable training label.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.quotes import split_clauses

KIWI_VERSION = "0.23.2"
REVIEW_PENDING = "unreviewed"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key(span):
    if isinstance(span, dict):
        return span["clause_index"], span["start"], span["end"]
    return span.clause_index, span.start, span.end


def _overlap(left, right):
    return left[0] == right[0] and left[1] < right[2] and right[1] < left[2]


def _validate_reference(reference, clauses):
    clause, start, end = _key(reference)
    if (
        any(type(value) is not int for value in (clause, start, end))
        or not 1 <= clause <= len(clauses)
        or not 0 <= start < end <= len(clauses[clause - 1])
        or clauses[clause - 1][start:end] != reference["quote"]
        or _sha(reference["quote"]) != reference["quote_sha256"]
        or reference["status"] != "reference_only"
    ):
        raise ValueError("invalid or already-approved reference")


def annotate_case(case, kiwi):
    """Retain references and at most two structural suggestions per one reference."""
    if case["review_status"] != REVIEW_PENDING:
        raise ValueError("draft builder only accepts unreviewed cases")
    message = case["user_message"]
    if _sha(message) != case["message_sha256"]:
        raise ValueError("message hash differs")
    # Generate independently of the reference anchors, including absent anchors.
    lattice = build_event_lattice(message, kiwi)
    clauses = split_clauses(message)
    if not case["references"]:
        raise ValueError("source case has no reference")
    references = []
    by_key = {}
    for index, reference in enumerate(case["references"], 1):
        _validate_reference(reference, clauses)
        ref_id = f"{case['id']}-E{index:02}"
        key = _key(reference)
        if key in by_key:
            raise ValueError("duplicate reference coordinates")
        by_key[key] = ref_id
        references.append({**reference, "reference_id": ref_id})

    visible = {_key(candidate) for candidate in lattice.candidates}
    generated = {_key(candidate) for candidate in lattice.generated}
    for reference in references:
        key = _key(reference)
        membership = (
            "visible" if key in visible else "generated_only" if key in generated else "absent"
        )
        reference["lattice_membership"] = membership
        reference["boundary_review_status"] = REVIEW_PENDING
        proposals = []
        # Compare only candidates on the same clause and with the same end.
        # All other annotated references are excluded as possible negatives.
        neighbors = [
            candidate
            for candidate in lattice.candidates
            if candidate.clause_index == key[0]
            and candidate.end == key[2]
            and _key(candidate) not in by_key
        ]
        for direction, eligible in (
            ("extended", [c for c in neighbors if c.start < key[1]]),
            ("truncated", [c for c in neighbors if c.start > key[1]]),
        ):
            if not eligible:
                continue
            candidate = min(eligible, key=lambda c: (abs(c.start - key[1]), c.start, c.id))
            candidate_key = _key(candidate)
            overlap_ids = [
                ref_id
                for other_key, ref_id in by_key.items()
                if other_key != key and _overlap(candidate_key, other_key)
            ]
            proposals.append(
                {
                    **asdict(candidate),
                    "suggestion_id": f"{reference['reference_id']}-HN{'01' if direction == 'extended' else '02'}",
                    "direction": direction,
                    "structural_start_delta": candidate.start - key[1],
                    "overlapping_reference_ids": overlap_ids,
                    "review_status": REVIEW_PENDING,
                    "semantic_label": None,
                }
            )
        reference["boundary_suggestions"] = proposals

    return {
        **case,
        "references": references,
        "lattice": {
            "generated_count": len(lattice.generated),
            "visible_count": len(lattice.candidates),
            "budget_truncated": lattice.truncated,
        },
        "all_events_review_status": REVIEW_PENDING,
        "ambiguity_review_status": REVIEW_PENDING,
    }


def build_review_candidates(extracted):
    """Enrich an allowlisted extraction without approving labels or splitting data."""
    if kiwipiepy.__version__ != KIWI_VERSION:
        raise ValueError("canonical Kiwi version differs")
    kiwi = Kiwi()
    cases = [annotate_case(case, kiwi) for case in extracted["cases"]]
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate case ID")
    counts = Counter(
        dict.fromkeys(
            (
                "cases",
                "visible_lattice_candidates",
                "generated_lattice_candidates",
                "budget_truncated_cases",
                "references",
                "reference_visible",
                "reference_generated_only",
                "reference_absent",
                "references_with_suggestions",
                "references_without_suggestions",
                "suggestions",
                "suggestion_extended",
                "suggestion_truncated",
                "suggestions_overlapping_other_reference",
            ),
            0,
        )
    )
    for case in cases:
        counts["cases"] += 1
        counts["visible_lattice_candidates"] += case["lattice"]["visible_count"]
        counts["generated_lattice_candidates"] += case["lattice"]["generated_count"]
        counts["budget_truncated_cases"] += int(case["lattice"]["budget_truncated"])
        for reference in case["references"]:
            counts["references"] += 1
            counts[f"reference_{reference['lattice_membership']}"] += 1
            suggestions = reference["boundary_suggestions"]
            counts["references_with_suggestions"] += bool(suggestions)
            counts["references_without_suggestions"] += not suggestions
            for proposal in suggestions:
                counts["suggestions"] += 1
                counts[f"suggestion_{proposal['direction']}"] += 1
                counts["suggestions_overlapping_other_reference"] += bool(
                    proposal["overlapping_reference_ids"]
                )
    return {
        **extracted,
        "scope": "exposed_development_training_review_draft_only",
        "kiwi_version": KIWI_VERSION,
        "candidate_policy": {
            "generator": "canonical_raw_event_lattice",
            "candidate_scope": "visible_lattice_only",
            "selection": "nearest_same_clause_same_end_start_per_direction",
            "exact_other_reference_excluded": True,
            "other_reference_overlap_flagged": True,
            "reference_is_approved_boundary": False,
            "structural_difference_is_approved_negative": False,
            "complete_event_inventory_review_required": True,
            "training_executed": False,
            "split_executed": False,
        },
        "summary": dict(counts),
        "cases": cases,
    }
