from copy import deepcopy

import pytest

from experiments.as_safety_v2.semantic_experiment_scoring import score_paired_results

EXACT = (1, 0, 4)
ALTERNATE = (1, 0, 6)
UNKNOWN = (1, 7, 9)
NONE_COORD = (1, 0, 2)


def _fixture():
    cases = [
        {
            "id": "A",
            "user_message": "가나다라마바사아자차",
            "references": [
                {
                    "id": "A-E01",
                    "clause_index": 1,
                    "start": 0,
                    "end": 4,
                    "occurrence_status": "observed",
                }
            ],
        },
        {
            "id": "B",
            "user_message": "가나다라마바사아자차",
            "references": [
                {
                    "id": "B-E01",
                    "clause_index": 1,
                    "start": 0,
                    "end": 4,
                    "occurrence_status": "uncertain",
                }
            ],
        },
        {"id": "C", "user_message": "가나다라마바사아자차", "references": []},
    ]
    overlay = [
        {
            "candidate_id": "A-P002",
            "case_id": "A",
            "coordinate": {"clause_index": 1, "start": 0, "end": 6},
            "reference_id": "A-E01",
            "reference_occurrence": "observed",
            "prior_strict_boundary_status": "hold",
            "strict_coordinate_label_changed": False,
            "training_eligible": False,
            "adopted_semantic_decision": "semantic_sufficient_alternative",
            "semantic_label": "semantic_sufficient_alternative",
            "review_status": "adopted_semantic_review",
        },
    ]
    allowed = {
        "v1": {"A": [EXACT, ALTERNATE, UNKNOWN], "B": [EXACT], "C": [NONE_COORD]},
        "v2": {"A": [EXACT, ALTERNATE, UNKNOWN], "B": [EXACT], "C": [NONE_COORD]},
    }

    def result(condition, cid, coords, *, status="ok", elapsed=1.0, abstained=False):
        return {
            "case_id": cid,
            "condition_id": condition,
            "status": status,
            "prediction_coordinates": coords,
            "elapsed_seconds": elapsed,
            "abstained": abstained,
        }

    results = [
        result("v1", "A", [ALTERNATE, ALTERNATE, UNKNOWN], elapsed=2),
        result("v2", "A", [EXACT], elapsed=1),
        result("v1", "B", [], status="transport_error", elapsed=3, abstained=None),
        result("v2", "B", [], elapsed=2, abstained=True),
        result("v1", "C", [], status="parse_error", elapsed=4, abstained=None),
        result("v2", "C", [], elapsed=3, abstained=False),
    ]
    return {
        "cases": cases,
        "semantic_rows": overlay,
        "condition_ids": ["v1", "v2"],
        "allowed_coordinates": allowed,
        "results": results,
    }


def test_all_attempts_and_valid_paired_keep_errors_abstention_separate():
    r = score_paired_results(**_fixture())
    left = r["condition_metrics_all_inputs"]["v1"]
    right = r["condition_metrics_all_inputs"]["v2"]
    assert left["status_counts"] == {
        "ok": 1,
        "parse_error": 1,
        "transport_error": 1,
        "contract_error": 0,
        "finish_error": 0,
    }
    assert right["status_counts"] == {
        "ok": 3,
        "parse_error": 0,
        "transport_error": 0,
        "contract_error": 0,
        "finish_error": 0,
    }
    assert left["strict"]["matched_reference_count"] == 0
    assert left["strict"]["missing_adopted_reference_count"] == 2
    assert left["semantic"]["matched_reference_count"] == 1
    assert left["semantic"]["duplicate_coordinate_count"] == 1
    assert left["semantic"]["unresolved_prediction_count"] == 1
    assert left["semantic"]["known_prediction_precision"]["ratio"] == 0.5
    assert left["semantic"]["all_prediction_credited_precision_lower_bound"]["ratio"] == 1 / 3
    assert left["semantic"]["adopted_reference_credited_recall_lower_bound"]["ratio"] == 0.5
    assert right["strict"]["f1"]["ratio"] == 2 / 3
    assert left["strict"]["known_anchor_set_complete"]["numerator"] == 0
    assert right["strict"]["known_anchor_set_complete"]["numerator"] == 2
    assert right["deliberate_abstention_count"] == 1
    assert right["valid_empty_selection_count"] == 2
    assert left["valid_empty_selection_count"] == 0
    assert r["paired_common_valid"]["paired_case_count"] == 1
    assert r["paired_all_inputs"]["transitions"]["strict_complete"] == {
        "improved": 2,
        "worsened": 0,
        "unchanged": 1,
    }
    assert r["latency_common_valid_pairs"]["comparison_minus_baseline"] == {
        "count": 1,
        "p50_seconds": -1.0,
        "p95_seconds": -1.0,
    }
    assert left["latency_all_measured_calls"] == {
        "count": 3,
        "p50_seconds": 3.0,
        "p95_seconds": 3.9,
    }


@pytest.mark.parametrize("mutator", ["missing", "duplicate", "unknown", "bad_status", "extra_key"])
def test_invalid_paired_rows_fail_closed(mutator):
    args = _fixture()
    rows = args["results"]
    if mutator == "missing":
        rows.pop()
    elif mutator == "duplicate":
        rows.append(deepcopy(rows[0]))
    elif mutator == "unknown":
        rows[0]["case_id"] = "D"
    elif mutator == "bad_status":
        rows[0]["status"] = "partial"
    else:
        rows[0]["extra"] = True
    with pytest.raises(ValueError):
        score_paired_results(**args)


@pytest.mark.parametrize("latency", [float("nan"), float("inf"), -0.01, True, None])
def test_invalid_success_latency_rejected(latency):
    args = _fixture()
    args["results"][0]["elapsed_seconds"] = latency
    with pytest.raises(ValueError):
        score_paired_results(**args)


def test_result_coordinates_must_be_visible_in_that_condition():
    args = _fixture()
    args["allowed_coordinates"]["v1"]["A"].remove(ALTERNATE)
    with pytest.raises(ValueError, match="allowlist"):
        score_paired_results(**args)


@pytest.mark.parametrize("field,value", [("abstained", True), ("prediction_coordinates", [EXACT])])
def test_failed_call_never_has_predictions_or_abstention(field, value):
    args = _fixture()
    args["results"][2][field] = value
    with pytest.raises(ValueError, match="failed result"):
        score_paired_results(**args)


def _model_fixture():
    args = _fixture()
    cases = args["cases"]
    for case in cases:
        case["assigned_intent"] = "validation" if case["id"] == "C" else "train"
    allowed = args["allowed_coordinates"]
    allowed["v2"]["B"].append(ALTERNATE)
    subsets = {"A": "semantic_review24", "B": "semantic_review24", "C": "none_control12"}

    def row(cid, arm, predictions, *, error=None, transport=None, latency=1000):
        valid = error is None
        coordinates = [
            {"clause_index": p[0], "start": p[1], "end": p[2], "occurrence": occurrence}
            for p, occurrence in predictions
        ]
        request = "a" if cid == "A" else "b" if cid == "C" else ("c" if arm == "v1" else "d")
        return {
            "case_id": cid,
            "arm": arm,
            "subset": subsets[cid],
            "assigned_intent": next(c["assigned_intent"] for c in cases if c["id"] == cid),
            "candidate_count": len(allowed[arm][cid]),
            "contract_valid": valid,
            "error": error,
            "transport_error": transport,
            "overflow": False if valid else None,
            "predictions": coordinates,
            "latency_ms": latency,
            "request_sha256": request * 64,
            "raw_sha256": "e" * 64 if transport is None else None,
            "finish_reason": "stop" if transport is None else None,
        }

    model = {
        "model_name": "synthetic",
        "protocol_sha256": "f" * 64,
        "complete": True,
        "runtime_final_attested": True,
        "rows": [
            row("A", "v1", [(ALTERNATE, "observed")], latency=2000),
            row("A", "v2", [(ALTERNATE, "uncertain")], latency=1500),
            row("B", "v2", [(EXACT, "uncertain")], latency=2500),
            row("B", "v1", [], error="event_id_duplicate", latency=3000),
            row("C", "v1", [], latency=1000),
            row("C", "v2", [], error="transport:timeout", transport="timeout", latency=4000),
        ],
    }
    return {
        "model_result": model,
        "cases": cases,
        "semantic_rows": args["semantic_rows"],
        "allowed_coordinates": allowed,
        "case_subsets": subsets,
    }


def test_model_adapter_counts_duplicate_rejections_empty_and_response_variability():
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    r = score_model_result(**_model_fixture())
    assert r["complete_attempts"] and r["runtime_attestation_complete"]
    assert r["actual_attempt_count"] == r["planned_attempt_count"] == 6
    assert r["paired_case_count"] == 3
    left = r["overall"]["condition_metrics_all_inputs"]["v1"]
    right = r["overall"]["condition_metrics_all_inputs"]["v2"]
    assert left["status_counts"]["contract_error"] == 1
    assert left["duplicate_selection_contract_rejection_rate"] == {
        "numerator": 1,
        "denominator": 3,
        "ratio": 1 / 3,
    }
    assert left["semantic"]["duplicate_coordinate_count"] == 0  # rejected separately
    assert right["status_counts"]["transport_error"] == 1
    assert left["valid_empty_selection_count"] == 1
    assert left["deliberate_abstention_count"] is None
    assert left["valid_empty_selection_no_reference"]["empty_valid_rate"]["numerator"] == 1
    assert left["valid_empty_selection_reference_bearing"]["empty_valid_rate"]["numerator"] == 0
    assert left["occurrence_among_matched_reference_spans"]["semantic"]["ratio"] == 1
    assert right["occurrence_among_matched_reference_spans"]["semantic"]["ratio"] == 0.5
    changes = r["paired_response_variability"]["counts"]
    assert changes["same_request_count"] == 2
    assert changes["changed_request_count"] == 1
    assert changes["both_valid_same_coordinates_different_occurrence_count"] == 1
    assert changes["one_valid_one_invalid_count"] == 2
    assert r["by_request_change"]["unchanged_request"]["paired_case_count"] == 2
    assert r["by_request_change"]["changed_request"]["paired_case_count"] == 1
    none = r["by_subset"]["none_control12"]["condition_metrics_all_inputs"]
    assert none["v2"]["valid_empty_selection_count"] == 0


def test_partial_run_uses_only_recorded_complete_pairs():
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    model = args["model_result"]
    model["complete"] = False
    model["runtime_final_attested"] = False
    model["rows"] = model["rows"][:3]
    r = score_model_result(**args)
    assert not r["complete_attempts"] and not r["runtime_attestation_complete"]
    assert r["actual_attempt_count"] == 3 and r["planned_attempt_count"] == 6
    assert r["paired_case_count"] == 1
    assert r["overall"]["expected_case_count"] == 1
    assert r["by_subset"]["none_control12"] is None
    assert r["condition_metrics_attempted_rows_descriptive"]["v2"]["case_count"] == 2
    assert r["condition_metrics_attempted_rows_descriptive"]["v1"]["case_count"] == 1
    assert r["unattempted_case_arm_ids"] == [
        {"case_id": "B", "arm": "v1"},
        {"case_id": "C", "arm": "v1"},
        {"case_id": "C", "arm": "v2"},
    ]


def test_partial_without_pairs_reports_no_comparison():
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    args["model_result"]["complete"] = False
    args["model_result"]["runtime_final_attested"] = False
    args["model_result"]["rows"] = args["model_result"]["rows"][:1]
    r = score_model_result(**args)
    assert r["actual_attempt_count"] == 1
    assert r["paired_case_count"] == 0 and r["overall"] is None
    assert r["by_request_change"]["unchanged_request"]["paired_scores"] is None


@pytest.mark.parametrize(
    "corruption", ["missing_complete", "bad_digest", "duplicate_success", "map_mismatch"]
)
def test_model_adapter_rejects_contradictory_public_metadata(corruption):
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    rows = args["model_result"]["rows"]
    if corruption == "missing_complete":
        rows.pop()
    elif corruption == "bad_digest":
        rows[0]["request_sha256"] = "wrong"
    elif corruption == "duplicate_success":
        rows[0]["predictions"].append(deepcopy(rows[0]["predictions"][0]))
    else:
        rows[2]["request_sha256"] = rows[3]["request_sha256"]
    with pytest.raises(ValueError):
        score_model_result(**args)


def test_whitespace_failure_error_code_rejected():
    args = _fixture()
    args["results"][2]["error_code"] = " "
    with pytest.raises(ValueError, match="failed result"):
        score_paired_results(**args)


def test_partial_fatal_run_can_still_have_final_runtime_attestation():
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    result = args["model_result"]
    # A fatal transport call is actual evidence, with a successful final
    # runtime attestation but no other attempted calls.
    result["rows"] = [result["rows"][-1]]
    result["complete"] = False
    result["runtime_final_attested"] = True
    scored = score_model_result(**args)
    assert scored["actual_attempt_count"] == 1
    assert not scored["complete_attempts"]
    assert scored["runtime_attestation_complete"]
    assert scored["paired_case_count"] == 0
    assert scored["overall"] is None


@pytest.mark.parametrize("value", [None, "true", 1])
def test_invalid_runtime_attestation_metadata_rejected(value):
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    args["model_result"]["runtime_final_attested"] = value
    with pytest.raises(ValueError, match="completion metadata"):
        score_model_result(**args)


def test_all_attempts_without_final_attestation_is_not_complete_runtime():
    from experiments.as_safety_v2.semantic_experiment_scoring import score_model_result

    args = _model_fixture()
    args["model_result"]["complete"] = False
    args["model_result"]["runtime_final_attested"] = False
    r = score_model_result(**args)
    assert r["complete_attempts"]
    assert not r["runtime_attestation_complete"]
    assert r["paired_case_count"] == 3
