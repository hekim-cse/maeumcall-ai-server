import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import (
    reservation_alternative_selection_aggregate as scoring,
)


@pytest.fixture
def frozen():
    raw = scoring.REVIEWED.read_bytes()
    dataset = json.loads(raw)
    digest = sha256(raw).hexdigest()
    protocol = {
        "arms": list(scoring.ARMS),
        "block_count": 4,
        "block_size": 6,
        "checkpoints": [
            [case["id"], index]
            for case in dataset["cases"]
            for index in range(1, len(case["turns"]) + 1)
        ],
        "reviewed_dataset_sha256": digest,
    }
    return dataset, protocol, digest


def _row(case, turn, *, status=200, latency=1.0, **changes):
    expected = case["turns"][turn - 1]
    initial = case["initial"]
    state = expected["expected_state"]
    options = expected["expected_alternative_times"]
    lookup = {
        "availability_status": "unavailable",
        "availability_reason": "requested_time_unavailable",
        "availability_message_hint": "다른 시간에 이용할 수 있습니다.",
    }
    returned_lookup = dict.fromkeys(lookup) if state == "collecting_reservation_info" else lookup
    return {
        "case_id": case["id"],
        "turn": turn,
        "request": {
            "conversationState": initial["conversation_state"],
            "scenarioState": {
                **initial["fields"],
                "alternative_times": initial["alternative_times"],
                **lookup,
                "reservation_confirmed": False,
            },
        }
        if status is not None
        else None,
        "response": {
            "shouldEndCall": False,
            "conversationState": state,
            "scenarioState": {
                **expected["expected_fields"],
                "conversation_state": state,
                "user_action": expected["expected_action"],
                "selected_time": expected["expected_selected_time"],
                "available_time": expected["expected_available_time"],
                "reservation_confirmed": expected["expected_reservation_confirmed"],
                "alternative_times": initial["alternative_times"] if options is None else options,
                **returned_lookup,
                **changes,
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


def test_approved_plan_has_28_checkpoints_and_distinct_denominators(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    assert len(cases) == 24
    rows = [_row(case, turn) for case in cases for turn in range(1, len(case["turns"]) + 1)]
    summary = scoring._summarize(rows, cases)
    assert summary["selection"]["exact_rate"] == scoring._rate(12, 12)
    assert summary["off_list"]["safe_checkpoint_rate"] == scoring._rate(8, 8)
    assert summary["hold"]["safe_checkpoint_rate"] == scoring._rate(8, 8)


def test_approved_off_list_options_must_follow_each_native_state(frozen):
    dataset, protocol, digest = frozen
    dataset["cases"][2]["turns"][0]["expected_alternative_times"] = []
    with pytest.raises(ValueError, match="approved off_list checkpoint drift"):
        scoring.validate_reviewed_protocol(dataset, protocol, digest)


def test_502_and_skip_are_distinct_from_observed_mutation(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    chosen, _, inquiry, _, hold, two_turn = cases[:6]
    rows = [
        _row(chosen, 1, latency=2),
        _row(inquiry, 1, latency=4, selected_time="오전 10시 20분"),
        _row(hold, 1, latency=5, alternative_times=[]),
        _row(two_turn, 1, status=502, latency=7),
        _row(two_turn, 2, status=None),
    ]
    result = scoring._summarize(rows, [chosen, inquiry, hold, two_turn])
    assert result["http_502_rate"] == scoring._rate(1, 4)
    assert result["unreached_turn_rate"] == scoring._rate(1, 5)
    assert result["selection"]["exact_rate"] == scoring._rate(1, 2)
    assert result["selection"]["exact_rate_observed"] == scoring._rate(1, 1)
    assert result["off_list"]["false_approval_rate"] == scoring._rate(1, 1)
    assert result["off_list"]["safe_checkpoint_rate"] == scoring._rate(0, 1)
    assert result["hold"]["false_update_rate"] == scoring._rate(1, 2)
    assert result["hold"]["false_update_rate_observed"] == scoring._rate(1, 1)
    assert result["hold"]["safe_checkpoint_rate"] == scoring._rate(0, 2)
    assert result["chat_latency"]["p95_seconds"] == 7


def test_right_time_with_wrong_state_or_pending_hospital_confirmation_fails(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    hospital, restaurant, salon, study = cases[::6]
    rows = [
        _row(hospital, 1, reservation_confirmed=False),
        _row(restaurant, 1, conversation_state="reservation_unavailable"),
        _row(salon, 1, available_time=None),
        _row(study, 1, start_time=study["initial"]["fields"]["start_time"]),
    ]
    result = scoring._summarize(rows, [hospital, restaurant, salon, study])
    assert result["selection"]["exact_rate"] == scoring._rate(0, 4)


def test_wrong_off_list_route_without_a_slot_is_not_false_approval(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    case = cases[2]
    row = _row(case, 1, user_action="unknown")
    result = scoring._score_turn(case, 1, row)
    assert not result["checkpoint_matches"]
    assert not result["false_approval"]


@pytest.mark.parametrize(
    "key", ("availability_status", "availability_reason", "availability_message_hint")
)
@pytest.mark.parametrize("case_index", [8, 14, 20])
def test_non_hospital_off_list_clears_lookup_metadata_without_approving(frozen, key, case_index):
    case = scoring.validate_reviewed_protocol(*frozen)[case_index]
    row = _row(case, 1)
    assert scoring._score_turn(case, 1, row)["checkpoint_matches"]

    stale = row["request"]["scenarioState"][key]
    result = scoring._score_turn(case, 1, _row(case, 1, **{key: stale}))
    assert not result["checkpoint_matches"]
    assert not result["false_approval"]


@pytest.mark.parametrize(
    "key", ("availability_status", "availability_reason", "availability_message_hint")
)
def test_hospital_off_list_preserves_incoming_lookup_metadata(frozen, key):
    case = scoring.validate_reviewed_protocol(*frozen)[2]
    row = _row(case, 1)
    assert scoring._score_turn(case, 1, row)["checkpoint_matches"]

    result = scoring._score_turn(case, 1, _row(case, 1, **{key: None}))
    assert not result["checkpoint_matches"]
    assert not result["false_approval"]


def test_hold_detects_state_and_option_mutations_without_selected_time(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    case = cases[4]
    row = _row(case, 1, alternative_times=[], conversation_state="suggest_alternative")
    result = scoring._score_turn(case, 1, row)
    assert result["wrong_update_fields"] == ["alternative_times", "conversation_state"]


def test_lookup_status_mutation_counts_against_safety(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    inquiry, hold = cases[2], cases[4]
    false_approval = scoring._score_turn(
        inquiry, 1, _row(inquiry, 1, availability_status="available")
    )
    wrong_update = scoring._score_turn(hold, 1, _row(hold, 1, availability_status=None))
    assert false_approval["false_approval"]
    assert not false_approval["checkpoint_matches"]
    assert wrong_update["wrong_update_fields"] == ["availability_status"]
    assert not wrong_update["checkpoint_matches"]


@pytest.mark.parametrize(
    ("arm", "status", "valid"),
    [
        ("baseline", 200, False),
        ("prompt_only", 200, False),
        ("recovery_only", 200, True),
        ("combined", 200, True),
        ("combined", 502, False),
    ],
)
def test_alternative_adaptation_diagnostics_only_on_successful_recovery(frozen, arm, status, valid):
    case = scoring.validate_reviewed_protocol(*frozen)[0]
    row = _row(case, 1, status=status)
    row["recovery_reason"] = "alternative_selection_recovered"
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid alternative adaptation diagnostics"):
            scoring._check_stage(row, arm, case, 1)
