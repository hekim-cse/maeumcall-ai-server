"""Pure fixed-span ablation metrics for wording, enum order and JSON constraints.

Only adjudicated labels enter the planned calls. Supplied spans are oracle
inputs for occurrence classification, not extraction or safety-routing outputs.
Contrasts are descriptive paired observations; candidates sharing a source
utterance are correlated, so they are not independent clinical/event samples.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping

from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import (
    ARMS as PRIOR_ARMS,
)
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import (
    DECISIONS,
    KINDS_EXPECTED,
    MAX_SECONDS,
    OCCURRENCE_LABELS,
    ROW_FIELDS,
    SEMANTIC_LABELS,
    _class_metrics,
    _decision,
    _identity,
    _items,
    _transitions,
)
from experiments.as_safety_v2.staged_scoring import _latencies, _ratio

STAGE_ARMS = {
    "semantic": ("baseline", "wording", "enum_reverse", "json_only"),
    "occurrence": ("baseline", "contrast"),
}
LABELS = {"semantic": SEMANTIC_LABELS, "occurrence": OCCURRENCE_LABELS}
EXPECTED = {"semantic": "semantic_expected", "occurrence": "occurrence_expected"}
STRESS_KINDS = ("stress_hypothetical", "stress_control")


def _validate_items(items):
    # Use the original anchor/cohort validator for every candidate, including
    # stress spans. The temporary normalized labels serve only that structural
    # validation: stress spans never acquire a known semantic truth.
    original, validated = [], []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("invalid ablation cohort item")
        scope = item.get("scope", "primary")
        if scope == "hypothetical_stress":
            kind, occurrence = item.get("reference_kind"), item.get("occurrence_expected")
            if (
                kind not in STRESS_KINDS
                or item.get("semantic_expected") != "unresolved"
                or not isinstance(item.get("selected_in"), Mapping)
                or item["selected_in"]
                or (kind == "stress_hypothetical" and occurrence != "nonoccurring")
                or (kind == "stress_control" and occurrence not in ("observed", "uncertain"))
            ):
                raise ValueError("invalid occurrence-only stress label or selection metadata")
            validated.append({**item, "reference_kind": "exact", "semantic_expected": "sufficient"})
        elif scope == "primary":
            validated.append(item)
        else:
            raise ValueError("unknown ablation cohort scope")
        original.append(item)
    _items(validated)
    return {item["id"]: item for item in original}


def _eligible(items, stage):
    labels = LABELS[stage]
    return [item for item in items if item[EXPECTED[stage]] in labels]


def _rows(indexed, rows):
    expected = {
        (item["id"], stage, arm)
        for stage, arms in STAGE_ARMS.items()
        for item in _eligible(indexed.values(), stage)
        for arm in arms
    }
    actual = {}
    for row in rows:
        if not isinstance(row, Mapping) or not ROW_FIELDS | {"arm"} <= set(row):
            raise ValueError("missing ablation result row fields")
        iid, stage, arm = row["item_id"], row["stage"], row["arm"]
        if (
            any(type(value) is not str for value in (iid, stage, arm))
            or (iid, stage, arm) not in expected
            or (iid, stage, arm) in actual
        ):
            raise ValueError("out-of-scope or duplicate ablation result row")
        status, decision, elapsed = row["status"], row["decision"], row["elapsed_seconds"]
        if (
            not _identity(status)
            or (status == "ok" and (type(decision) is not str or decision not in DECISIONS[stage]))
            or (status != "ok" and decision is not None)
        ):
            raise ValueError("invalid ablation decision or status")
        if (
            type(elapsed) not in (int, float)
            or not 0 <= elapsed <= MAX_SECONDS
            or not math.isfinite(elapsed)
        ):
            raise ValueError("invalid bounded elapsed time")
        actual[iid, stage, arm] = row
    if set(actual) != expected:
        raise ValueError("incomplete ablation result cohort")
    return actual


def _view(items, results, stage, arm):
    return {(item["id"], stage): results[item["id"], stage, arm] for item in items}


def _metrics(items, rows, stage):
    return _class_metrics(items, rows, stage, LABELS[stage], EXPECTED[stage])


def _kind_metrics(items, rows, stage):
    return {
        kind: _metrics([item for item in items if item["reference_kind"] == kind], rows, stage)
        for kind in ("exact", "alternative", "insufficient")
        if stage == "semantic" or kind != "insufficient"
    }


def _latency(rows):
    return {
        "all_attempts": _latencies([row["elapsed_seconds"] for row in rows.values()]),
        "valid_responses": _latencies(
            [row["elapsed_seconds"] for row in rows.values() if row["status"] == "ok"]
        ),
    }


def _semantic_errors(metrics):
    matrix = metrics["confusion"]
    sufficient, insufficient = matrix["sufficient"], matrix["insufficient"]
    return {
        "sufficient_false_reject_rate": _ratio(
            sufficient["insufficient"], sum(sufficient.values())
        ),
        "sufficient_abstain_rate": _ratio(sufficient["abstain"], sum(sufficient.values())),
        "sufficient_invalid_rate": _ratio(sufficient["invalid"], sum(sufficient.values())),
        "insufficient_false_accept_rate": _ratio(
            insufficient["sufficient"], sum(insufficient.values())
        ),
    }


def _occurrence_errors(metrics):
    row = metrics["confusion"]["nonoccurring"]
    return {
        "nonoccurring_false_observed_rate": _ratio(row["observed"], sum(row.values())),
        "nonoccurring_false_uncertain_rate": _ratio(row["uncertain"], sum(row.values())),
        "nonoccurring_abstain_rate": _ratio(row["abstain"], sum(row.values())),
        "nonoccurring_invalid_rate": _ratio(row["invalid"], sum(row.values())),
    }


def _summarize_arm(items, results, stage, arm):
    rows = _view(items, results, stage, arm)
    metrics = _metrics(items, rows, stage)
    kinds = _kind_metrics(items, rows, stage)
    common = {
        "metrics": metrics,
        "source_case_count": len({item["case_id"] for item in items}),
        "status_counts": dict(sorted(Counter(row["status"] for row in rows.values()).items())),
        "latency": _latency(rows),
    }
    if stage == "semantic":
        return {**common, "by_reviewed_kind": kinds, **_semantic_errors(metrics)}
    return {
        **common,
        "exact_oracle": kinds["exact"],
        "reviewed_alternative": kinds["alternative"],
        **_occurrence_errors(metrics),
    }


def _majority(items, stage):
    # Descriptive class-prior baseline, computed on the same reviewed labels;
    # it is not an independently trained or held-out competing model.
    labels = LABELS[stage]
    support = Counter(item[EXPECTED[stage]] for item in items)
    majority = max(labels, key=lambda label: support[label]) if items else None
    rows = {(item["id"], stage): {"status": "ok", "decision": majority} for item in items}
    return {"constant_decision": majority, "metrics": _metrics(items, rows, stage)}


def _difference(before, after):
    return after - before if before is not None and after is not None else None


def _paired(items, results, stage, arm):
    prior = _view(items, results, stage, "baseline")
    new = _view(items, results, stage, arm)
    expected = EXPECTED[stage]
    decisions = LABELS[stage] + ("abstain", "invalid")
    transition_matrix = {label: dict.fromkeys(decisions, 0) for label in decisions}
    prior_correct, new_correct = [], []
    by_case = defaultdict(int)
    by_label = defaultdict(list)
    deltas, valid_deltas = [], []
    for item in items:
        iid = item["id"]
        before, after = prior[iid, stage], new[iid, stage]
        old_label, next_label = _decision(before), _decision(after)
        transition_matrix[old_label][next_label] += 1
        matched_old, matched_new = old_label == item[expected], next_label == item[expected]
        prior_correct.append(matched_old)
        new_correct.append(matched_new)
        by_case[item["case_id"]] += int(matched_new) - int(matched_old)
        by_label[item[expected]].append((matched_old, matched_new))
        delta = after["elapsed_seconds"] - before["elapsed_seconds"]
        deltas.append(delta)
        if before["status"] == after["status"] == "ok":
            valid_deltas.append(delta)
    prior_metrics, next_metrics = _metrics(items, prior, stage), _metrics(items, new, stage)
    source_direction = {"positive_net": 0, "negative_net": 0, "zero_net": 0}
    for delta in by_case.values():
        source_direction[
            "positive_net" if delta > 0 else "negative_net" if delta < 0 else "zero_net"
        ] += 1
    return {
        "item_count": len(items),
        "source_case_count": len(by_case),
        "correctness_transitions": _transitions(prior_correct, new_correct),
        "decision_transition_counts": transition_matrix,
        "changed_decision_count": sum(
            count
            for old_label, row in transition_matrix.items()
            for next_label, count in row.items()
            if old_label != next_label
        ),
        "correctness_transitions_by_true_label": {
            label: _transitions(
                [old for old, _ in by_label[label]], [next_ for _, next_ in by_label[label]]
            )
            for label in LABELS[stage]
        },
        "accuracy_delta": _difference(
            prior_metrics["accuracy_all_inputs"]["ratio"],
            next_metrics["accuracy_all_inputs"]["ratio"],
        ),
        "macro_f1_delta": _difference(prior_metrics["macro_f1"], next_metrics["macro_f1"]),
        "recall_delta_by_true_label": {
            label: _difference(
                prior_metrics["per_label"][label]["recall"]["ratio"],
                next_metrics["per_label"][label]["recall"]["ratio"],
            )
            for label in LABELS[stage]
        },
        "source_case_net_correctness_direction": source_direction,
        "latency_delta_arm_minus_baseline": {
            "all_paired_attempts": _latencies(deltas),
            "common_valid_responses": _latencies(valid_deltas),
        },
    }


def _prior_selected(items, results, prior_arm):
    selected = [item for item in items if prior_arm in item["selected_in"]]
    known = _eligible(selected, "occurrence")
    original_correct = [
        item["selected_in"][prior_arm] == item["occurrence_expected"] for item in known
    ]
    current = {}
    for arm in STAGE_ARMS["occurrence"]:
        rows = _view(known, results, "occurrence", arm)
        matched = [
            _decision(rows[item["id"], "occurrence"]) == item["occurrence_expected"]
            for item in known
        ]
        current[arm] = {
            "metrics": _metrics(known, rows, "occurrence"),
            "historical_to_current_transitions": _transitions(original_correct, matched),
        }
    semantic_known = _eligible(selected, "semantic")
    return {
        "all_historical_selected_count": len(selected),
        "known_semantic_count": len(semantic_known),
        "known_occurrence_count": len(known),
        "unresolved_semantic_count_excluded": sum(
            item["semantic_expected"] == "unresolved" for item in selected
        ),
        "historical_occurrence_accuracy": _ratio(sum(original_correct), len(known)),
        "occurrence_current_arms": current,
        "occurrence_contrast_vs_current_baseline": _paired(
            known, results, "occurrence", "contrast"
        ),
        "semantic_current_arms": {
            arm: _metrics(
                semantic_known, _view(semantic_known, results, "semantic", arm), "semantic"
            )
            for arm in STAGE_ARMS["semantic"]
        },
    }


def _stress_summary(items, results):
    arms = {}
    for arm in STAGE_ARMS["occurrence"]:
        view = _view(items, results, "occurrence", arm)
        metrics = _metrics(items, view, "occurrence")
        arms[arm] = {
            "metrics": metrics,
            **_occurrence_errors(metrics),
            "by_stress_kind": {
                kind: _metrics(
                    [item for item in items if item["reference_kind"] == kind], view, "occurrence"
                )
                for kind in STRESS_KINDS
            },
            "status_counts": dict(sorted(Counter(row["status"] for row in view.values()).items())),
            "latency": _latency(view),
        }
    return {
        "scope": "separate_previously_reviewed_hypothetical_and_control_stress; no_semantic_labels; no_primary_metric_pooling",
        "item_count": len(items),
        "source_case_count": len({item["case_id"] for item in items}),
        "reference_kind_counts": {
            kind: sum(item["reference_kind"] == kind for item in items) for kind in STRESS_KINDS
        },
        "majority_baseline": _majority(items, "occurrence"),
        "arms": arms,
        "paired_vs_baseline": {"contrast": _paired(items, results, "occurrence", "contrast")},
    }


def summarize(items, rows):
    """Recompute all arm summaries from exact known-label request keys only.

    Additional runner metadata is ignored here and validated by the public
    auditor. Rows with unknown/unresolved truth or missing/duplicate arm
    keys are rejected; model decisions never supply replacement labels.
    """
    indexed = _validate_items(items)
    cohort = [item for item in indexed.values() if item.get("scope", "primary") == "primary"]
    stress = [item for item in indexed.values() if item.get("scope") == "hypothetical_stress"]
    results = _rows(indexed, rows)
    stages = {stage: _eligible(cohort, stage) for stage in STAGE_ARMS}
    return {
        "scope": "fixed_reviewed_span_ablation; not_pipeline_or_service_accuracy",
        "semantic_scope": "full_anchor_sufficiency; insufficiency_is_not_no_hazard; unresolved_excluded",
        "occurrence_scope": "conditional_on_supplied_exact_or_reviewed_sufficient_span; no_selection_accuracy",
        "paired_scope": "same_candidate_across_arms; descriptive_only; same_source_spans_correlated; latency_includes_failed_attempts",
        "majority_baseline_scope": "constant_most_supported_label_on_same_reviewed_items; not_a_model_or_held_out_comparator; ties_follow_label_order",
        "cohort": {
            "item_count": len(cohort),
            "case_count": len({item["case_id"] for item in cohort}),
            "reference_kind_counts": {
                kind: sum(item["reference_kind"] == kind for item in cohort)
                for kind in KINDS_EXPECTED
            },
            "semantic_known_count": len(stages["semantic"]),
            "semantic_unresolved_count_excluded": len(cohort) - len(stages["semantic"]),
            "occurrence_known_count": len(stages["occurrence"]),
            "stage_source_case_counts": {
                stage: len({item["case_id"] for item in stage_items})
                for stage, stage_items in stages.items()
            },
        },
        "planned_call_count": len(results),
        **{
            stage: {
                "majority_baseline": _majority(stages[stage], stage),
                "arms": {arm: _summarize_arm(stages[stage], results, stage, arm) for arm in arms},
                "paired_vs_baseline": {
                    arm: _paired(stages[stage], results, stage, arm)
                    for arm in arms
                    if arm != "baseline"
                },
            }
            for stage, arms in STAGE_ARMS.items()
        },
        "actual_selected_by_arm": {
            prior_arm: _prior_selected(cohort, results, prior_arm) for prior_arm in PRIOR_ARMS
        },
        "hypothetical_stress": _stress_summary(stress, results),
    }
