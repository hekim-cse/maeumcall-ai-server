"""Pure paired result aggregation for fixed candidate-list development evaluations.

No model invocation, request assembly, candidate generation or service integration
occurs here. Failed calls never count as deliberate abstention or complete-case
matches. The adopted references and semantic overlays remain separate contracts.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from statistics import median

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_span_scoring import _coordinate, score_case

STATUSES = frozenset({"ok", "transport_error", "parse_error", "contract_error", "finish_error"})
OPTIONAL_ROW_FIELDS = frozenset({"overflow", "error_code", "predicted_occurrences"})
PARSE_CODES = frozenset(
    {"invalid_json", "duplicate_key", "nonfinite_number", "response_type_invalid"}
)
DUPLICATE_SELECTION_CODES = frozenset({"event_id_duplicate", "candidate_id_duplicate"})
OCCURRENCES = frozenset({"observed", "uncertain", "nonoccurring"})
ROW_FIELDS = frozenset(
    {"case_id", "condition_id", "status", "prediction_coordinates", "elapsed_seconds", "abstained"}
)


def _ratio(n, d):
    return {"numerator": n, "denominator": d, "ratio": n / d if d else None}


def _percentile(values, q):
    """Linear interpolation between sorted observations, no sample extrapolation."""
    if not values:
        return None
    index = (len(values) - 1) * q
    lower = math.floor(index)
    upper = math.ceil(index)
    return values[lower] + (values[upper] - values[lower]) * (index - lower)


def _latencies(values):
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "p50_seconds": median(ordered) if ordered else None,
        "p95_seconds": _percentile(ordered, 0.95),
    }


def _bounded_coordinate(raw, clauses):
    position = _coordinate(raw)
    ci, start, end = position
    if ci > len(clauses) or end > len(clauses[ci - 1]):
        raise ValueError("coordinate outside source")
    if not clauses[ci - 1][start:end].strip():
        raise ValueError("coordinate covers only whitespace")
    return position


def _latency(value, status):
    if value is None:
        if status == "ok":
            raise ValueError("valid result requires measured latency")
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid elapsed_seconds")
    return float(value)


def _prepare(cases, semantic_rows, condition_ids, allowed_coordinates):
    conditions = tuple(condition_ids)
    if (
        len(conditions) != 2
        or len(set(conditions)) != 2
        or any(not isinstance(x, str) or not x.strip() for x in conditions)
        or not isinstance(allowed_coordinates, Mapping)
        or set(allowed_coordinates) != set(conditions)
    ):
        raise ValueError(
            "expected two distinct paired conditions with frozen candidate coordinates"
        )
    contexts = {}
    for case in cases:
        cid = case["id"]
        if not isinstance(cid, str) or not cid.strip() or cid in contexts:
            raise ValueError("duplicate or invalid case identity")
        clauses = split_clauses(case["user_message"])
        for ref in case["references"]:
            _bounded_coordinate(ref, clauses)
        contexts[cid] = (case, clauses)
    if not contexts:
        raise ValueError("paired case scope is empty")

    overlays = defaultdict(list)
    seen_ids = set()
    for row in semantic_rows:
        cid = row["case_id"]
        if cid not in contexts or row["candidate_id"] in seen_ids:
            raise ValueError("out-of-scope or duplicate semantic overlay identity")
        seen_ids.add(row["candidate_id"])
        _, clauses = contexts[cid]
        _bounded_coordinate(row["coordinate"], clauses)
        overlays[cid].append(row)
    # Validate the entire semantic overlay even if later calls failed.
    for cid, (case, _) in contexts.items():
        score_case(
            case_id=cid, references=case["references"], predictions=[], semantic_rows=overlays[cid]
        )
    candidate_sets = {}
    for condition in conditions:
        by_case = allowed_coordinates[condition]
        if not isinstance(by_case, Mapping) or set(by_case) != set(contexts):
            raise ValueError("frozen candidate case scope differs")
        for cid, coords in by_case.items():
            _, clauses = contexts[cid]
            positions = [_bounded_coordinate(x, clauses) for x in coords]
            if len(set(positions)) != len(positions):
                raise ValueError("duplicate frozen candidate coordinate")
            candidate_sets[(condition, cid)] = set(positions)
    return conditions, contexts, overlays, candidate_sets


def _validate_results(results, conditions, contexts, candidate_sets, *, require_complete=True):
    actual = {}
    expected = {(condition, cid) for condition in conditions for cid in contexts}
    for row in results:
        if (
            not isinstance(row, Mapping)
            or not ROW_FIELDS <= set(row)
            or not set(row) <= ROW_FIELDS | OPTIONAL_ROW_FIELDS
        ):
            raise ValueError("invalid result row fields")
        condition, cid = row["condition_id"], row["case_id"]
        key = (condition, cid)
        if key not in expected or key in actual:
            raise ValueError("duplicate or out-of-scope result row")
        status = row["status"]
        if status not in STATUSES:
            raise ValueError("invalid result status")
        elapsed = _latency(row["elapsed_seconds"], status)
        predictions = row["prediction_coordinates"]
        if type(predictions) not in (tuple, list):
            raise ValueError("invalid prediction coordinate list")
        abstained = row["abstained"]
        overflow = row.get("overflow", False if status == "ok" else None)
        error_code = row.get("error_code", None if status == "ok" else status)
        occurrences = row.get("predicted_occurrences")
        _, clauses = contexts[cid]
        if status == "ok":
            if (
                (abstained is not None and type(abstained) is not bool)
                or (abstained is True and predictions)
                or type(overflow) is not bool
                or error_code is not None
                or (overflow and not predictions)
            ):
                raise ValueError("invalid successful result metadata")
            if occurrences is not None and (
                type(occurrences) not in (tuple, list)
                or len(occurrences) != len(predictions)
                or any(x not in OCCURRENCES for x in occurrences)
            ):
                raise ValueError("invalid predicted occurrence sequence")
            positions = [_bounded_coordinate(raw, clauses) for raw in predictions]
            if any(position not in candidate_sets[key] for position in positions):
                raise ValueError("prediction not in frozen candidate allowlist")
        else:
            if (
                predictions
                or abstained is not None
                or overflow is not None
                or occurrences is not None
                or not isinstance(error_code, str)
                or not error_code.strip()
            ):
                raise ValueError("failed result must not contain predictions or abstention")
            positions = []
        actual[key] = {
            "case_id": cid,
            "condition_id": condition,
            "status": status,
            "prediction_coordinates": positions,
            "elapsed_seconds": elapsed,
            "abstained": abstained,
            "overflow": overflow,
            "error_code": error_code,
            "predicted_occurrences": list(occurrences) if occurrences is not None else None,
        }
    if require_complete and set(actual) != expected:
        raise ValueError(
            "incomplete paired result coverage; missing calls must be explicitly logged"
        )
    return actual


def _score_result(row, case, overlays):
    scored = score_case(
        case_id=case["id"],
        references=case["references"],
        predictions=row["prediction_coordinates"],
        semantic_rows=overlays,
    )
    valid = row["status"] == "ok"
    strict = scored["strict"]
    semantic = scored["semantic"]
    strict_complete = (
        valid
        and not row["overflow"]
        and strict["matched_reference_count"] == strict["reference_count"]
        and strict["prediction_count"] == strict["matched_reference_count"]
    )
    semantic_complete = (
        valid
        and not row["overflow"]
        and semantic["matched_reference_count"] == semantic["reference_count"]
        and semantic["prediction_count"] == semantic["matched_reference_count"]
        and semantic["unresolved_prediction_count"] == 0
    )
    occurrence_scores = None
    if valid and row["predicted_occurrences"] is not None:
        refs = {r["id"]: r["occurrence_status"] for r in case["references"]}
        occurrence_scores = {}
        for name in ("strict", "semantic"):
            matches = scored[name]["matches"]
            correct = sum(
                row["predicted_occurrences"][m["prediction_index"]] == refs[m["reference_id"]]
                for m in matches
            )
            occurrence_scores[name] = {
                "matched_spans": len(matches),
                "matched_span_and_occurrence": correct,
            }
    return {
        **row,
        "occurrence_among_matched_reference_spans": occurrence_scores,
        "known_anchor_set_strict_complete": strict_complete,
        "known_anchor_set_semantic_complete": semantic_complete,
        "scores": scored,
    }


def _aggregate(rows):
    strict, semantic = Counter(), Counter()
    status = Counter()
    strict_complete = semantic_complete = abstentions = explicit_abstention_valid = empty_valid = 0
    empty_with_reference = empty_without_reference = reference_valid = none_valid = (
        overflow_valid
    ) = 0
    reference_cases = none_cases = 0
    error_codes = Counter()
    occurrence = {name: Counter() for name in ("strict", "semantic")}
    occurrence_available_cases = 0
    latencies, valid_latencies = [], []
    for row in rows:
        status[row["status"]] += 1
        if row["elapsed_seconds"] is not None:
            latencies.append(row["elapsed_seconds"])
        has_reference = bool(row["scores"]["strict"]["reference_count"])
        reference_cases += has_reference
        none_cases += not has_reference
        if row["status"] == "ok":
            valid_latencies.append(row["elapsed_seconds"])
            explicit_abstention_valid += row["abstained"] is not None
            abstentions += row["abstained"] is True
            empty = not row["prediction_coordinates"]
            empty_valid += empty
            reference_valid += has_reference
            none_valid += not has_reference
            empty_with_reference += empty and has_reference
            empty_without_reference += empty and not has_reference
            overflow_valid += row["overflow"]
        else:
            error_codes[row["error_code"]] += 1
        if row["occurrence_among_matched_reference_spans"] is not None:
            occurrence_available_cases += 1
            for name in occurrence:
                occurrence[name].update(row["occurrence_among_matched_reference_spans"][name])
        strict_complete += row["known_anchor_set_strict_complete"]
        semantic_complete += row["known_anchor_set_semantic_complete"]
        scores = row["scores"]
        strict.update(
            {
                k: scores["strict"][k]
                for k in (
                    "prediction_count",
                    "reference_count",
                    "matched_reference_count",
                    "nonexact_or_duplicate_prediction_count",
                    "missing_adopted_reference_count",
                )
            }
        )
        semantic.update(
            {
                k: scores["semantic"][k]
                for k in (
                    "prediction_count",
                    "reference_count",
                    "matched_reference_count",
                    "exact_match_count",
                    "approved_alternative_match_count",
                    "insufficient_for_full_anchor_count",
                    "remain_uncertain_count",
                    "unreviewed_count",
                    "duplicate_coordinate_count",
                    "duplicate_unresolved_coordinate_count",
                    "surplus_approved_coordinate_count",
                    "unresolved_prediction_count",
                    "uncredited_adopted_reference_count",
                    "known_prediction_precision_denominator",
                )
            }
        )
    p, r, hit = (
        strict["prediction_count"],
        strict["reference_count"],
        strict["matched_reference_count"],
    )
    sp, sr, sh = (
        semantic["prediction_count"],
        semantic["reference_count"],
        semantic["matched_reference_count"],
    )
    return {
        "case_count": len(rows),
        "status_counts": {s: status[s] for s in sorted(STATUSES)},
        "valid_contract_rate": _ratio(status["ok"], len(rows)),
        "explicit_abstention_contract_valid_cases": explicit_abstention_valid,
        "deliberate_abstention_count": abstentions if explicit_abstention_valid else None,
        "deliberate_abstention_rate_among_explicit_valid": _ratio(
            abstentions, explicit_abstention_valid
        ),
        "valid_empty_selection_count": empty_valid,
        "valid_empty_selection_rate": _ratio(empty_valid, status["ok"]),
        "valid_empty_selection_reference_bearing": {
            "all_cases": reference_cases,
            "valid_cases": reference_valid,
            "empty_valid_rate": _ratio(empty_with_reference, reference_valid),
        },
        "valid_empty_selection_no_reference": {
            "all_cases": none_cases,
            "valid_cases": none_valid,
            "empty_valid_rate": _ratio(empty_without_reference, none_valid),
        },
        "valid_overflow_count": overflow_valid,
        "valid_overflow_rate": _ratio(overflow_valid, status["ok"]),
        "error_code_counts": dict(sorted(error_codes.items())),
        "duplicate_selection_contract_rejection_rate": _ratio(
            sum(error_codes[c] for c in DUPLICATE_SELECTION_CODES), len(rows)
        ),
        "occurrence_among_matched_reference_spans": {
            "valid_cases_with_occurrence_predictions": occurrence_available_cases,
            **{
                name: _ratio(c["matched_span_and_occurrence"], c["matched_spans"])
                for name, c in occurrence.items()
            },
        },
        "strict": {
            **{
                k: strict[k]
                for k in (
                    "prediction_count",
                    "reference_count",
                    "matched_reference_count",
                    "nonexact_or_duplicate_prediction_count",
                    "missing_adopted_reference_count",
                )
            },
            "precision": _ratio(hit, p),
            "recall": _ratio(hit, r),
            "f1": _ratio(2 * hit, p + r),
            "known_anchor_set_complete": _ratio(strict_complete, len(rows)),
        },
        "semantic": {
            **{
                k: semantic[k]
                for k in (
                    "prediction_count",
                    "reference_count",
                    "matched_reference_count",
                    "exact_match_count",
                    "approved_alternative_match_count",
                    "insufficient_for_full_anchor_count",
                    "remain_uncertain_count",
                    "unreviewed_count",
                    "duplicate_coordinate_count",
                    "duplicate_unresolved_coordinate_count",
                    "surplus_approved_coordinate_count",
                    "unresolved_prediction_count",
                    "uncredited_adopted_reference_count",
                    "known_prediction_precision_denominator",
                )
            },
            "known_prediction_precision": _ratio(
                sh, semantic["known_prediction_precision_denominator"]
            ),
            "all_prediction_credited_precision_lower_bound": _ratio(sh, sp),
            "adopted_reference_credited_recall_lower_bound": _ratio(sh, sr),
            "all_prediction_credited_f1_lower_bound": _ratio(2 * sh, sp + sr),
            "known_anchor_set_complete": _ratio(semantic_complete, len(rows)),
        },
        "latency_all_measured_calls": _latencies(latencies),
        "latency_valid_calls_only": _latencies(valid_latencies),
    }


def _comparison(left, right):
    """Pair counts rather than compare unaligned successful subsets."""
    if len(left) != len(right):
        raise ValueError("paired result count differs")
    transitions = {
        name: Counter()
        for name in (
            "strict_reference_hits",
            "semantic_reference_hits",
            "strict_complete",
            "semantic_complete",
        )
    }
    for old, new in zip(left, right, strict=True):
        if old["case_id"] != new["case_id"]:
            raise ValueError("paired result identity differs")
        for name, old_value, new_value in (
            (
                "strict_reference_hits",
                old["scores"]["strict"]["matched_reference_count"],
                new["scores"]["strict"]["matched_reference_count"],
            ),
            (
                "semantic_reference_hits",
                old["scores"]["semantic"]["matched_reference_count"],
                new["scores"]["semantic"]["matched_reference_count"],
            ),
            (
                "strict_complete",
                old["known_anchor_set_strict_complete"],
                new["known_anchor_set_strict_complete"],
            ),
            (
                "semantic_complete",
                old["known_anchor_set_semantic_complete"],
                new["known_anchor_set_semantic_complete"],
            ),
        ):
            label = (
                "improved"
                if new_value > old_value
                else "worsened"
                if new_value < old_value
                else "unchanged"
            )
            transitions[name][label] += 1
    return {
        "paired_case_count": len(left),
        "transitions": {
            name: {k: count[k] for k in ("improved", "worsened", "unchanged")}
            for name, count in transitions.items()
        },
    }


def score_paired_results(*, cases, semantic_rows, condition_ids, allowed_coordinates, results):
    """Score two condition rows for every frozen case.

    Each row has exactly case_id, condition_id, status, prediction_coordinates,
    elapsed_seconds and abstained. Transport/parse failures require empty
    coordinates and null abstained. Failed calls count as uncredited references
    in all-input metrics and never as successful empty sets. The valid-paired
    subset is reported independently, with observed latency differences only
    over common valid cases.
    """
    conditions, contexts, overlays, candidate_sets = _prepare(
        cases, semantic_rows, condition_ids, allowed_coordinates
    )
    actual = _validate_results(results, conditions, contexts, candidate_sets)
    baseline, comparison = conditions
    scored = {
        condition: [
            _score_result(actual[(condition, cid)], contexts[cid][0], overlays[cid])
            for cid in contexts
        ]
        for condition in conditions
    }
    valid_pairs = [
        (old, new)
        for old, new in zip(scored[baseline], scored[comparison], strict=True)
        if old["status"] == new["status"] == "ok"
    ]
    valid_old = [old for old, _ in valid_pairs]
    valid_new = [new for _, new in valid_pairs]
    delta = [new["elapsed_seconds"] - old["elapsed_seconds"] for old, new in valid_pairs]
    return {
        "baseline_condition": baseline,
        "comparison_condition": comparison,
        "expected_case_count": len(contexts),
        "condition_metrics_all_inputs": {c: _aggregate(scored[c]) for c in conditions},
        "condition_metrics_common_valid_pairs": {
            baseline: _aggregate(valid_old),
            comparison: _aggregate(valid_new),
        },
        "paired_all_inputs": _comparison(scored[baseline], scored[comparison]),
        "paired_common_valid": _comparison(valid_old, valid_new),
        "latency_common_valid_pairs": {
            "pair_count": len(valid_pairs),
            baseline: _latencies([r["elapsed_seconds"] for r in valid_old]),
            comparison: _latencies([r["elapsed_seconds"] for r in valid_new]),
            "comparison_minus_baseline": _latencies(delta),
        },
        "case_results": scored,
        "failed_calls_count_as_missing_adopted_references_not_abstention": True,
        "empty_valid_set_is_not_verified_no_hazard": True,
        "semantic_scores_are_not_exhaustive_inventory_or_service_accuracy": True,
    }


MODEL_ROW_FIELDS = frozenset(
    {
        "case_id",
        "arm",
        "subset",
        "assigned_intent",
        "candidate_count",
        "contract_valid",
        "error",
        "overflow",
        "predictions",
        "latency_ms",
        "request_sha256",
        "raw_sha256",
        "finish_reason",
        "transport_error",
    }
)
MODEL_ARMS = ("v1", "v2")


def _normalize_model_rows(model_result, case_map, case_subsets, allowed_coordinates):
    if (
        type(model_result.get("complete")) is not bool
        or type(model_result.get("runtime_final_attested")) is not bool
        or not isinstance(model_result.get("rows"), list)
    ):
        raise ValueError("model result completion metadata invalid")
    normalized = []
    for row in model_result["rows"]:
        if not isinstance(row, Mapping) or set(row) != MODEL_ROW_FIELDS:
            raise ValueError("unexpected model result fields")
        cid, arm = row["case_id"], row["arm"]
        if cid not in case_map or arm not in MODEL_ARMS:
            raise ValueError("unexpected model case or arm")
        if (
            row["subset"] != case_subsets[cid]
            or row["assigned_intent"] != case_map[cid]["assigned_intent"]
            or type(row["candidate_count"]) is not int
            or row["candidate_count"] != len(allowed_coordinates[arm][cid])
            or type(row["contract_valid"]) is not bool
            or type(row["predictions"]) is not list
        ):
            raise ValueError("model result metadata differs from frozen cohort")
        latency = row["latency_ms"]
        if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
            raise ValueError("invalid model latency_ms")
        if not _is_sha256(row["request_sha256"]) or (
            row["raw_sha256"] is not None and not _is_sha256(row["raw_sha256"])
        ):
            raise ValueError("invalid model request or response SHA")
        error, transport = row["error"], row["transport_error"]
        coords, occurrences = [], []
        if row["contract_valid"]:
            if (
                error is not None
                or transport is not None
                or row["finish_reason"] != "stop"
                or type(row["overflow"]) is not bool
                or len(row["predictions"]) > 3
                or (row["overflow"] and len(row["predictions"]) != 3)
            ):
                raise ValueError("contract-valid model response metadata inconsistent")
            for prediction in row["predictions"]:
                if not isinstance(prediction, Mapping) or set(prediction) != {
                    "clause_index",
                    "start",
                    "end",
                    "occurrence",
                }:
                    raise ValueError("unexpected model prediction fields")
                pos = _coordinate(prediction)
                if prediction["occurrence"] not in OCCURRENCES:
                    raise ValueError("invalid model predicted occurrence")
                coords.append(pos)
                occurrences.append(prediction["occurrence"])
            if len(coords) != len(set(coords)):
                raise ValueError("contract-valid result contains rejected duplicate coordinates")
            # The runner's inventory contract rejects overlap and out-of-order
            # coordinates. Enforce the same property on public scored rows.
            if any(
                (new[0], new[1]) < (old[0], old[2])
                for old, new in zip(coords, coords[1:], strict=False)
            ):
                raise ValueError("contract-valid result contains overlapping coordinates")
            status = "ok"
        else:
            if (
                row["predictions"]
                or row["overflow"] is not None
                or not isinstance(error, str)
                or not error.strip()
            ):
                raise ValueError("contract-invalid model result contains a claimed prediction")
            if transport is not None:
                if not isinstance(transport, str) or error != f"transport:{transport}":
                    raise ValueError("transport failure metadata inconsistent")
                status = "transport_error"
            elif error.startswith("finish_reason:") or error == "finish_reason":
                status = "finish_error"
            elif error in PARSE_CODES:
                status = "parse_error"
            else:
                status = "contract_error"
        normalized.append(
            {
                "case_id": cid,
                "condition_id": arm,
                "status": status,
                "prediction_coordinates": coords,
                "predicted_occurrences": occurrences if status == "ok" else None,
                "elapsed_seconds": float(latency) / 1000,
                # The model only emits events + overflow. An empty result
                # cannot distinguish explicit absence from abstention.
                "abstained": None,
                "overflow": row["overflow"],
                "error_code": error,
            }
        )
    return normalized


def _is_sha256(value):
    return (
        isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)
    )


def _paired_response_variability(ids, raw_rows, normalized_rows, allowed_coordinates):
    counts = Counter()
    details = []
    for cid in ids:
        left, right = (normalized_rows[(arm, cid)] for arm in MODEL_ARMS)
        raw_left, raw_right = (raw_rows[(arm, cid)] for arm in MODEL_ARMS)
        same_request = raw_left["request_sha256"] == raw_right["request_sha256"]
        same_candidate_map = tuple(map(_coordinate, allowed_coordinates["v1"][cid])) == tuple(
            map(_coordinate, allowed_coordinates["v2"][cid])
        )
        if same_request and not same_candidate_map:
            raise ValueError("identical request SHA conflicts with changed candidate coordinates")
        counts["paired_case_count"] += 1
        counts["same_request_count"] += same_request
        counts["changed_request_count"] += not same_request
        counts["same_candidate_map_count"] += same_candidate_map
        counts["changed_candidate_map_count"] += not same_candidate_map
        counts["changed_request_same_candidate_map_count"] += (
            not same_request and same_candidate_map
        )
        if raw_left["raw_sha256"] is not None and raw_right["raw_sha256"] is not None:
            counts["both_evidence_file_sha_available_count"] += 1
            counts["same_evidence_file_sha_count"] += (
                raw_left["raw_sha256"] == raw_right["raw_sha256"]
            )
        same_status = left["status"] == right["status"]
        counts["status_changed_count"] += not same_status
        if left["status"] == right["status"] == "ok":
            counts["both_valid_count"] += 1
            same_coords = left["prediction_coordinates"] == right["prediction_coordinates"]
            same_occurrence = left["predicted_occurrences"] == right["predicted_occurrences"]
            same_overflow = left["overflow"] == right["overflow"]
            same_valid_response = same_coords and same_occurrence and same_overflow
            counts["both_valid_same_predictions_occurrence_overflow_count"] += same_valid_response
            counts[
                "both_valid_changed_predictions_occurrence_or_overflow_count"
            ] += not same_valid_response
            counts["both_valid_same_coordinates_different_occurrence_count"] += (
                same_coords and not same_occurrence
            )
            counts["both_valid_same_coordinates_occurrence_different_overflow_count"] += (
                same_coords and same_occurrence and not same_overflow
            )
            outcome = "same_valid_selection" if same_valid_response else "changed_valid_selection"
        elif left["status"] != "ok" and right["status"] != "ok":
            counts["both_invalid_count"] += 1
            same_error = same_status and left["error_code"] == right["error_code"]
            counts["both_invalid_same_status_error_count"] += same_error
            counts["both_invalid_different_status_error_count"] += not same_error
            outcome = (
                "same_invalid_status_error" if same_error else "different_invalid_status_error"
            )
        else:
            counts["one_valid_one_invalid_count"] += 1
            outcome = "one_valid_one_invalid"
        details.append(
            {
                "case_id": cid,
                "request_sha_equal": same_request,
                "candidate_coordinates_equal": same_candidate_map,
                "response_comparison": outcome,
            }
        )
    expected_counts = (
        "paired_case_count",
        "same_request_count",
        "changed_request_count",
        "same_candidate_map_count",
        "changed_candidate_map_count",
        "changed_request_same_candidate_map_count",
        "both_evidence_file_sha_available_count",
        "same_evidence_file_sha_count",
        "status_changed_count",
        "both_valid_count",
        "both_valid_same_predictions_occurrence_overflow_count",
        "both_valid_changed_predictions_occurrence_or_overflow_count",
        "both_valid_same_coordinates_different_occurrence_count",
        "both_valid_same_coordinates_occurrence_different_overflow_count",
        "both_invalid_count",
        "both_invalid_same_status_error_count",
        "both_invalid_different_status_error_count",
        "one_valid_one_invalid_count",
    )
    return {
        "counts": {k: counts[k] for k in expected_counts},
        "rows": details,
        "evidence_file_sha_includes_latency_not_raw_body_equality": True,
    }


def score_model_result(*, model_result, cases, semantic_rows, allowed_coordinates, case_subsets):
    """Adapt the frozen v1/v2 inventory runner's public result without model access.

    Partial actual prefixes are permitted, but all comparative summaries only
    use cases where both arm requests have an explicit result row. Unattempted
    calls are never synthesized. The runner's complete flag includes runtime
    attestation, separately from the count of recorded attempts.
    """
    cases, semantic_rows = tuple(cases), tuple(semantic_rows)
    case_map = {case["id"]: case for case in cases}
    if (
        len(case_map) != len(cases)
        or set(case_map) != set(case_subsets)
        or any(case["assigned_intent"] not in {"train", "validation"} for case in cases)
        or any(not isinstance(s, str) or not s.strip() for s in case_subsets.values())
    ):
        raise ValueError("model cohort metadata differs")
    if (
        not isinstance(model_result.get("model_name"), str)
        or not model_result["model_name"].strip()
    ):
        raise ValueError("model identity required")
    if not _is_sha256(model_result.get("protocol_sha256")):
        raise ValueError("model protocol SHA required")
    _, contexts, overlays, candidate_sets = _prepare(
        cases, semantic_rows, MODEL_ARMS, allowed_coordinates
    )
    normalized = _normalize_model_rows(model_result, case_map, case_subsets, allowed_coordinates)
    actual = _validate_results(
        normalized, MODEL_ARMS, contexts, candidate_sets, require_complete=False
    )
    raw_rows = {(r["arm"], r["case_id"]): r for r in model_result["rows"]}
    expected = {(arm, cid) for arm in MODEL_ARMS for cid in case_map}
    actual_all_attempts = set(actual) == expected
    if model_result["complete"] != (actual_all_attempts and model_result["runtime_final_attested"]):
        raise ValueError(
            "model completion contradicts attempt coverage or final runtime attestation"
        )
    paired_ids = [cid for cid in case_map if all((arm, cid) in actual for arm in MODEL_ARMS)]

    def score_for(ids, *, include_rows=False):
        ids = set(ids)
        if not ids:
            return None
        result = score_paired_results(
            cases=[c for c in cases if c["id"] in ids],
            semantic_rows=[r for r in semantic_rows if r["case_id"] in ids],
            condition_ids=MODEL_ARMS,
            allowed_coordinates={
                arm: {cid: coords for cid, coords in allowed_coordinates[arm].items() if cid in ids}
                for arm in MODEL_ARMS
            },
            results=[r for r in normalized if r["case_id"] in ids],
        )
        if not include_rows:
            result.pop("case_results")
        return result

    overall = score_for(paired_ids, include_rows=True)
    subset_results = {
        subset: score_for(cid for cid in paired_ids if case_subsets[cid] == subset)
        for subset in sorted(set(case_subsets.values()))
    }
    by_intent = {
        intent: score_for(cid for cid in paired_ids if case_map[cid]["assigned_intent"] == intent)
        for intent in sorted({c["assigned_intent"] for c in cases})
    }
    request_groups = {
        "unchanged_request": [
            cid
            for cid in paired_ids
            if raw_rows[("v1", cid)]["request_sha256"] == raw_rows[("v2", cid)]["request_sha256"]
        ],
        "changed_request": [
            cid
            for cid in paired_ids
            if raw_rows[("v1", cid)]["request_sha256"] != raw_rows[("v2", cid)]["request_sha256"]
        ],
    }
    by_request = {}
    for kind, ids in request_groups.items():
        by_request[kind] = {
            "paired_case_count": len(ids),
            "paired_scores": score_for(ids),
            "response_variability": _paired_response_variability(
                ids, raw_rows, actual, allowed_coordinates
            ),
        }
    return {
        "model_name": model_result["model_name"],
        "protocol_sha256": model_result["protocol_sha256"],
        "complete_attempts": actual_all_attempts,
        "runtime_attestation_complete": model_result["runtime_final_attested"],
        "planned_attempt_count": len(expected),
        "actual_attempt_count": len(actual),
        "paired_case_count": len(paired_ids),
        "planned_case_count": len(case_map),
        "unattempted_case_arm_ids": [
            {"case_id": cid, "arm": arm} for arm, cid in sorted(expected - set(actual))
        ],
        "condition_metrics_attempted_rows_descriptive": {
            arm: _aggregate(
                [
                    _score_result(actual[(arm, cid)], case_map[cid], overlays[cid])
                    for cid in case_map
                    if (arm, cid) in actual
                ]
            )
            for arm in MODEL_ARMS
        },
        "overall": overall,
        "by_subset": subset_results,
        "by_assigned_intent": by_intent,
        "by_request_change": by_request,
        "paired_response_variability": _paired_response_variability(
            paired_ids, raw_rows, actual, allowed_coordinates
        ),
        "explicit_abstention_distinguishable_from_no_event": False,
        "empty_valid_selection_not_automatically_no_hazard": True,
        "contract_duplicate_rejections_included_in_attempt_denominator": True,
        "paired_scores_use_only_explicit_attempt_rows": True,
    }
