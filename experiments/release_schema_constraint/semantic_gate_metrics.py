"""Post-inference metrics for independent action and typed candidate gates."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from math import ceil
from statistics import median

from experiments.release_schema_constraint.candidate_metrics import _matches_source


def _is_positive(candidate: Mapping, case: Mapping) -> bool:
    field = candidate["field"]
    spec = case["expected"]["typed_fields"].get(field)
    if spec is None or spec["operation"] not in {"N", "C"}:
        return False
    return _matches_source(field, candidate, spec["source"], case["user_message"])


def summarize_gates(rows, gold):
    """Separate generated candidates, gate decisions, and downstream selection."""
    totals = Counter(
        {
            key: 0
            for key in (
                "requests",
                "scope_observed",
                "scope_correct",
                "scope_false_proceed",
                "scope_false_unknown",
                "field_observed",
                "field_positive_candidates",
                "field_negative_candidates",
                "field_positive_accepted",
                "field_positive_rejected",
                "field_positive_held",
                "field_negative_accepted",
                "field_negative_rejected",
                "field_negative_held",
                "field_labeled_candidates",
                "field_label_correct",
                "field_reject_expected",
                "field_hold_expected",
                "field_reject_false_accept",
                "field_hold_false_accept",
                "field_unlabeled_negative",
                "post_gate_positive_planned",
                "post_gate_positive_retained",
                "gate_calls",
                "gate_errors",
                "final_calls",
                "total_model_calls",
                "total_input_tokens",
                "total_output_tokens",
            )
        }
    )
    request_times = []
    for row in rows:
        case = gold[row["case_id"]]
        if "elapsed_seconds" in row:
            request_times.append(row["elapsed_seconds"])
        totals["requests"] += 1
        action = row.get("scope_gate_action")
        expected = case["expected"]["user_action"]
        if action is not None:
            totals["scope_observed"] += 1
            totals["scope_correct"] += action == expected
            totals["scope_false_proceed"] += (
                action == "continue_collecting" and expected == "unknown"
            )
            totals["scope_false_unknown"] += (
                action == "unknown" and expected == "continue_collecting"
            )
        original = row.get("candidate_rows", [])
        if "field_gate_decisions" in row:
            decisions = row["field_gate_decisions"]
            eligible = {
                f"{c['field']}__{c['selection_id']}": c
                for c in original
                if c["selection_id"] is not None
            }
            if set(decisions) != set(eligible):
                raise ValueError(
                    "Recorded field gate decisions do not cover original selectable candidates"
                )
            totals["field_observed"] += 1
            for key, candidate in eligible.items():
                label = decisions[key]
                kind = "positive" if _is_positive(candidate, case) else "negative"
                decision = {"A": "accepted", "R": "rejected", "H": "held"}[label]
                totals[f"field_{kind}_candidates"] += 1
                totals[f"field_{kind}_{decision}"] += 1
                # Exact A/R/H labels are separately reviewed only on the new
                # cohort. Older RG fixtures have binary update truth only.
                if kind == "positive":
                    truth = "A"
                else:
                    matches = [
                        item["gate_decision"]
                        for item in case.get("distractors", [])
                        if item.get("gate_decision") in {"R", "H"}
                        and _matches_source(
                            candidate["field"], candidate, item["source"], case["user_message"]
                        )
                        and item["field"] == candidate["field"]
                    ]
                    if len(matches) > 1:
                        raise ValueError("Duplicate reviewed distractor label")
                    truth = matches[0] if matches else None
                    if truth is None:
                        totals["field_unlabeled_negative"] += 1
                if truth is not None:
                    totals["field_labeled_candidates"] += 1
                    totals["field_label_correct"] += truth == label
                    if truth in {"R", "H"}:
                        expected_kind = "reject" if truth == "R" else "hold"
                        totals[f"field_{expected_kind}_expected"] += 1
                        totals[f"field_{expected_kind}_false_accept"] += label == "A"
        # Denominator is all planned target updates, including failed gates and
        # missing candidates. Baseline uses its original inventory as post gate.
        post = row.get("post_gate_rows", original if "gate_attempts" not in row else [])
        for field, spec in case["expected"]["typed_fields"].items():
            if spec["operation"] in {"N", "C"}:
                totals["post_gate_positive_planned"] += 1
                totals["post_gate_positive_retained"] += any(
                    c["selection_id"] is not None
                    and c["selection_id"].startswith(spec["operation"])
                    and _matches_source(field, c, spec["source"], case["user_message"])
                    for c in post
                )
        gates = row.get("gate_attempts", [])
        final = row.get("attempts", [])
        totals["gate_calls"] += len(gates)
        totals["gate_errors"] += sum(a.get("validator_status") != "valid" for a in gates)
        totals["final_calls"] += len(final)
        totals["total_model_calls"] += len(gates) + len(final)
        totals["total_input_tokens"] += sum(a.get("input_tokens", 0) for a in [*gates, *final])
        totals["total_output_tokens"] += sum(a.get("output_tokens", 0) for a in [*gates, *final])
        for attempt in [*gates, *final]:
            stage = attempt.get("stage", "final")
            if stage != "final":
                totals[f"{stage}_calls"] += 1
            for metric in ("input_tokens", "output_tokens", "generation_seconds"):
                totals[f"{stage}_{metric}"] += attempt.get(metric, 0)
    summary = dict(totals)
    if request_times:
        times = sorted(request_times)
        summary["request_p50_seconds"] = median(times)
        summary["request_p95_nearest_rank_seconds"] = times[ceil(0.95 * len(times)) - 1]
    return summary
