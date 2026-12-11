"""Pure development-ablation scoring for gated and grouped span selection.

No model, service route or request builder is imported here. A structurally
valid selection is not verified hazard detection. All prescribed cases stay
in the denominator, including contract failures. Raw coordinates are scored
only for geometric diagnostics; they never earn approved reference credit.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from itertools import combinations
from statistics import median

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_span_scoring import STATES, _coordinate, score_case

ARMS = (
    "flat",
    "gated_flat",
    "gated_grouped_multi",
    "gated_grouped_single",
    "gated_explicit",
)
DECISIONS = frozenset({"event", "no_event", "abstain"})
GROUP_CHOICES = frozenset({"selected", "no_event", "abstain", "implicit_none"})
REQUIRED = frozenset(
    {
        "case_id",
        "arm",
        "status",
        "predictions",
        "raw_coordinates",
        "elapsed_seconds",
        "gate_decision",
        "abstained",
        "calls",
        "group_choices",
    }
)


def _ratio(n, d):
    return {"numerator": n, "denominator": d, "ratio": n / d if d else None}


def _latencies(values):
    values = sorted(values)
    if not values:
        return {"count": 0, "p50_seconds": None, "p95_seconds": None}
    where = (len(values) - 1) * 0.95
    lo, hi = math.floor(where), math.ceil(where)
    return {
        "count": len(values),
        "p50_seconds": median(values),
        "p95_seconds": values[lo] + (where - lo) * (values[hi] - values[lo]),
    }


def _bounded(raw, clauses):
    ci, start, end = _coordinate(raw)
    if ci > len(clauses) or end > len(clauses[ci - 1]):
        raise ValueError("coordinate outside source")
    if not clauses[ci - 1][start:end].strip():
        raise ValueError("coordinate covers only whitespace")
    return ci, start, end


def _geometry(coords):
    unique = set(coords)
    # Repeating an ID/coordinate differs from choosing two separately
    # identified spans which geometrically overlap. Neither is adjudicated
    # semantic identity of an event.
    overlaps = sum(
        ca == cb and max(sa, sb) < min(ea, eb)
        for (ca, sa, ea), (cb, sb, eb) in combinations(unique, 2)
    )
    return {
        "count": len(coords),
        "repeated_coordinates": len(coords) - len(unique),
        "distinct_overlap_pairs": overlaps,
    }


def _prepare(cases, semantic_rows, allowed_coordinates):
    contexts = {}
    for case in cases:
        cid = case["id"]
        if not isinstance(cid, str) or not cid.strip() or cid in contexts:
            raise ValueError("invalid or duplicate case identity")
        clauses = split_clauses(case["user_message"])
        for ref in case["references"]:
            _bounded(ref, clauses)
        contexts[cid] = (case, clauses)
    if not contexts:
        raise ValueError("empty case cohort")
    if allowed_coordinates is not None and (
        not isinstance(allowed_coordinates, Mapping) or set(allowed_coordinates) != set(contexts)
    ):
        raise ValueError("candidate cohort differs")
    allowed = {}
    if allowed_coordinates is not None:
        for cid, (_, clauses) in contexts.items():
            coords = [_bounded(c, clauses) for c in allowed_coordinates[cid]]
            if len(coords) != len(set(coords)):
                raise ValueError("duplicate allowed coordinate")
            allowed[cid] = set(coords)
    overlays = defaultdict(list)
    seen = set()
    for row in semantic_rows:
        cid = row["case_id"]
        if cid not in contexts or row["candidate_id"] in seen:
            raise ValueError("semantic row outside cohort or repeated identity")
        seen.add(row["candidate_id"])
        _bounded(row["coordinate"], contexts[cid][1])
        overlays[cid].append(row)
    return contexts, overlays, allowed


def _score(row, case, clauses, overlays, allowed):
    valid = row["status"] == "ok"
    status = row["status"]
    if type(status) is not str or not status.strip():
        raise ValueError("invalid status")
    arm = row["arm"]
    elapsed = row["elapsed_seconds"]
    calls = row["calls"]
    if (
        type(elapsed) not in (int, float)
        or not math.isfinite(elapsed)
        or elapsed < 0
        or type(calls) is not int
        or calls < 1
    ):
        raise ValueError("invalid elapsed time or call count")
    gate = row["gate_decision"]
    abstained = row["abstained"]
    if (
        (gate is not None and (type(gate) is not str or gate not in DECISIONS))
        or (abstained is not None and type(abstained) is not bool)
        or (arm == "flat" and gate is not None)
        or (arm != "flat" and valid and gate is None)
    ):
        raise ValueError("invalid gate/abstention decision")
    groups = row["group_choices"]
    if type(groups) not in (tuple, list) or any(
        type(v) is not str or v not in GROUP_CHOICES for v in groups
    ):
        raise ValueError("invalid group choices")
    predictions = row["predictions"]
    raw = row["raw_coordinates"]
    if type(predictions) not in (list, tuple) or type(raw) not in (list, tuple):
        raise ValueError("invalid coordinate sequences")
    if not valid and (predictions or abstained is not None):
        raise ValueError("failed row contains approved predictions or abstention")
    if gate in ("no_event", "abstain") and predictions:
        raise ValueError("terminal gate decision contains approved predictions")
    if any(
        not isinstance(p, Mapping)
        or not {"clause_index", "start", "end", "occurrence"} <= set(p)
        or type(p["occurrence"]) is not str
        or p["occurrence"] not in STATES
        for p in predictions
    ):
        raise ValueError("invalid approved prediction fields")
    coords = [_bounded(p, clauses) for p in predictions]
    raw_coords = [_bounded(p, clauses) for p in raw]
    if allowed is not None and not set(coords + raw_coords) <= allowed:
        raise ValueError("coordinate outside frozen candidate allowlist")
    if not Counter(coords) <= Counter(raw_coords):
        raise ValueError("approved coordinate missing from raw selection")
    scores = score_case(
        case_id=case["id"],
        references=case["references"],
        predictions=coords,
        semantic_rows=overlays,
    )
    refs = {r["id"]: r["occurrence_status"] for r in case["references"]}
    occurrence = {}
    for metric in ("strict", "semantic"):
        matches = scores[metric]["matches"]
        occurrence[metric] = sum(
            predictions[m["prediction_index"]]["occurrence"] == refs[m["reference_id"]]
            for m in matches
        )
    return {
        "case_id": case["id"],
        "arm": arm,
        "status": status,
        "gate_decision": gate,
        "abstained": abstained,
        "group_choices": Counter(groups),
        "elapsed_seconds": float(elapsed),
        "calls": calls,
        "approved": _geometry(coords),
        "raw": _geometry(raw_coords),
        "scores": scores,
        "occurrence_correct": occurrence,
    }


def _geometry_aggregate(rows, name):
    result = Counter(
        dict.fromkeys(
            (
                "count",
                "repeated_coordinates",
                "distinct_overlap_pairs",
                "repeated_coordinate_cases",
                "distinct_overlap_cases",
            ),
            0,
        )
    )
    for row in rows:
        geom = row[name]
        result.update(geom)
        result["repeated_coordinate_cases"] += bool(geom["repeated_coordinates"])
        result["distinct_overlap_cases"] += bool(geom["distinct_overlap_pairs"])
    return {
        **result,
        "repeated_coordinate_case_rate": _ratio(result["repeated_coordinate_cases"], len(rows)),
        "distinct_overlap_case_rate": _ratio(result["distinct_overlap_cases"], len(rows)),
        "repeated_coordinate_rate": _ratio(result["repeated_coordinates"], result["count"]),
    }


def _aggregate(rows, arm):
    status = Counter(row["status"] for row in rows)
    valid = [row for row in rows if row["status"] == "ok"]
    positive = [row for row in rows if row["scores"]["strict"]["reference_count"]]
    negative = [row for row in rows if not row["scores"]["strict"]["reference_count"]]
    explicit = [row for row in valid if row["abstained"] is not None]
    gate_by_reference = {
        "reference_bearing": positive,
        "no_reference": negative,
    }
    gate = {}
    for name, subset in gate_by_reference.items():
        counts = Counter(row["gate_decision"] for row in subset)
        n = len(subset) if arm != "flat" else 0
        gate[name] = {
            "gate_stage_used": arm != "flat",
            "all_cases": len(subset),
            "decisions": {decision: counts[decision] for decision in sorted(DECISIONS)},
            "not_available": counts[None],
            "event_rate_all_inputs": _ratio(counts["event"], n),
            "no_event_rate_all_inputs": _ratio(counts["no_event"], n),
            "abstain_rate_all_inputs": _ratio(counts["abstain"], n),
        }
    group_counts = Counter()
    for row in valid:
        group_counts.update(row["group_choices"])
    exact = Counter()
    sufficient = Counter()
    for row in rows:
        strict = row["scores"]["strict"]
        semantic = row["scores"]["semantic"]
        exact.update(
            {
                name: strict[name]
                for name in (
                    "prediction_count",
                    "reference_count",
                    "matched_reference_count",
                    "missing_adopted_reference_count",
                    "nonexact_or_duplicate_prediction_count",
                )
            }
        )
        sufficient.update(
            {
                name: semantic[name]
                for name in (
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
            }
        )
    p, r, t = (exact[k] for k in ("prediction_count", "reference_count", "matched_reference_count"))
    s = sufficient["matched_reference_count"]
    return {
        "case_count": len(rows),
        "status_counts": dict(sorted(status.items())),
        "valid_contract_rate": _ratio(len(valid), len(rows)),
        "strict": {
            **exact,
            "precision": _ratio(t, p),
            "recall": _ratio(t, r),
            "f1": _ratio(2 * t, p + r),
            "omission_rate": _ratio(r - t, r),
            "matched_span_occurrence_rate": _ratio(
                sum(row["occurrence_correct"]["strict"] for row in rows), t
            ),
        },
        "semantic": {
            **sufficient,
            "known_prediction_precision": _ratio(
                s, sufficient["known_prediction_precision_denominator"]
            ),
            "all_prediction_credited_precision_lower_bound": _ratio(s, p),
            "adopted_reference_credited_recall_lower_bound": _ratio(s, r),
            "all_prediction_credited_f1_lower_bound": _ratio(2 * s, p + r),
            "uncredited_reference_rate": _ratio(r - s, r),
            "matched_span_occurrence_rate": _ratio(
                sum(row["occurrence_correct"]["semantic"] for row in rows), s
            ),
        },
        "raw": _geometry_aggregate(rows, "raw"),
        "approved": _geometry_aggregate(valid, "approved"),
        # None-control selections are not a complete false-risk warning
        # measure; they only describe these matched none-control inputs.
        "no_reference": {
            "all_cases": len(negative),
            "valid_cases": sum(row["status"] == "ok" for row in negative),
            "raw_nonempty_rate": _ratio(
                sum(bool(row["raw"]["count"]) for row in negative), len(negative)
            ),
            "approved_nonempty_rate": _ratio(
                sum(bool(row["approved"]["count"]) for row in negative), len(negative)
            ),
        },
        "gate": gate,
        "abstention": {
            "explicit_valid_cases": len(explicit),
            "deliberate_abstention_rate": _ratio(
                sum(row["abstained"] is True for row in explicit), len(explicit)
            ),
            "valid_empty_selection_rate": _ratio(
                sum(not row["approved"]["count"] for row in valid), len(valid)
            ),
            "valid_group_choices": {key: group_counts[key] for key in sorted(GROUP_CHOICES)},
            "valid_group_choice_abstain_rate": _ratio(
                group_counts["abstain"],
                sum(group_counts.values()) if arm == "gated_explicit" else 0,
            ),
        },
        "logical_call_count": sum(row["calls"] for row in rows),
        "latency": {
            "logical_sum_all_inputs": _latencies([row["elapsed_seconds"] for row in rows]),
            "logical_sum_valid_only": _latencies([row["elapsed_seconds"] for row in valid]),
        },
    }


def _pair(left, right):
    pairs = tuple(zip(left, right, strict=True))
    if any(a["case_id"] != b["case_id"] for a, b in pairs):
        raise ValueError("paired case identity differs")
    valid = [(a, b) for a, b in pairs if a["status"] == b["status"] == "ok"]
    transitions = {}
    for metric in ("strict", "semantic"):
        counts = Counter()
        for a, b in pairs:
            delta = (
                b["scores"][metric]["matched_reference_count"]
                - a["scores"][metric]["matched_reference_count"]
            )
            counts["improved" if delta > 0 else "worsened" if delta < 0 else "unchanged"] += 1
        transitions[f"{metric}_reference_hits"] = {
            key: counts[key] for key in ("improved", "worsened", "unchanged")
        }
    return {
        "paired_case_count": len(pairs),
        "common_valid_case_count": len(valid),
        "transitions_all_inputs": transitions,
        "logical_latency_delta_all_inputs": _latencies(
            [b["elapsed_seconds"] - a["elapsed_seconds"] for a, b in pairs]
        ),
        "logical_latency_delta_common_valid": _latencies(
            [b["elapsed_seconds"] - a["elapsed_seconds"] for a, b in valid]
        ),
        "common_valid_metrics": {
            "left": _aggregate([a for a, _ in valid], left[0]["arm"]),
            "right": _aggregate([b for _, b in valid], right[0]["arm"]),
        },
    }


def summarize(cases, semantic_rows, rows, *, allowed_coordinates=None):
    """Report prespecified fixed-cohort arms, comparisons, and logical latency.

    Supply the optional case->coordinates mapping to reject any coordinates
    outside the frozen model-visible candidate list. Known semantic precision
    excludes unresolved predictions; lower-bound F1 retains every accepted
    output in the denominator. Latency for shared upstream requests is a
    logical per-arm sum, not independently measured end-to-end latency.
    """
    contexts, overlays, allowed = _prepare(cases, semantic_rows, allowed_coordinates)
    expected = {(arm, cid) for arm in ARMS for cid in contexts}
    actual = {}
    for row in rows:
        if not isinstance(row, Mapping) or not REQUIRED <= set(row):
            raise ValueError("missing result row fields")
        key = (row["arm"], row["case_id"])
        if key not in expected or key in actual:
            raise ValueError("out-of-scope or duplicate result row")
        cid = row["case_id"]
        case, clauses = contexts[cid]
        actual[key] = _score(row, case, clauses, overlays[cid], allowed.get(cid))
    if set(actual) != expected:
        raise ValueError("incomplete result cohort")
    by_arm = {arm: [actual[arm, cid] for cid in contexts] for arm in ARMS}
    comparisons = [(a, b) for a, b in zip(ARMS[:-1], ARMS[1:], strict=True)]
    comparisons += [(ARMS[0], arm) for arm in ARMS[2:]]
    return {
        "case_count": len(contexts),
        "reference_count": sum(len(case["references"]) for case, _ in contexts.values()),
        "arms": {arm: _aggregate(by_arm[arm], arm) for arm in ARMS},
        "paired": {f"{a}->{b}": _pair(by_arm[a], by_arm[b]) for a, b in comparisons},
        "scope": "development_only; not_service_accuracy",
        "latency_scope": "logical_arm_sum; shared_calls_not_independent_wall_time",
        "raw_geometry_scope": "overlap_and_repetition_not_adjudicated_semantic_duplicates",
        "failed_rows_count_as_reference_omissions_not_abstentions": True,
    }
