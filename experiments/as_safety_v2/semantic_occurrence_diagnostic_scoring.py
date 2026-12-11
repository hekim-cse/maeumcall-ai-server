"""Pure scoring of fixed-span semantic verification and occurrence diagnosis.

Reviewed sufficiency is not a hazard-presence label, and a supplied reference
span is an oracle for the boundary only. Neither this scorer nor the paired
comparison against old approvals measures event selection or service accuracy.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_span_scoring import _coordinate
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

SEMANTIC_LABELS = ("sufficient", "insufficient")
OCCURRENCE_LABELS = ("observed", "uncertain", "nonoccurring")
ARMS = ("flat_capped", "filtered_capped")
STAGES = ("semantic", "occurrence")
KINDS_EXPECTED = {
    "exact": "sufficient",
    "alternative": "sufficient",
    "insufficient": "insufficient",
    "reviewed_unresolved": "unresolved",
    "unreviewed_selected": "unresolved",
}
DECISIONS = {
    "semantic": SEMANTIC_LABELS + ("abstain",),
    "occurrence": OCCURRENCE_LABELS + ("abstain",),
}
ITEM_FIELDS = {
    "id",
    "case_id",
    "coordinate",
    "message",
    "quote",
    "semantic_expected",
    "occurrence_expected",
    "reference_kind",
    "selected_in",
}
ROW_FIELDS = {"item_id", "stage", "status", "decision", "elapsed_seconds"}
MAX_SECONDS = 86_400


def _identity(value):
    return type(value) is str and bool(value) and value == value.strip()


def _items(items):
    indexed = {}
    case_messages = {}
    coordinates = set()
    for item in items:
        if not isinstance(item, Mapping) or not ITEM_FIELDS <= set(item):
            raise ValueError("missing cohort item fields")
        iid, cid = item["id"], item["case_id"]
        if not _identity(iid) or not _identity(cid) or iid in indexed:
            raise ValueError("invalid or duplicate cohort identity")
        kind, semantic, occurrence = (
            item["reference_kind"],
            item["semantic_expected"],
            item["occurrence_expected"],
        )
        if (
            type(kind) is not str
            or kind not in KINDS_EXPECTED
            or semantic != KINDS_EXPECTED[kind]
            or (
                semantic == "sufficient"
                and (type(occurrence) is not str or occurrence not in OCCURRENCE_LABELS)
            )
            or (semantic != "sufficient" and occurrence is not None)
        ):
            raise ValueError("inconsistent reviewed label or reference kind")
        selected_in = item["selected_in"]
        if (
            not isinstance(selected_in, Mapping)
            or any(
                type(arm) is not str
                or arm not in ARMS
                or type(value) is not str
                or value not in OCCURRENCE_LABELS
                for arm, value in selected_in.items()
            )
            or (kind == "unreviewed_selected" and not selected_in)
        ):
            raise ValueError("invalid historical selection metadata")
        message, quote = item["message"], item["quote"]
        if (
            type(message) is not str
            or not message.strip()
            or type(quote) is not str
            or not quote.strip()
        ):
            raise ValueError("invalid source or candidate quote")
        if cid in case_messages and case_messages[cid] != message:
            raise ValueError("case source text differs")
        case_messages[cid] = message
        coord = _coordinate(item["coordinate"])
        ci, start, end = coord
        clauses = split_clauses(message)
        if ci > len(clauses) or end > len(clauses[ci - 1]) or clauses[ci - 1][start:end] != quote:
            raise ValueError("candidate is not anchored at the supplied coordinate")
        if (cid, coord) in coordinates:
            raise ValueError("duplicate case candidate coordinate")
        coordinates.add((cid, coord))
        indexed[iid] = item
    if not indexed:
        raise ValueError("empty diagnostic cohort")
    return indexed


def _rows(items, rows):
    expected = {(iid, "semantic") for iid in items}
    expected.update(
        (iid, "occurrence")
        for iid, item in items.items()
        if item["occurrence_expected"] is not None
    )
    actual = {}
    for row in rows:
        if not isinstance(row, Mapping) or not ROW_FIELDS <= set(row):
            raise ValueError("missing result row fields")
        iid, stage = row["item_id"], row["stage"]
        if (
            type(iid) is not str
            or type(stage) is not str
            or (iid, stage) not in expected
            or (iid, stage) in actual
        ):
            raise ValueError("out-of-scope or duplicate result row")
        status, decision, elapsed = row["status"], row["decision"], row["elapsed_seconds"]
        if (
            not _identity(status)
            or (status == "ok" and (type(decision) is not str or decision not in DECISIONS[stage]))
            or (status != "ok" and decision is not None)
        ):
            raise ValueError("invalid diagnostic decision or status")
        if (
            type(elapsed) not in (float, int)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("invalid bounded elapsed time")
        actual[iid, stage] = row
    if set(actual) != expected:
        raise ValueError("incomplete diagnostic result cohort")
    return actual


def _decision(row):
    return row["decision"] if row["status"] == "ok" else "invalid"


def _decision_counts(items, rows, stage):
    counts = Counter(dict.fromkeys((*DECISIONS[stage], "invalid"), 0))
    for item in items:
        counts[_decision(rows[item["id"], stage])] += 1
    return dict(counts)


def _unlabeled(items, rows):
    # Unresolved review rows and unknown actual selections are NOT negatives.
    return {"item_count": len(items), "decision_counts": _decision_counts(items, rows, "semantic")}


def _class_metrics(items, rows, stage, labels, expected_field):
    outcomes = labels + ("abstain", "invalid")
    matrix = {label: dict.fromkeys(outcomes, 0) for label in labels}
    counts = Counter(dict.fromkeys(outcomes, 0))
    for item in items:
        expected = item[expected_field]
        decision = _decision(rows[item["id"], stage])
        matrix[expected][decision] += 1
        counts[decision] += 1
    correct = sum(matrix[label][label] for label in labels)
    decisive = sum(counts[label] for label in labels)
    per_label = {}
    for label in labels:
        tp = matrix[label][label]
        target = sum(matrix[label].values())
        pred = counts[label]
        per_label[label] = {
            "support": target,
            "predicted": pred,
            "correct": tp,
            "precision": _ratio(tp, pred),
            "recall": _ratio(tp, target),
            "f1": _ratio(2 * tp, target + pred),
            "abstained": matrix[label]["abstain"],
            "invalid": matrix[label]["invalid"],
        }
    # A class absent from both truth and predictions has undefined F1, so
    # only defined classes enter the macro average. Abstentions/errors in
    # supported classes still reduce recall and F1 rather than disappearing.
    defined_f1 = [
        entry["f1"]["ratio"] for entry in per_label.values() if entry["f1"]["ratio"] is not None
    ]
    return {
        "item_count": len(items),
        "confusion": matrix,
        "decision_counts": dict(counts),
        "accuracy_all_inputs": _ratio(correct, len(items)),
        "accuracy_decisive_only": _ratio(correct, decisive),
        "decisive_coverage": _ratio(decisive, len(items)),
        "valid_response_rate": _ratio(len(items) - counts["invalid"], len(items)),
        "explicit_abstain_rate": _ratio(counts["abstain"], len(items)),
        "invalid_rate": _ratio(counts["invalid"], len(items)),
        "per_label": per_label,
        "macro_f1": sum(defined_f1) / len(defined_f1) if defined_f1 else None,
        "macro_f1_label_count": len(defined_f1),
    }


def _transitions(prior, new):
    counts = dict.fromkeys(("improved", "degraded", "unchanged_correct", "unchanged_incorrect"), 0)
    for was_correct, is_correct in zip(prior, new, strict=True):
        if is_correct != was_correct:
            counts["improved" if is_correct else "degraded"] += 1
        else:
            counts["unchanged_correct" if is_correct else "unchanged_incorrect"] += 1
    return counts


def _actual_arm(items, rows, arm):
    selected = [item for item in items if arm in item["selected_in"]]
    known = [item for item in selected if item["occurrence_expected"] is not None]
    semantic_known = [item for item in selected if item["semantic_expected"] != "unresolved"]
    unresolved = [item for item in selected if item["semantic_expected"] == "unresolved"]
    prior = [item["selected_in"][arm] == item["occurrence_expected"] for item in known]
    independent = [
        _decision(rows[item["id"], "occurrence"]) == item["occurrence_expected"] for item in known
    ]
    passed = [_decision(rows[item["id"], "semantic"]) == "sufficient" for item in known]
    coupled = [
        is_correct and sem_pass for is_correct, sem_pass in zip(independent, passed, strict=True)
    ]
    return {
        "selected_candidate_count": len(selected),
        "reference_kind_counts": {
            kind: sum(item["reference_kind"] == kind for item in selected)
            for kind in KINDS_EXPECTED
        },
        "semantic_verifier_decision_counts_all_selected": _decision_counts(
            selected, rows, "semantic"
        ),
        "semantic_known": _class_metrics(
            semantic_known, rows, "semantic", SEMANTIC_LABELS, "semantic_expected"
        ),
        "semantic_unresolved": _unlabeled(unresolved, rows),
        "occurrence_paired_known": {
            "item_count": len(known),
            "baseline_occurrence_accuracy": _ratio(sum(prior), len(known)),
            "independent_occurrence_accuracy": _ratio(sum(independent), len(known)),
            "semantic_pass_rate": _ratio(sum(passed), len(known)),
            "semantic_pass_and_occurrence_accuracy": _ratio(sum(coupled), len(known)),
            "baseline_to_independent_transitions": _transitions(prior, independent),
            "baseline_to_semantic_pass_and_occurrence_transitions": _transitions(prior, coupled),
            "independent_outcomes": _class_metrics(
                known, rows, "occurrence", OCCURRENCE_LABELS, "occurrence_expected"
            ),
        },
    }


def summarize(items, rows):
    """Validate planned per-span calls and score the fixed development cohort.

    Exactly one semantic call per cohort candidate, plus exactly one occurrence
    call per candidate with an adjudicated occurrence. Unknown semantics have
    decisions but no assigned correctness. The occurrence oracle and previous
    selected spans are distinct views of the same calls, not new observations.
    """
    indexed = _items(items)
    results = _rows(indexed, rows)
    cohort = list(indexed.values())
    semantic_known = [item for item in cohort if item["semantic_expected"] != "unresolved"]
    known_occurrence = [item for item in cohort if item["occurrence_expected"] is not None]
    selected = [item for item in cohort if item["selected_in"]]
    prior_unknown = [item for item in selected if item["semantic_expected"] == "unresolved"]
    return {
        "scope": "fixed_development_span_diagnostic; not_pipeline_or_service_accuracy",
        "semantic_scope": "sufficiency_for_full_reviewed_anchor; insufficiency_is_not_no_hazard; unresolved_excluded_from_accuracy",
        "occurrence_scope": "conditional_on_exact_or_reviewed_sufficient_supplied_span; no_selection_accuracy",
        "paired_scope": "fixed_prior_approved_known_candidates; no_reselection_or_historical_run_replacement; unresolved_decisions_only",
        "cohort": {
            "item_count": len(cohort),
            "case_count": len({item["case_id"] for item in cohort}),
            "reference_kind_counts": {
                kind: sum(item["reference_kind"] == kind for item in cohort)
                for kind in KINDS_EXPECTED
            },
            "semantic_known_count": len(semantic_known),
            "occurrence_known_count": len(known_occurrence),
            "prior_selected_union_count": len(selected),
            "prior_selected_unresolved_count": len(prior_unknown),
        },
        "attempts": {
            stage: {
                "planned_count": sum(s == stage for _, s in results),
                "status_counts": dict(
                    sorted(
                        Counter(
                            row["status"] for (iid, s), row in results.items() if s == stage
                        ).items()
                    )
                ),
            }
            for stage in STAGES
        },
        "semantic": {
            "reviewed_known": _class_metrics(
                semantic_known, results, "semantic", SEMANTIC_LABELS, "semantic_expected"
            ),
            "by_reviewed_kind": {
                kind: _class_metrics(
                    [item for item in semantic_known if item["reference_kind"] == kind],
                    results,
                    "semantic",
                    SEMANTIC_LABELS,
                    "semantic_expected",
                )
                for kind in ("exact", "alternative", "insufficient")
            },
            "unresolved_by_kind": {
                kind: _unlabeled(
                    [item for item in cohort if item["reference_kind"] == kind], results
                )
                for kind in ("reviewed_unresolved", "unreviewed_selected")
            },
        },
        "occurrence": {
            "all_known": _class_metrics(
                known_occurrence, results, "occurrence", OCCURRENCE_LABELS, "occurrence_expected"
            ),
            "exact_oracle": _class_metrics(
                [item for item in known_occurrence if item["reference_kind"] == "exact"],
                results,
                "occurrence",
                OCCURRENCE_LABELS,
                "occurrence_expected",
            ),
            "reviewed_alternative": _class_metrics(
                [item for item in known_occurrence if item["reference_kind"] == "alternative"],
                results,
                "occurrence",
                OCCURRENCE_LABELS,
                "occurrence_expected",
            ),
        },
        "actual_selected_union": {
            "item_count": len(selected),
            "known_semantic_count": sum(
                item["semantic_expected"] != "unresolved" for item in selected
            ),
            "known_occurrence_count": sum(
                item["occurrence_expected"] is not None for item in selected
            ),
            "semantic_verifier_decision_counts": _decision_counts(selected, results, "semantic"),
            "semantic_unresolved": _unlabeled(prior_unknown, results),
        },
        "actual_selected_by_arm": {arm: _actual_arm(cohort, results, arm) for arm in ARMS},
        "latency": {
            stage: {
                "all_attempts": _latencies(
                    [row["elapsed_seconds"] for (_, s), row in results.items() if s == stage]
                ),
                "valid_responses": _latencies(
                    [
                        row["elapsed_seconds"]
                        for (_, s), row in results.items()
                        if s == stage and row["status"] == "ok"
                    ]
                ),
            }
            for stage in STAGES
        },
    }
