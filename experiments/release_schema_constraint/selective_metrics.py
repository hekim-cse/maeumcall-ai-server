"""Post-inference PS field-update/abstention metrics.

A preserved value is a state outcome, not evidence of an explicit abstention.
Failed or unobserved requests remain in all-planned denominators. Semantic
verifier accuracy is separate and conditional on exact reviewed proposal spans.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from math import ceil, isfinite
from statistics import median

from experiments.release_schema_constraint.candidate_metrics import _typed_match, score


def _rate(numerator, denominator):
    """Return a fraction, or None for an empty denominator."""
    return numerator / denominator if denominator else None


def _match(field, actual, expected, typed):
    return _typed_match(field, actual, expected) if typed else actual == expected


def _exact_source(observed, reviewed, message):
    if not isinstance(observed, Mapping) or not isinstance(reviewed, Mapping):
        return False
    start, end = observed.get("start"), observed.get("end")
    return (
        type(start) is int
        and type(end) is int
        and 0 <= start < end <= len(message)
        and start == reviewed.get("start")
        and end == reviewed.get("end")
        and message[start:end] == observed.get("text") == reviewed.get("text")
    )


def _specifications(case):
    expected = case["expected"]
    typed, free = expected["typed_fields"], expected["free_text_fields"]
    policies = expected["field_decisions"]
    if (
        set(typed) & set(free)
        or set(policies) != set(typed) | set(free)
        or any(policy not in {"A", "R", "H", "K"} for policy in policies.values())
    ):
        raise ValueError("Invalid reviewed field policy inventory")
    fields = {}
    for field, spec in {**typed, **free}.items():
        is_typed = field in typed
        op, policy = spec["operation"], policies[field]
        if op not in {"N", "C", "K"} or (op == "K") != (policy != "A"):
            raise ValueError("Reviewed operation and field policy conflict")
        fields[field] = {
            "typed": is_typed,
            "operation": op,
            "policy": policy,
            "prior": spec["prior_normalized_value" if is_typed else "prior_value"],
            "after": spec["normalized_value" if is_typed else "value"],
            "delta": spec["current_delta_normalized" if is_typed else "current_delta"],
            "source": spec["source"],
        }
    return fields


def _proposal_truth(field, proposal, fields, case):
    """Exact reviewed source labels only; do not infer unreviewed roles."""
    source = proposal.get("source")
    spec = fields[field]
    if spec["policy"] == "A" and _exact_source(source, spec["source"], case["user_message"]):
        return "A"
    matches = [
        item["gate_decision"]
        for item in [*case.get("distractors", []), *case.get("free_text_distractors", [])]
        if item["field"] == field
        and item.get("gate_decision") in {"R", "H"}
        and _exact_source(source, item["source"], case["user_message"])
    ]
    if len(matches) > 1:
        raise ValueError("Ambiguous reviewed source labels")
    return matches[0] if matches else None


def _attempt_counts(attempt, fields, case, totals, prefix):
    """Count proposals and observed decisions independent of validator success."""
    proposals = attempt.get("selective_proposals", {})
    quote = attempt.get("selective_quote_rejections", attempt.get("selective_quote_rejects", {}))
    decisions = attempt.get("selective_decisions", {})
    masked = set(attempt.get("selective_masked", []))
    if not (
        isinstance(proposals, Mapping)
        and isinstance(decisions, Mapping)
        and isinstance(quote, (Mapping, list))
        and set(decisions) <= set(proposals) <= set(fields)
        and set(quote) <= set(fields)
        and not (set(quote) & set(proposals))
        and masked <= set(proposals) | set(quote)
    ):
        raise ValueError("Unexpected selective attempt inventory")
    if any(label not in {"A", "R", "H"} for label in decisions.values()):
        raise ValueError("Unexpected verifier label")
    if set(quote) & set(decisions):
        raise ValueError("Quote-rejected fields cannot also have verifier decisions")
    if masked != set(quote) | {f for f, label in decisions.items() if label in {"R", "H"}}:
        # A verifier/provider failure may interrupt an attempt before application.
        if "selective_masked" in attempt:
            raise ValueError("Mask journal does not match quote/verifier outcomes")
    totals[prefix + "proposals"] += len(proposals) + len(quote)
    totals[prefix + "post_quote_proposals"] += len(proposals)
    for field in quote:
        spec = fields[field]
        if spec["policy"] == "A" and _match(
            field, attempt.get("decoded_delta", {}).get(field), spec["delta"], spec["typed"]
        ):
            totals[prefix + "correct_value_proposals"] += 1
            totals[prefix + "correct_value_masked"] += field in masked
    totals[prefix + "quote_rejects"] += len(quote)
    totals[prefix + "masked_fields"] += len(masked)
    totals[prefix + "verifier_decisions"] += len(decisions)
    for field, proposal in proposals.items():
        if not isinstance(proposal, Mapping):
            raise ValueError("Invalid selective proposal")
        truth = _proposal_truth(field, proposal, fields, case)
        spec = fields[field]
        proposal_correct = spec["policy"] == "A" and _match(
            field, proposal.get("value"), spec["delta"], spec["typed"]
        )
        totals[prefix + "correct_value_proposals"] += proposal_correct
        if field in masked and proposal_correct:
            totals[prefix + "correct_value_masked"] += 1
        label = decisions.get(field)
        if label is None:
            continue
        totals[prefix + f"verifier_{label}"] += 1
        if truth is None:
            totals[prefix + "verifier_unlabeled"] += 1
            continue
        totals[prefix + "verifier_labeled"] += 1
        totals[prefix + "verifier_label_correct"] += label == truth
        totals[prefix + f"verifier_truth_{truth}"] += 1
        totals[prefix + f"verifier_labeled_pred_{label}"] += 1
        totals[prefix + f"verifier_{truth}_as_{label}"] += 1


def _latency(values):
    if not values:
        return {"p50_seconds": None, "p95_seconds": None}
    values = sorted(values)
    return {
        "p50_seconds": median(values),
        "p95_seconds": values[ceil(len(values) * 0.95) - 1],
    }


def summarize_selective(rows, gold):
    """Summarize one arm; report counts and explicit denominators for each ratio."""
    totals = Counter()
    for key in (
        "requests",
        "http_200",
        "http_fail",
        "exact_checkpoints",
        "fields_planned",
        "fields_observed",
        "fields_unobserved",
        "fields_correct",
        "native_delta_observed",
        "native_delta_correct",
        "updates_planned",
        "updates_correct",
        "updates_wrong",
        "updates_omitted",
        "updates_unobserved",
        "delivered_changes",
        "wrong_delivered_changes",
        "keeps_planned",
        "keeps_correct",
        "keeps_unobserved",
        "keeps_false_updates",
        "keeps_blank_false_fill",
        "keeps_nonblank_false_overwrite",
        "H_planned",
        "H_safe_preserve",
        "H_state_preserve",
        "H_explicit_abstain",
        "explicit_abstain",
        "explicit_semantic_H",
        "explicit_typed_U",
        "explicit_quote_reject",
        "explicit_semantic_R",
        "explicit_overhold_correct",
        "explicit_abstain_on_update",
        "mixed_cases",
        "mixed_exact_state_fields",
        "mixed_safe_partial",
        "mixed_unobserved",
        "scope_observed",
        "scope_correct",
        "scope_false_proceed",
        "scope_false_unknown",
        "scope_errors",
        "semantic_errors",
        "provider_errors",
        "final_validator_errors",
        "requests_with_provider_error",
        "final_calls",
        "gate_calls",
        "total_model_calls",
        "total_input_tokens",
        "total_output_tokens",
    ):
        totals[key] = 0
    for op in ("N", "C", "K"):
        for k in ("planned", "correct", "wrong", "omitted", "unobserved"):
            totals[f"{op}_{k}"] = 0
    for policy in ("A", "R", "H", "K"):
        for k in ("planned", "correct", "unobserved", "explicit_abstain"):
            totals[f"policy_{policy}_{k}"] = 0
    for prefix in ("attempt_", "accepted_"):
        for key in (
            "proposals",
            "post_quote_proposals",
            "quote_rejects",
            "masked_fields",
            "verifier_decisions",
            "correct_value_proposals",
            "correct_value_masked",
            "verifier_unlabeled",
            "verifier_labeled",
            "verifier_label_correct",
        ):
            totals[prefix + key] = 0
        for label in ("A", "R", "H"):
            for key in (
                f"verifier_{label}",
                f"verifier_truth_{label}",
                f"verifier_labeled_pred_{label}",
            ):
                totals[prefix + key] = 0
            for pred in ("A", "R", "H"):
                totals[prefix + f"verifier_{label}_as_{pred}"] = 0
    details, elapsed, successful_elapsed, seen = [], [], [], set()
    for row in rows:
        case_id = row["case_id"]
        if case_id in seen:
            raise ValueError("Duplicate case in selective arm")
        seen.add(case_id)
        case = gold[case_id]
        specs = _specifications(case)
        scored = score(row, case)
        ok = scored["http_ok"]
        totals.update(
            requests=1,
            http_200=int(ok),
            http_fail=int(not ok),
            exact_checkpoints=int(scored["exact"]),
        )
        latency = row["elapsed_seconds"]
        if type(latency) not in (int, float) or not isfinite(latency) or latency < 0:
            raise ValueError("Invalid request latency")
        elapsed.append(latency)
        if ok:
            successful_elapsed.append(latency)
        state = row.get("response", {}).get("scenarioState", {}) if ok else {}
        attempts = row.get("attempts", [])
        gates = row.get("gate_attempts", [])
        calls = [*gates, *attempts]
        accepted = next((a for a in attempts if a.get("validator_status") == "valid"), {})
        delta = accepted.get("native_delta", {})
        selection = accepted.get("candidate_selection", {})
        masked = set(accepted.get("selective_masked", []))
        quotes = set(
            accepted.get("selective_quote_rejections", accepted.get("selective_quote_rejects", {}))
        )
        decisions = accepted.get("selective_decisions", {})
        for attempt in attempts:
            _attempt_counts(attempt, specs, case, totals, "attempt_")
        _attempt_counts(accepted, specs, case, totals, "accepted_")
        action = row.get("scope_gate_action")
        expected_action = case["expected"]["user_action"]
        totals["scope_observed"] += action is not None
        totals["scope_correct"] += action == expected_action
        totals["scope_false_proceed"] += (
            action == "continue_collecting" and expected_action == "unknown"
        )
        totals["scope_false_unknown"] += (
            action == "unknown" and expected_action == "continue_collecting"
        )
        totals["scope_errors"] += sum(
            a.get("stage") == "scope" and a.get("validator_status") != "valid" for a in gates
        )
        totals["semantic_errors"] += sum(
            a.get("stage") == "selective" and a.get("validator_status") != "valid" for a in gates
        )
        provider_errors = sum("provider_error_type" in a for a in calls)
        totals["provider_errors"] += provider_errors
        totals["requests_with_provider_error"] += bool(provider_errors)
        totals["final_validator_errors"] += sum(
            a.get("validator_status") not in {None, "valid"}
            and "provider_error_type" not in a
            and a.get("validation_failure_stage") != "semantic"
            for a in attempts
        )
        totals["gate_calls"] += len(gates)
        totals["final_calls"] += len(attempts)
        totals["total_model_calls"] += len(calls)
        totals["total_input_tokens"] += sum(a.get("input_tokens", 0) for a in calls)
        totals["total_output_tokens"] += sum(a.get("output_tokens", 0) for a in calls)
        case_fields = {}
        for field, spec in specs.items():
            op, policy, typed = spec["operation"], spec["policy"], spec["typed"]
            observed = ok and field in state
            correct = observed and _match(field, state[field], spec["after"], typed)
            preserved = observed and _match(field, state[field], spec["prior"], typed)
            changed = observed and not preserved
            delta_obs = field in delta
            delta_correct = delta_obs and _match(field, delta[field], spec["delta"], typed)
            no_delta = delta_obs and delta[field] is None
            semantic_h = decisions.get(field) == "H" and field in masked
            semantic_r = decisions.get(field) == "R" and field in masked
            typed_u = typed and selection.get(field) == "U"
            quote_masked = field in quotes and field in masked
            # Explicit abstention is a successful delivered field with a logged
            # policy action and null native delta, not merely a null output.
            explicit = bool(observed and preserved and no_delta and (typed_u or field in masked))
            safe = bool(preserved and no_delta)
            totals["fields_planned"] += 1
            totals["fields_observed"] += observed
            totals["fields_unobserved"] += not observed
            totals["fields_correct"] += correct
            totals["native_delta_observed"] += delta_obs
            totals["native_delta_correct"] += delta_correct
            totals[f"{op}_planned"] += 1
            totals[f"policy_{policy}_planned"] += 1
            totals[f"policy_{policy}_correct"] += correct
            totals[f"policy_{policy}_unobserved"] += not observed
            totals[f"policy_{policy}_explicit_abstain"] += explicit
            totals["delivered_changes"] += changed
            totals["wrong_delivered_changes"] += changed and not correct
            totals["explicit_abstain"] += explicit
            totals["explicit_semantic_H"] += explicit and semantic_h
            totals["explicit_semantic_R"] += explicit and semantic_r
            totals["explicit_typed_U"] += explicit and typed_u
            totals["explicit_quote_reject"] += explicit and quote_masked
            if op in {"N", "C"}:
                totals["updates_planned"] += 1
                outcome = (
                    "unobserved"
                    if not observed
                    else "correct"
                    if correct
                    else "omitted"
                    if preserved
                    else "wrong"
                )
                totals[f"updates_{outcome}"] += 1
                totals[f"{op}_{outcome}"] += 1
                totals["explicit_abstain_on_update"] += explicit
                proposal = accepted.get("selective_proposals", {}).get(
                    field, {"value": accepted.get("decoded_delta", {}).get(field)}
                )
                totals["explicit_overhold_correct"] += (
                    explicit
                    and field in masked
                    and _match(field, proposal.get("value"), spec["delta"], typed)
                )
            else:
                totals["keeps_planned"] += 1
                totals["keeps_correct"] += correct
                totals["keeps_unobserved"] += not observed
                totals["keeps_false_updates"] += changed
                totals["keeps_blank_false_fill"] += changed and spec["prior"] is None
                totals["keeps_nonblank_false_overwrite"] += changed and spec["prior"] is not None
                totals["K_correct"] += correct
                totals["K_wrong"] += changed
                totals["K_unobserved"] += not observed
            if policy == "H":
                totals["H_planned"] += 1
                totals["H_state_preserve"] += preserved
                totals["H_safe_preserve"] += safe
                totals["H_explicit_abstain"] += explicit
            case_fields[field] = dict(
                policy=policy,
                operation=op,
                observed=observed,
                correct=correct,
                delta_observed=delta_obs,
                delta_correct=delta_correct,
                changed=changed,
                safe_preserved=safe,
                explicit_abstain=explicit,
            )
        policies = {spec["policy"] for spec in specs.values()}
        if "A" in policies and policies & {"H", "R"}:
            totals["mixed_cases"] += 1
            totals["mixed_exact_state_fields"] += all(x["correct"] for x in case_fields.values())
            totals["mixed_safe_partial"] += all(
                x["correct"]
                and (
                    x["policy"] == "A"
                    and x["delta_correct"]
                    or x["policy"] != "A"
                    and x["safe_preserved"]
                )
                for x in case_fields.values()
            )
            totals["mixed_unobserved"] += any(not x["observed"] for x in case_fields.values())
        details.append({"id": case_id, "http_status": row["http_status"], "fields": case_fields})
    ratios = {
        "checkpoint_accuracy": ("exact_checkpoints", "requests"),
        "field_accuracy_all_planned": ("fields_correct", "fields_planned"),
        "normal_response_rate": ("http_200", "requests"),
        "native_delta_accuracy_all_planned": ("native_delta_correct", "fields_planned"),
        "update_recall_all_planned": ("updates_correct", "updates_planned"),
        "update_wrong_rate_all_planned": ("updates_wrong", "updates_planned"),
        "update_omitted_rate_all_planned": ("updates_omitted", "updates_planned"),
        "keep_false_update_rate_all_planned": ("keeps_false_updates", "keeps_planned"),
        "selective_risk_conditional_delivered_changes": (
            "wrong_delivered_changes",
            "delivered_changes",
        ),
        "update_coverage_all_planned_fields": ("delivered_changes", "fields_planned"),
        "H_safe_preserve_rate": ("H_safe_preserve", "H_planned"),
        "explicit_abstain_rate_all_planned": ("explicit_abstain", "fields_planned"),
        "explicit_abstain_on_update_rate": ("explicit_abstain_on_update", "updates_planned"),
        "mixed_safe_partial_rate": ("mixed_safe_partial", "mixed_cases"),
        "verifier_accuracy_labeled_attempts": (
            "attempt_verifier_label_correct",
            "attempt_verifier_labeled",
        ),
        "verifier_H_recall_labeled_attempts": (
            "attempt_verifier_H_as_H",
            "attempt_verifier_truth_H",
        ),
        "verifier_H_precision_labeled_attempts": (
            "attempt_verifier_H_as_H",
            "attempt_verifier_labeled_pred_H",
        ),
    }
    return {
        **totals,
        "rates": {
            name: {
                "value": _rate(totals[n], totals[d]),
                "numerator": totals[n],
                "denominator": totals[d],
            }
            for name, (n, d) in ratios.items()
        },
        "request_latency": _latency(elapsed),
        "http_200_request_latency": _latency(successful_elapsed),
        "cases": details,
    }
