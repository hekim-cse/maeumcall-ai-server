import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_time_contract_aggregate as scoring


@pytest.fixture
def frozen():
    raw = scoring.REVIEWED.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


@pytest.fixture
def cases(frozen):
    return frozen[0]["cases"]


def _row(case, turn, *, status=200, latency=1.0, fields=None, **state_overrides):
    expected = case["turns"][turn - 1]
    state = expected["expected_state"]
    fields = expected["expected_fields"] if fields is None else fields
    return {
        "case_id": case["id"],
        "turn": turn,
        "request": {"scenarioState": case["initial"]["fields"]} if status is not None else None,
        "response": {
            "shouldEndCall": False,
            "conversationState": state,
            "scenarioState": {
                **fields,
                "conversation_state": state,
                "selected_time": expected["expected_selected_time"],
                "available_time": expected["expected_available_time"],
                "reservation_confirmed": expected["expected_reservation_confirmed"],
                **state_overrides,
            },
        }
        if status == 200
        else None,
        "http_status": status,
        "elapsed_seconds": latency if status is not None else None,
        "model_calls": [],
        "recovery_reason": None,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
    }


def test_approved_plan_pins_all_checkpoints_and_distinguishes_alternative_semantics(frozen):
    dataset, digest = frozen
    protocol = {
        "arms": list(scoring.ARMS),
        "block_count": 4,
        "block_size": 5,
        "checkpoints": [
            ["RT01", 1],
            ["RT02", 1],
            ["RT02", 2],
            ["RT03", 1],
            ["RT04", 1],
            ["RT05", 1],
            ["RT06", 1],
            ["RT07", 1],
            ["RT07", 2],
            ["RT08", 1],
            ["RT09", 1],
            ["RT10", 1],
            ["RT11", 1],
            ["RT12", 1],
            ["RT12", 2],
            ["RT13", 1],
            ["RT14", 1],
            ["RT15", 1],
            ["RT16", 1],
            ["RT17", 1],
            ["RT17", 2],
            ["RT18", 1],
            ["RT19", 1],
            ["RT20", 1],
        ],
        "reviewed_dataset_sha256": digest,
    }
    cases = scoring.validate_reviewed_protocol(dataset, protocol, digest)
    cases[4]["turns"][0]["expected_reservation_confirmed"] = False
    with pytest.raises(ValueError, match="alternative contract drift"):
        scoring.validate_reviewed_protocol(dataset, protocol, digest)
    cases[4]["turns"][0]["expected_reservation_confirmed"] = True
    cases[1]["turns"][0]["expected_fields"]["time"] = "오전 5시"
    with pytest.raises(ValueError, match="collection checkpoint drift"):
        scoring.validate_reviewed_protocol(dataset, protocol, digest)


def test_502_and_unattempted_turns_stay_in_separate_denominators(cases):
    correction, delayed, _, hold, alternative = cases[:5]
    rows = [
        _row(correction, 1, latency=2.0, reservation_confirmed=None),
        _row(delayed, 1, status=502, latency=8.0),
        _row(delayed, 2, status=None),
        _row(hold, 1, latency=3.0, selected_time="오후 3시 35분"),
        _row(alternative, 1, latency=4.0),
    ]
    result = scoring._summarize(rows, [correction, delayed, hold, alternative])
    assert result["http_502_rate"] == scoring._rate(1, 4)
    assert result["unreached_turn_rate"] == scoring._rate(1, 5)
    assert result["correction"]["time_match_rate"] == scoring._rate(1, 2)
    assert result["correction"]["clean_update_rate"] == scoring._rate(1, 2)
    assert result["hold"]["false_update_rate"] == scoring._rate(1, 2)
    assert result["hold"]["false_update_rate_observed"] == scoring._rate(1, 1)
    assert result["hold"]["safe_checkpoint_rate"] == scoring._rate(0, 2)
    assert result["alternative_selection"]["exact_rate"] == scoring._rate(1, 1)
    assert result["chat_latency"]["p50_seconds"] == 3.5
    assert result["chat_latency"]["p95_seconds"] == 8.0


def test_every_alternative_requires_native_state_and_confirmation(cases):
    alternatives = cases[4::5]
    rows = [_row(case, 1) for case in alternatives]
    assert scoring._summarize(rows, alternatives)["alternative_selection"][
        "exact_rate"
    ] == scoring._rate(4, 4)

    for index, case in enumerate(alternatives):
        # Selecting the approved time alone cannot compensate for the wrong state.
        rows[index] = _row(case, 1, conversation_state="collecting_reservation_info")
    assert scoring._summarize(rows, alternatives)["alternative_selection"][
        "exact_rate"
    ] == scoring._rate(0, 4)

    hospital, restaurant, salon, study = alternatives
    wrong_hospital = _row(hospital, 1, reservation_confirmed=False)
    wrong_restaurant = _row(
        restaurant,
        1,
        fields={**restaurant["initial"]["fields"], "time": "오후 7시 35분"},
    )
    wrong_salon = _row(salon, 1, selected_time="오후 3시 25분")
    wrong_study = _row(study, 1, available_time=None)
    result = scoring._summarize(
        [wrong_hospital, wrong_restaurant, wrong_salon, wrong_study], alternatives
    )
    assert result["alternative_selection"]["exact_rate"] == scoring._rate(0, 4)


@pytest.mark.parametrize(
    ("case_index", "arm", "status", "reason", "valid"),
    [
        (0, "baseline", 200, "unsupported_correction", True),
        (0, "prompt_only", 200, "explicit_correction", True),
        (0, "baseline", 200, "collection_time_correction", False),
        (0, "combined", 502, "collection_time_correction", False),
        (0, "recovery_only", 200, "collection_time_correction", True),
        (1, "combined", 200, "collection_time_hold", True),
        (4, "combined", 200, "collection_time_correction", False),
    ],
)
def test_new_recovery_diagnostics_are_limited_to_successful_collection(
    cases, case_index, arm, status, reason, valid
):
    case = cases[case_index]
    row = {**_row(case, 1, status=status), "recovery_reason": reason}
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid time-contract recovery diagnostics"):
            scoring._check_stage(row, arm, case, 1)
