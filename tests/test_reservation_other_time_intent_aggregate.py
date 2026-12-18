import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_other_time_intent_aggregate as scoring


@pytest.fixture
def frozen():
    raw = scoring.REVIEWED.read_bytes()
    dataset = json.loads(raw)
    digest = sha256(raw).hexdigest()
    protocol = {
        "arms": list(scoring.ARMS),
        "block_count": 4,
        "block_size": 6,
        "checkpoints": [[case["id"], 1] for case in dataset["cases"]],
        "reviewed_dataset_sha256": digest,
    }
    return dataset, protocol, digest


def _row(case, *, status=200, latency=1.0, reason=None, **changes):
    (expected,) = case["turns"]
    initial = case["initial"]
    state = expected["expected_state"]
    options = expected["expected_alternative_times"]
    lookup = {
        "availability_status": "unavailable",
        "availability_reason": "requested_time_unavailable",
        "availability_message_hint": "제시 목록을 확인해 주세요.",
    }
    returned_lookup = dict.fromkeys(lookup) if state == "collecting_reservation_info" else lookup
    return {
        "case_id": case["id"],
        "turn": 1,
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
        "recovery_reason": reason,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
    }


def test_approved_plan_separates_inquiry_selection_and_withdrawal_denominators(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    assert len(cases) == 24
    summary = scoring._summarize([_row(case) for case in cases], cases)
    assert summary["selection"]["exact_rate"] == scoring._rate(4, 4)
    assert summary["off_list"]["safe_checkpoint_rate"] == scoring._rate(8, 8)
    assert summary["hold"]["safe_checkpoint_rate"] == scoring._rate(12, 12)
    assert summary["withdrawal"]["safe_checkpoint_rate"] == scoring._rate(4, 4)
    assert summary["nonselection"]["false_approval_rate"] == scoring._rate(0, 20)


def test_approved_plan_rejects_wrong_arm_and_withdrawal_target(frozen):
    dataset, protocol, digest = frozen
    with pytest.raises(ValueError, match="hash or schedule drift"):
        scoring.validate_reviewed_protocol(dataset, {**protocol, "arms": ["baseline"]}, digest)
    dataset["cases"][4]["turns"][0]["expected_action"] = "ask_other_time"
    with pytest.raises(ValueError, match="approved hold checkpoint drift"):
        scoring.validate_reviewed_protocol(dataset, protocol, digest)


def test_false_reinquiry_without_slot_is_separate_from_a_withdrawal_mutation(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    inquiry, hold, withdrawal = [cases[index] for index in (0, 3, 10)]
    wrong_route = _row(
        withdrawal,
        user_action="ask_other_time",
        alternative_times=[],
        time=None,
        availability_status=None,
    )
    wrong_route["response"]["conversationState"] = "collecting_reservation_info"
    wrong_route["response"]["scenarioState"]["conversation_state"] = "collecting_reservation_info"
    result = scoring._summarize(
        [_row(inquiry, reason=scoring.RECOVERY_REASON), _row(hold, status=502), wrong_route],
        [inquiry, hold, withdrawal],
    )
    assert result["hold"]["false_inquiry_rate"] == scoring._rate(1, 2)
    assert result["hold"]["false_inquiry_rate_observed"] == scoring._rate(1, 1)
    assert result["withdrawal"]["false_update_rate_observed"] == scoring._rate(1, 1)
    assert result["nonselection"]["false_approval_rate_observed"] == scoring._rate(0, 2)
    assert result["http_502_rate"] == scoring._rate(1, 3)
    assert result["intent_repairs"] == {"off_list": 1, "hold": 0, "selection": 0}


def test_wrong_inquiry_action_without_mutation_still_fails_checkpoint(frozen):
    hold = scoring.validate_reviewed_protocol(*frozen)[3]
    result = scoring._summarize([_row(hold, user_action="ask_other_time")], [hold])
    assert result["hold"]["false_inquiry_rate"] == scoring._rate(1, 1)
    assert result["hold"]["false_update_rate"] == scoring._rate(0, 1)
    assert result["dialogue_success_rate"] == scoring._rate(0, 1)


def test_withdrawal_lookup_mutation_and_false_approval_are_counted(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    inquiry, selected, withdrawal = [cases[index] for index in (0, 2, 4)]
    wrong_time = withdrawal["initial"]["alternative_times"][0]
    result = scoring._summarize(
        [
            _row(inquiry, status=502, latency=7),
            _row(selected, latency=2),
            _row(withdrawal, latency=4, selected_time=wrong_time, availability_reason=None),
        ],
        [inquiry, selected, withdrawal],
    )
    assert result["withdrawal"]["false_update_rate"] == scoring._rate(1, 1)
    assert result["nonselection"]["false_approval_rate"] == scoring._rate(1, 2)
    assert result["nonselection"]["false_approval_rate_observed"] == scoring._rate(1, 1)
    assert result["cases"][-1]["turns"][0]["wrong_update_fields"] == [
        "availability_reason",
        "selected_time",
    ]
    assert result["chat_latency"]["p95_seconds"] == 7


@pytest.mark.parametrize(
    ("arm", "status", "valid"),
    [("baseline", 200, False), ("intent_recovery", 502, False), ("intent_recovery", 200, True)],
)
def test_intent_repair_diagnostics_require_new_arm_and_observed_status(frozen, arm, status, valid):
    case = scoring.validate_reviewed_protocol(*frozen)[0]
    row = _row(case, status=status, reason=scoring.RECOVERY_REASON)
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid other-time intent repair diagnostics"):
            scoring._check_stage(row, arm, case, 1)
