"""Score the frozen sparse-selection 2x2 development experiment.

The two factors are the global selection cap (3) and group-level negative
filtering. An arm's selection contract and the common final approval contract
are measured separately. Raw outputs, including rejected outputs, never earn
approved accuracy credit. Reference labels are consumed only by this scorer.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping

from experiments.as_safety_v2.semantic_span_scoring import STATES, score_case
from experiments.as_safety_v2.staged_scoring import (
    _bounded,
    _geometry,
    _geometry_aggregate,
    _latencies,
    _prepare,
    _ratio,
)

ARMS = ("flat_uncapped", "flat_capped", "filtered_uncapped", "filtered_capped")
DECISIONS = frozenset({"select", "no_event", "abstain"})
GATE_DECISIONS = frozenset({"event", "ordinary", "abstain"})
MAX_EVENTS = 3
MAX_SECONDS = 86_400
REQUIRED = frozenset(
    {
        "case_id",
        "arm",
        "status",
        "predictions",
        "raw_coordinates",
        "decision",
        "abstained",
        "selection_valid",
        "elapsed_seconds",
        "calls",
        "retained_coordinates",
        "gate_decisions",
    }
)
STRICT_COUNTS = (
    "prediction_count",
    "reference_count",
    "matched_reference_count",
    "nonexact_or_duplicate_prediction_count",
    "missing_adopted_reference_count",
)
SEMANTIC_COUNTS = (
    "prediction_count",
    "reference_count",
    "matched_reference_count",
    "known_prediction_precision_denominator",
    "unresolved_prediction_count",
    "exact_match_count",
    "approved_alternative_match_count",
    "unreviewed_count",
    "remain_uncertain_count",
    "insufficient_for_full_anchor_count",
    "duplicate_coordinate_count",
    "duplicate_unresolved_coordinate_count",
    "surplus_approved_coordinate_count",
    "uncredited_adopted_reference_count",
)


def _is_filtered(arm):
    return arm.startswith("filtered_")


def _is_capped(arm):
    return arm.endswith("_capped")


def _elapsed(value):
    if type(value) not in (float, int) or not 0 <= value <= MAX_SECONDS or not math.isfinite(value):
        raise ValueError("invalid bounded elapsed time")
    return float(value)


def _coordinates(sequence, clauses):
    if type(sequence) not in (list, tuple):
        raise ValueError("invalid coordinate sequence")
    return [_bounded(item, clauses) for item in sequence]


def _group_contexts(group_coordinates, contexts, allowed):
    if group_coordinates is None:
        return {}
    if not isinstance(group_coordinates, Mapping) or set(group_coordinates) != set(contexts):
        raise ValueError("group cohort differs")
    result = {}
    for cid, mapping in group_coordinates.items():
        if not isinstance(mapping, Mapping):
            raise ValueError("invalid groups")
        groups = {}
        all_coords = []
        for gid, member_coords in mapping.items():
            if type(gid) is not str or not gid.strip():
                raise ValueError("invalid group identity")
            members = _coordinates(member_coords, contexts[cid][1])
            if not members:
                raise ValueError("empty candidate group")
            groups[gid] = set(members)
            all_coords.extend(members)
        if len(all_coords) != len(set(all_coords)) or set(all_coords) != allowed[cid]:
            raise ValueError("groups must partition visible candidates exactly once")
        result[cid] = groups
    return result


def _validate_gate(row, retained, allowed, groups):
    arm, calls, gate = row["arm"], row["calls"], row["gate_decisions"]
    filtered = _is_filtered(arm)
    if not filtered:
        if gate is not None or calls != 1 or retained != allowed:
            raise ValueError("flat arm must retain full candidate set and use one call")
        return False
    if gate is None:
        if (
            not row["status"].startswith("gate:")
            or calls != 1
            or retained
            or row["selection_valid"]
            or row["decision"] is not None
            or row["raw_coordinates"]
            or row["predictions"]
            or row["abstained"] is not None
        ):
            raise ValueError("invalid failed gate metadata")
        return True
    if (
        not isinstance(gate, Mapping)
        or any(
            type(k) is not str or not k.strip() or type(v) is not str or v not in GATE_DECISIONS
            for k, v in gate.items()
        )
        or row["status"].startswith("gate:")
    ):
        raise ValueError("invalid gate decisions")
    if groups is not None:
        if set(gate) != set(groups):
            raise ValueError("gate keys differ from frozen groups")
        expected = set().union(
            *(coords for gid, coords in groups.items() if gate[gid] != "ordinary")
        )
        if retained != expected:
            raise ValueError("gate retained coordinates differ from nonordinary groups")
    if not any(value != "ordinary" for value in gate.values()):
        if (
            retained
            or calls != 1
            or row["status"] != "ok"
            or row["decision"] != "no_event"
            or not row["selection_valid"]
            or row["abstained"] is not False
            or row["raw_coordinates"]
            or row["predictions"]
        ):
            raise ValueError("invalid all-ordinary terminal gate")
        return True
    if not retained or calls != 2:
        raise ValueError("filtered selection must retain candidates and use two calls")
    return False


def _score(row, case, clauses, overlays, allowed, groups):
    status, arm = row["status"], row["arm"]
    if type(status) is not str or not status or status != status.strip():
        raise ValueError("invalid status")
    valid = status == "ok"
    selection_valid = row["selection_valid"]
    decision, abstained = row["decision"], row["abstained"]
    calls = row["calls"]
    if (
        type(selection_valid) is not bool
        or (decision is not None and (type(decision) is not str or decision not in DECISIONS))
        or (abstained is not None and type(abstained) is not bool)
        or type(calls) is not int
        or calls not in (1, 2)
    ):
        raise ValueError("invalid selection metadata")
    elapsed = _elapsed(row["elapsed_seconds"])
    retained_coords = _coordinates(row["retained_coordinates"], clauses)
    retained = set(retained_coords)
    if len(retained) != len(retained_coords) or not retained <= allowed:
        raise ValueError("invalid retained coordinates")
    skipped = _validate_gate(row, retained, allowed, groups)
    raw = _coordinates(row["raw_coordinates"], clauses)
    predictions = row["predictions"]
    if type(predictions) not in (tuple, list) or any(
        not isinstance(p, Mapping)
        or set(p) != {"clause_index", "start", "end", "occurrence"}
        or type(p["occurrence"]) is not str
        or p["occurrence"] not in STATES
        for p in predictions
    ):
        raise ValueError("invalid approved prediction fields")
    coords = _coordinates(predictions, clauses)
    if not set(raw) <= allowed or not set(coords) <= retained:
        raise ValueError("coordinate outside frozen visible/retained candidate allowlist")
    if valid:
        if (
            not selection_valid
            or decision is None
            or coords != raw
            or abstained is not (decision == "abstain")
            or len(coords) > MAX_EVENTS
            or _geometry(coords)["distinct_overlap_pairs"]
        ):
            raise ValueError("approved prediction violates common approval contract")
    elif coords or abstained is not None:
        raise ValueError("failed row contains approved prediction or abstention")
    if selection_valid:
        if (
            decision is None
            or bool(raw) != (decision == "select")
            or not set(raw) <= retained
            or len(raw) != len(set(raw))
            or raw != sorted(raw)
            or (_is_capped(arm) and len(raw) > MAX_EVENTS)
        ):
            raise ValueError("selection-valid metadata violates sparse contract")
        if groups is not None:
            raw_groups = [gid for gid, members in groups.items() if set(raw) & members]
            if len(raw_groups) != len(raw):
                raise ValueError("multiple selected candidates belong to the same group")
        if not valid and (
            decision != "select"
            or not (
                (len(raw) > MAX_EVENTS and status == "events_invalid")
                or (
                    len(raw) <= MAX_EVENTS
                    and _geometry(raw)["distinct_overlap_pairs"]
                    and status == "event_order_invalid"
                )
            )
        ):
            raise ValueError("invalid common rejection of structurally valid selection")
    elif decision is not None:
        raise ValueError("failed selection cannot claim a decision")

    stage_times = None
    if "gate_elapsed_seconds" in row or "selection_elapsed_seconds" in row:
        if not {"gate_elapsed_seconds", "selection_elapsed_seconds"} <= set(row):
            raise ValueError("partial stage timing metadata")
        gate_time = row["gate_elapsed_seconds"]
        selection_time = row["selection_elapsed_seconds"]
        if (gate_time is None) != (not _is_filtered(arm)) or (selection_time is None) != skipped:
            raise ValueError("stage timing availability differs from executed stages")
        stage_times = {
            "gate": None if gate_time is None else _elapsed(gate_time),
            "selection": None if selection_time is None else _elapsed(selection_time),
        }
        if not math.isclose(
            elapsed,
            sum(v for v in stage_times.values() if v is not None),
            rel_tol=1e-9,
            abs_tol=1e-6,
        ):
            raise ValueError("logical elapsed time differs from stage sum")

    def score(selection):
        return score_case(
            case_id=case["id"],
            references=case["references"],
            predictions=selection,
            semantic_rows=overlays,
        )

    scores = score(coords)
    raw_scores = score(raw)
    visible_scores = score(sorted(allowed))
    retained_scores = score(sorted(retained))
    refs = {r["id"]: r["occurrence_status"] for r in case["references"]}
    counts_by_occurrence = {}
    for occurrence in sorted(STATES):
        ref_ids = {rid for rid, state in refs.items() if state == occurrence}
        metrics = {"reference_count": len(ref_ids)}
        for metric in ("strict", "semantic"):
            approved_matches = scores[metric]["matches"]
            metrics[f"{metric}_matched"] = sum(
                m["reference_id"] in ref_ids for m in approved_matches
            )
            metrics[f"{metric}_occurrence_correct"] = sum(
                m["reference_id"] in ref_ids
                and predictions[m["prediction_index"]]["occurrence"] == occurrence
                for m in approved_matches
            )
            for source, score_record in (
                ("raw", raw_scores),
                ("visible", visible_scores),
                ("retained", retained_scores),
            ):
                metrics[f"{source}_{metric}_matched"] = sum(
                    m["reference_id"] in ref_ids for m in score_record[metric]["matches"]
                )
            # A failed gate exposes no retained candidates but is not a
            # negative classification. Isolate that unavailable coverage
            # from losses due to successful ordinary-group classification.
            visible = metrics[f"visible_{metric}_matched"]
            retained_hits = metrics[f"retained_{metric}_matched"]
            gate_unavailable = _is_filtered(arm) and row["gate_decisions"] is None
            metrics[f"{metric}_visible_unavailable_gate"] = visible if gate_unavailable else 0
            metrics[f"{metric}_visible_excluded_by_valid_gate"] = (
                0 if gate_unavailable else visible - retained_hits
            )
        counts_by_occurrence[occurrence] = metrics
    return {
        "case_id": case["id"],
        "arm": arm,
        "status": status,
        "selection_valid": selection_valid,
        "selection_executed": not skipped,
        "gate_decisions": row["gate_decisions"],
        "decision": decision,
        "abstained": abstained,
        "elapsed_seconds": elapsed,
        "stage_times": stage_times,
        "calls": calls,
        "visible_count": len(allowed),
        "retained_count": len(retained),
        "raw": _geometry(raw),
        "approved": _geometry(coords),
        "scores": scores,
        "raw_scores": raw_scores,
        "occurrences": counts_by_occurrence,
        "raw_outside_retained_count": sum(c not in retained for c in raw),
    }


def _aggregate(rows, arm):
    valid = [r for r in rows if r["status"] == "ok"]
    executed = [r for r in rows if r["selection_executed"]]
    executed_valid = [r for r in executed if r["status"] == "ok"]
    negatives = [r for r in rows if not r["scores"]["strict"]["reference_count"]]
    statuses = Counter(r["status"] for r in rows)
    exact, semantic = (
        Counter(dict.fromkeys(STRICT_COUNTS, 0)),
        Counter(dict.fromkeys(SEMANTIC_COUNTS, 0)),
    )
    strata = {state: Counter() for state in sorted(STATES)}
    gate_decisions = Counter(dict.fromkeys(sorted(GATE_DECISIONS), 0))
    for row in rows:
        exact.update({k: row["scores"]["strict"][k] for k in STRICT_COUNTS})
        semantic.update({k: row["scores"]["semantic"][k] for k in SEMANTIC_COUNTS})
        for occurrence, occurrence_counts in row["occurrences"].items():
            strata[occurrence].update(occurrence_counts)
        if row["gate_decisions"] is not None:
            gate_decisions.update(row["gate_decisions"].values())
    for state, counts in strata.items():
        # Explicit zero-valued keys are preserved for empty strata/subsets.
        counts.setdefault("reference_count", 0)
        r = counts["reference_count"]
        for metric in ("strict", "semantic"):
            for prefix in ("raw_", "visible_", "retained_", ""):
                counts.setdefault(f"{prefix}{metric}_matched", 0)
            counts.setdefault(f"{metric}_occurrence_correct", 0)
            counts.setdefault(f"{metric}_visible_unavailable_gate", 0)
            counts.setdefault(f"{metric}_visible_excluded_by_valid_gate", 0)
        strata[state] = {
            **counts,
            "strict_omission_rate": _ratio(r - counts["strict_matched"], r),
            "semantic_uncredited_rate": _ratio(r - counts["semantic_matched"], r),
            "strict_boundary_and_occurrence_omission_rate": _ratio(
                r - counts["strict_occurrence_correct"], r
            ),
            "strict_visible_reference_survival": _ratio(
                counts["retained_strict_matched"], counts["visible_strict_matched"]
            ),
            "semantic_visible_reference_survival": _ratio(
                counts["retained_semantic_matched"], counts["visible_semantic_matched"]
            ),
            "strict_visible_references_not_retained": counts["visible_strict_matched"]
            - counts["retained_strict_matched"],
        }
    p, r, t = (exact[k] for k in ("prediction_count", "reference_count", "matched_reference_count"))
    s = semantic["matched_reference_count"]
    raw_over = sum(row["raw"]["count"] > MAX_EVENTS for row in rows)
    raw_over_total = sum(max(0, row["raw"]["count"] - MAX_EVENTS) for row in rows)
    gate_available = [row for row in rows if row["gate_decisions"] is not None]
    visible = sum(row["visible_count"] for row in rows)
    retained = sum(row["retained_count"] for row in rows)
    valid_times = [row for row in rows if row["stage_times"] is not None]
    stage_times = {
        name: _latencies(
            [
                row["stage_times"][name]
                for row in valid_times
                if row["stage_times"][name] is not None
            ]
        )
        for name in ("gate", "selection")
    }
    return {
        "case_count": len(rows),
        "status_counts": dict(sorted(statuses.items())),
        "valid_contract_rate": _ratio(len(valid), len(rows)),
        "selection_contract_valid_rate": _ratio(
            sum(r["selection_valid"] for r in executed), len(executed)
        ),
        "selection_stage_called_cases": len(executed),
        "selection_stage_skipped_cases": len(rows) - len(executed),
        "strict": {
            **exact,
            "precision": _ratio(t, p),
            "recall": _ratio(t, r),
            "f1": _ratio(2 * t, p + r),
            "omission_rate": _ratio(r - t, r),
            "matched_span_occurrence_rate": _ratio(
                sum(st["strict_occurrence_correct"] for st in strata.values()), t
            ),
        },
        "semantic": {
            **semantic,
            "known_prediction_precision": _ratio(
                s, semantic["known_prediction_precision_denominator"]
            ),
            "all_prediction_credited_precision_lower_bound": _ratio(s, p),
            "adopted_reference_credited_recall_lower_bound": _ratio(s, r),
            "all_prediction_credited_f1_lower_bound": _ratio(2 * s, p + r),
            "uncredited_reference_rate": _ratio(r - s, r),
            "matched_span_occurrence_rate": _ratio(
                sum(st["semantic_occurrence_correct"] for st in strata.values()), s
            ),
        },
        "occurrence_strata": strata,
        "raw": {
            **_geometry_aggregate(rows, "raw"),
            "over_cap_cases": raw_over,
            "over_cap_case_rate": _ratio(raw_over, len(rows)),
            "over_cap_selection_called_case_rate": _ratio(raw_over, len(executed)),
            "excess_selections_above_cap": raw_over_total,
            "outside_retained_coordinates": sum(row["raw_outside_retained_count"] for row in rows),
            "strict_reference_hits": sum(
                row["raw_scores"]["strict"]["matched_reference_count"] for row in rows
            ),
            "semantic_reference_hits": sum(
                row["raw_scores"]["semantic"]["matched_reference_count"] for row in rows
            ),
        },
        "approved": _geometry_aggregate(valid, "approved"),
        "no_reference": {
            "case_count": len(negatives),
            "raw_nonempty_rate": _ratio(
                sum(bool(row["raw"]["count"]) for row in negatives), len(negatives)
            ),
            "approved_nonempty_rate": _ratio(
                sum(bool(row["approved"]["count"]) for row in negatives), len(negatives)
            ),
        },
        "abstention": {
            "valid_deliberate_abstention_rate_all_inputs": _ratio(
                sum(row["abstained"] is True for row in rows), len(rows)
            ),
            "valid_deliberate_abstention_rate_valid_only": _ratio(
                sum(row["abstained"] is True for row in valid), len(valid)
            ),
            "valid_selection_response_abstention_rate": _ratio(
                sum(row["abstained"] is True for row in executed_valid), len(executed_valid)
            ),
            "valid_no_event_rate_all_inputs": _ratio(
                sum(row["decision"] == "no_event" for row in valid), len(rows)
            ),
            "valid_all_ordinary_gate_no_event_count": sum(
                not row["selection_executed"] and row["status"] == "ok" for row in rows
            ),
        },
        "gate": {
            "used": _is_filtered(arm),
            "available_cases": len(gate_available),
            "unavailable_cases": len(rows) - len(gate_available) if _is_filtered(arm) else 0,
            "decoded_group_decision_counts": dict(gate_decisions),
            "visible_candidate_count": visible,
            "retained_candidate_count": retained,
            "candidate_retention_rate": _ratio(retained, visible),
            "reference_retention_includes_unavailable_gate_as_not_retained": True,
        },
        "logical_call_count": sum(row["calls"] for row in rows),
        "latency": {
            "logical_sum_all_inputs": _latencies([row["elapsed_seconds"] for row in rows]),
            "logical_sum_common_approval_valid_only": _latencies(
                [row["elapsed_seconds"] for row in valid]
            ),
            "stage_timing_metadata_case_count": len(valid_times),
            "stages": stage_times,
        },
    }


def _transitions(left, right, getter):
    values = [getter(b) - getter(a) for a, b in zip(left, right, strict=True)]
    return {
        "increased": sum(v > 0 for v in values),
        "decreased": sum(v < 0 for v in values),
        "unchanged": sum(v == 0 for v in values),
        "sum_delta": sum(values),
    }


def _pair(left, right):
    pairs = list(zip(left, right, strict=True))
    if any(a["case_id"] != b["case_id"] for a, b in pairs):
        raise ValueError("paired case identity differs")
    common = [(a, b) for a, b in pairs if a["status"] == b["status"] == "ok"]
    return {
        "case_count": len(pairs),
        "common_valid_case_count": len(common),
        "strict_reference_hits": _transitions(
            left, right, lambda r: r["scores"]["strict"]["matched_reference_count"]
        ),
        "semantic_reference_hits": _transitions(
            left, right, lambda r: r["scores"]["semantic"]["matched_reference_count"]
        ),
        "nonoccurring_strict_omissions": _transitions(
            left,
            right,
            lambda r: (
                r["occurrences"]["nonoccurring"]["reference_count"]
                - r["occurrences"]["nonoccurring"]["strict_matched"]
            ),
        ),
        "raw_selection_count": _transitions(left, right, lambda r: r["raw"]["count"]),
        "raw_over_cap_case": _transitions(
            left, right, lambda r: int(r["raw"]["count"] > MAX_EVENTS)
        ),
        "raw_overlap_pairs": _transitions(
            left, right, lambda r: r["raw"]["distinct_overlap_pairs"]
        ),
        "logical_latency_delta_all_inputs": _latencies(
            [b["elapsed_seconds"] - a["elapsed_seconds"] for a, b in pairs]
        ),
        "logical_latency_delta_common_valid": _latencies(
            [b["elapsed_seconds"] - a["elapsed_seconds"] for a, b in common]
        ),
        "selection_latency_delta_both_executed": _latencies(
            [
                b["stage_times"]["selection"] - a["stage_times"]["selection"]
                for a, b in pairs
                if a["stage_times"] is not None
                and b["stage_times"] is not None
                and a["stage_times"]["selection"] is not None
                and b["stage_times"]["selection"] is not None
            ]
        ),
    }


def _factorial(arms):
    getters = {
        "strict_f1": lambda x: x["strict"]["f1"]["ratio"],
        "nonoccurring_strict_omission_rate": lambda x: x["occurrence_strata"]["nonoccurring"][
            "strict_omission_rate"
        ]["ratio"],
        "raw_over_cap_case_rate": lambda x: x["raw"]["over_cap_case_rate"]["ratio"],
        "raw_overlap_pairs_per_case": lambda x: (
            x["raw"]["distinct_overlap_pairs"] / x["case_count"]
        ),
        "raw_no_reference_nonempty_rate": lambda x: x["no_reference"]["raw_nonempty_rate"]["ratio"],
        "valid_contract_rate": lambda x: x["valid_contract_rate"]["ratio"],
        "valid_abstention_rate_all_inputs": lambda x: x["abstention"][
            "valid_deliberate_abstention_rate_all_inputs"
        ]["ratio"],
        "logical_latency_p50_seconds": lambda x: x["latency"]["logical_sum_all_inputs"][
            "p50_seconds"
        ],
        "logical_latency_p95_seconds": lambda x: x["latency"]["logical_sum_all_inputs"][
            "p95_seconds"
        ],
    }
    result = {}
    for name, get in getters.items():
        a, b, c, d = [get(arms[arm]) for arm in ARMS]
        cap_flat = None if a is None or b is None else b - a
        cap_filtered = None if c is None or d is None else d - c
        filter_uncapped = None if a is None or c is None else c - a
        filter_capped = None if b is None or d is None else d - b
        result[name] = {
            "cap_effect_without_filter": cap_flat,
            "cap_effect_with_filter": cap_filtered,
            "filter_effect_without_cap": filter_uncapped,
            "filter_effect_with_cap": filter_capped,
            "cap_marginal_difference": None
            if cap_flat is None or cap_filtered is None
            else (cap_flat + cap_filtered) / 2,
            "filter_marginal_difference": None
            if filter_uncapped is None or filter_capped is None
            else (filter_uncapped + filter_capped) / 2,
            "interaction_difference_of_differences": None
            if cap_flat is None or cap_filtered is None
            else cap_filtered - cap_flat,
        }
    return result


def summarize(cases, semantic_rows, rows, *, allowed_coordinates, group_coordinates=None):
    """Validate the complete fixed-cohort 2x2 comparison and score all inputs.

    ``allowed_coordinates`` is the original visible frozen lattice per case;
    optional ``group_coordinates`` maps each group's opaque ID to its members.
    Filtered gate responses must be shared across the two filtered arms. Raw
    selections may cite a filtered-out but originally visible coordinate; only
    approved coordinates must be retained. All failures remain in accuracy
    denominators, and only valid explicit abstentions count as abstention.
    """
    if allowed_coordinates is None:
        raise ValueError("frozen visible coordinates required")
    contexts, overlays, allowed = _prepare(cases, semantic_rows, allowed_coordinates)
    groups = _group_contexts(group_coordinates, contexts, allowed)
    expected = {(arm, cid) for arm in ARMS for cid in contexts}
    actual = {}
    filtered_gate = {}
    for row in rows:
        if not isinstance(row, Mapping) or not REQUIRED <= set(row):
            raise ValueError("missing result row fields")
        arm, cid = row["arm"], row["case_id"]
        if (
            type(arm) is not str
            or type(cid) is not str
            or (arm, cid) not in expected
            or (arm, cid) in actual
        ):
            raise ValueError("out-of-scope or duplicate result row")
        case, clauses = contexts[cid]
        actual[arm, cid] = _score(row, case, clauses, overlays[cid], allowed[cid], groups.get(cid))
        if _is_filtered(arm):
            signature = (
                row["gate_decisions"],
                frozenset(_coordinates(row["retained_coordinates"], clauses)),
                row["gate_elapsed_seconds"] if "gate_elapsed_seconds" in row else None,
            )
            if cid in filtered_gate and signature != filtered_gate[cid]:
                raise ValueError("filtered arms do not share the same gate and retention")
            filtered_gate[cid] = signature
    if set(actual) != expected:
        raise ValueError("incomplete result cohort")
    by_arm = {arm: [actual[arm, cid] for cid in contexts] for arm in ARMS}
    aggregates = {arm: _aggregate(by_arm[arm], arm) for arm in ARMS}
    comparisons = [(ARMS[0], ARMS[1]), (ARMS[2], ARMS[3]), (ARMS[0], ARMS[2]), (ARMS[1], ARMS[3])]
    return {
        "case_count": len(contexts),
        "reference_count": sum(len(case["references"]) for case, _ in contexts.values()),
        "arms": aggregates,
        "paired": {f"{a}->{b}": _pair(by_arm[a], by_arm[b]) for a, b in comparisons},
        "factorial_descriptive": _factorial(aggregates),
        "scope": "fixed_development_cohort; not_service_accuracy_or_independent_test",
        "factorial_scope": "descriptive_equal_weight_arm_differences; no_significance_or_causal_generalization; ratios_in_0_to_1_units",
        "latency_scope": "logical_arm_sum; shared_gate_calls_not_independent_wall_time",
        "raw_geometry_scope": "all-ID-resolvable raw selection; rejected outputs never approved; geometric overlap is not semantic duplication",
        "failed_rows_count_as_reference_omissions_not_abstentions": True,
    }
