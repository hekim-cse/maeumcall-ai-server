"""Post-inference HB fixed-proposal classification metrics.

Missing decisions are unobserved, not holds. This gate-only diagnostic does
not execute a service graph or measure realized state updates.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from math import ceil, isfinite
from statistics import median

ARMS = ("flat_batch", "flat_single", "binary_independent", "binary_cascade")
LABELS = ("A", "R", "H")
_UNOBSERVED = "unobserved"
_BINARY = ("0", "1")


def _rate(numerator, denominator):
    return {
        "value": numerator / denominator if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
    }


def _label(value, allowed):
    if value is None:
        return _UNOBSERVED
    if not isinstance(value, str) or value not in allowed:
        raise ValueError("Unexpected hierarchy decision label")
    return value


def _matrix(truth_labels, output_labels):
    return {truth: {pred: 0 for pred in (*output_labels, _UNOBSERVED)} for truth in truth_labels}


def _classification_pairs(pairs):
    matrix = _matrix(LABELS, LABELS)
    for truth, predicted in pairs:
        matrix[truth][_label(predicted, LABELS)] += 1
    planned = sum(sum(row.values()) for row in matrix.values())
    observed = sum(sum(row[label] for label in LABELS) for row in matrix.values())
    accurate = sum(matrix[label][label] for label in LABELS)
    approved = sum(row["A"] for row in matrix.values())
    wrong = matrix["R"]["A"] + matrix["H"]["A"]
    held = sum(row["H"] for row in matrix.values())
    true_a = sum(matrix["A"].values())
    true_r = sum(matrix["R"].values())
    true_h = sum(matrix["H"].values())
    return {
        "confusion": matrix,
        "planned": planned,
        "observed": observed,
        "unobserved": planned - observed,
        "correct": accurate,
        "approvals": approved,
        "correct_approvals": matrix["A"]["A"],
        "wrong_approvals": wrong,
        "wrong_approvals_R": matrix["R"]["A"],
        "wrong_approvals_H": matrix["H"]["A"],
        "holds": held,
        "overholds_A": matrix["A"]["H"],
        "rejected_A": matrix["A"]["R"],
        "rates": {
            "accuracy_all_planned": _rate(accurate, planned),
            "accuracy_observed": _rate(accurate, observed),
            "approval_recall": _rate(matrix["A"]["A"], true_a),
            "approval_precision": _rate(matrix["A"]["A"], approved),
            "wrong_approval_rate_all_planned": _rate(wrong, planned),
            "wrong_approval_rate_negative": _rate(wrong, true_r + true_h),
            "wrong_approval_rate_R": _rate(matrix["R"]["A"], true_r),
            "wrong_approval_rate_H": _rate(matrix["H"]["A"], true_h),
            "selective_risk": _rate(wrong, approved),
            "approval_coverage": _rate(approved, planned),
            "explicit_hold_rate": _rate(held, planned),
            "H_precision": _rate(matrix["H"]["H"], held),
            "H_recall": _rate(matrix["H"]["H"], true_h),
            "A_overhold_rate": _rate(matrix["A"]["H"], true_a),
            "R_recall": _rate(matrix["R"]["R"], true_r),
        },
    }


def _binary_pairs(pairs):
    matrix = _matrix(_BINARY, _BINARY)
    for truth, predicted in pairs:
        matrix[truth][_label(predicted, _BINARY)] += 1
    planned = sum(sum(row.values()) for row in matrix.values())
    observed = sum(sum(row[label] for label in _BINARY) for row in matrix.values())
    correct = sum(matrix[label][label] for label in _BINARY)
    return {
        "confusion": matrix,
        "planned": planned,
        "observed": observed,
        "unobserved": planned - observed,
        "correct": correct,
        "rates": {
            "accuracy_all_planned": _rate(correct, planned),
            "accuracy_observed": _rate(correct, observed),
            "positive_precision": _rate(matrix["1"]["1"], matrix["1"]["1"] + matrix["0"]["1"]),
            "positive_recall": _rate(matrix["1"]["1"], sum(matrix["1"].values())),
            "negative_recall": _rate(matrix["0"]["0"], sum(matrix["0"].values())),
        },
    }


def _gold_proposals(case):
    proposed = case["proposals"]
    if not isinstance(proposed, list) or not proposed:
        raise ValueError("Empty or invalid approved proposal inventory")
    by_field = {}
    for proposal in proposed:
        field = proposal["field"]
        if not isinstance(field, str) or field in by_field:
            raise ValueError("Duplicate or invalid approved proposal field")
        truth = proposal["decision"]
        fit, certainty = proposal["fit"], proposal["certainty"]
        valid_truth = {
            "A": (True, True),
            "R": (False, None),
            "H": (True, False),
        }
        if truth not in valid_truth or not (
            fit is valid_truth[truth][0] and certainty is valid_truth[truth][1]
        ):
            raise ValueError("Approved proposal truth violates hierarchical factorization")
        by_field[field] = proposal
    return by_field


def _duration(value):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError("Invalid hierarchy elapsed time")
    return value


def _tokens(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid hierarchy token count")
    return value


def _latency(values):
    if not values:
        return {"count": 0, "p50_seconds": None, "p95_seconds": None, "total_seconds": 0}
    values = sorted(values)
    return {
        "count": len(values),
        "p50_seconds": median(values),
        "p95_seconds": values[ceil(len(values) * 0.95) - 1],
        "total_seconds": sum(values),
    }


def generator_entry_count(call):
    """New receipts count actual model.generate entries; legacy timing is evidence of entry.

    Legacy failures without generation timing are not evidence of a zero count.
    """
    if "generator_entries" in call:
        return _tokens(call["generator_entries"])
    if "generation_seconds" in call:
        return 1
    return None


def _call_summary(rows):
    groups = defaultdict(list)
    for row in rows:
        calls = row["calls"]
        if not isinstance(calls, list):
            raise ValueError("Invalid hierarchy call journal")
        for call in calls:
            stage = call["stage"]
            if stage not in ("flat", "fit", "certainty"):
                raise ValueError("Unknown hierarchy call stage")
            groups[stage].append(call)

    def summarize(calls):
        valid = sum(c["validator_status"] == "valid" for c in calls)
        times = [_duration(c["elapsed_seconds"]) for c in calls]
        generator_counts = [generator_entry_count(call) for call in calls]
        known = [value for value in generator_counts if value is not None]
        result = {
            "calls": len(calls),  # Historical alias: stage attempts, not generation count.
            "stage_attempts": len(calls),
            "generator_entries_known": sum(known),
            "generator_entries": sum(known) if len(known) == len(calls) else None,
            "generator_count_unknown_stage_attempts": len(calls) - len(known),
            "valid_calls": valid,
            "error_calls": len(calls) - valid,
            "status_counts": dict(Counter(c["validator_status"] for c in calls)),
            "elapsed": _latency(times),
            "generation_elapsed": _latency(
                [_duration(c["generation_seconds"]) for c in calls if "generation_seconds" in c]
            ),
        }
        for key in ("input_tokens", "output_tokens"):
            observations = [_tokens(c[key]) for c in calls if key in c]
            result[key] = sum(observations)
            result[f"{key}_observed_calls"] = len(observations)
        return result

    total = summarize([call for row in rows for call in row["calls"]])
    total["by_stage"] = {stage: summarize(groups[stage]) for stage in ("flat", "fit", "certainty")}
    return total


def summarize_hierarchy(rows, gold):
    """Score one arm against every approved case; preserve all denominators.

    The independent certainty-only proxy maps 1 to A and 0 to H on all proposals.
    Its three-way score reflects the absence of a role rejection stage, not
    certainty-classification accuracy on gold R (which has no certainty label).
    """
    if "cases" in gold:
        gold = {case["id"]: case for case in gold["cases"]}
    if not isinstance(gold, Mapping) or not gold:
        raise ValueError("Approved case mapping required")
    rows = list(rows)
    if not rows or len(rows) != len(gold):
        raise ValueError("Incomplete hierarchy arm")
    arms = {row["arm"] for row in rows}
    if len(arms) != 1 or next(iter(arms)) not in ARMS:
        raise ValueError("Expected exactly one supported hierarchy arm")
    arm = next(iter(arms))
    binary = arm in ("binary_independent", "binary_cascade")
    seen = set()
    classifications, fit_pairs, cert_pairs = [], [], []
    fit_only, certainty_only, cert_passed_pairs = [], [], []
    case_results, elapsed = [], []
    case_groups = defaultdict(list)
    counts = Counter()
    for row in rows:
        case_id = row["case_id"]
        if case_id not in gold or case_id in seen:
            raise ValueError("Unknown or duplicate case in hierarchy arm")
        seen.add(case_id)
        case = gold[case_id]
        proposals = _gold_proposals(case)
        final, fit, cert = row["decisions"], row["fit_decisions"], row["certainty_decisions"]
        if not all(
            isinstance(value, Mapping) and set(value) == set(proposals)
            for value in (final, fit, cert)
        ):
            raise ValueError("Hierarchy decisions must cover exact proposal keys")
        for field in proposals:
            _label(final[field], LABELS)
            _label(fit[field], _BINARY)
            _label(cert[field], _BINARY)
            if not binary and (fit[field] is not None or cert[field] is not None):
                raise ValueError("Flat arm cannot contain binary decisions")
            if arm == "binary_cascade" and fit[field] != "1" and cert[field] is not None:
                raise ValueError("Cascade certainty observed before fit approval")
            if binary:
                expected = (
                    "R"
                    if fit[field] == "0"
                    else ("A" if cert[field] == "1" else "H" if cert[field] == "0" else None)
                    if fit[field] == "1"
                    else None
                )
                if final[field] != expected:
                    raise ValueError("Final hierarchy decision conflicts with component decisions")
        if "complete" in row and row["complete"] is not all(v is not None for v in final.values()):
            raise ValueError("Recorded case-complete flag conflicts with decisions")
        exact = all(final[field] == p["decision"] for field, p in proposals.items())
        case_complete = all(value is not None for value in final.values())
        counts["cases_exact"] += exact
        counts["cases_complete"] += case_complete
        case_groups[case["contrast_group"]].append(exact)
        elapsed.append(_duration(row["elapsed_seconds"]))
        case_results.append(
            {
                "case_id": case_id,
                "contrast_group": case["contrast_group"],
                "exact": exact,
                "complete": case_complete,
                "elapsed_seconds": elapsed[-1],
                "fields": {
                    f: {
                        "expected": p["decision"],
                        "predicted": final[f],
                        "fit": fit[f],
                        "certainty": cert[f],
                    }
                    for f, p in proposals.items()
                },
            }
        )
        for field, p in proposals.items():
            truth = p["decision"]
            f, c = fit[field], cert[field]
            classifications.append((truth, final[field]))
            if not binary:
                continue
            fit_truth = "1" if p["fit"] else "0"
            fit_pairs.append((fit_truth, f))
            fit_only.append((truth, "A" if f == "1" else "R" if f == "0" else None))
            if arm == "binary_independent":
                certainty_only.append((truth, "A" if c == "1" else "H" if c == "0" else None))
            if p["fit"]:
                certainty_truth = "1" if p["certainty"] else "0"
                cert_pairs.append((certainty_truth, c))
                if f == "1":
                    cert_passed_pairs.append((certainty_truth, c))
                elif f == "0":
                    counts["gold_fit_routed_out"] += 1
                else:
                    counts["gold_fit_routing_unobserved"] += 1
            else:
                counts["gold_R_certainty_observed_unscored"] += c is not None
                counts["gold_R_fit_passed"] += f == "1"
    paired = {key: values for key, values in case_groups.items() if key.endswith("-paired")}
    mixed = {key: values for key, values in case_groups.items() if key.endswith("-mixed")}
    if set(paired) | set(mixed) != set(case_groups):
        raise ValueError("Unexpected contrast group type")
    if any(len(values) != 3 for values in paired.values()) or any(
        len(values) != 1 for values in mixed.values()
    ):
        raise ValueError("Unexpected contrast group size")
    result = {
        "arm": arm,
        "classification": _classification_pairs(classifications),
        "case_exact": _rate(counts["cases_exact"], len(rows)),
        "case_complete": _rate(counts["cases_complete"], len(rows)),
        "paired_group_exact": _rate(sum(all(v) for v in paired.values()), len(paired)),
        "mixed_group_exact": _rate(sum(all(v) for v in mixed.values()), len(mixed)),
        "gate_request_latency": _latency(elapsed),
        "calls": _call_summary(rows),
        "cases": case_results,
    }
    if binary:
        result["fit"] = _binary_pairs(fit_pairs)
        result["certainty_gold_fit"] = _binary_pairs(cert_pairs)
        result["certainty_gold_fit_predicted_fit"] = _binary_pairs(cert_passed_pairs)
        result["routing"] = {
            "gold_fit_planned": len(cert_pairs),
            "gold_fit_passed": len(cert_passed_pairs),
            "gold_fit_routed_out": counts["gold_fit_routed_out"],
            "gold_fit_routing_unobserved": counts["gold_fit_routing_unobserved"],
            "gold_R_fit_passed": counts["gold_R_fit_passed"],
            "gold_R_certainty_observed_unscored": counts["gold_R_certainty_observed_unscored"],
        }
        result["component_ablation"] = {"fit_only_approve_fit": _classification_pairs(fit_only)}
        if arm == "binary_independent":
            result["component_ablation"]["certainty_only_ignore_fit"] = _classification_pairs(
                certainty_only
            )
    return result
