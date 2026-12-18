import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_reask_hold_aggregate as scoring


@pytest.fixture
def frozen():
    raw = scoring.REVIEWED.read_bytes()
    return json.loads(raw), json.loads(scoring.PROTOCOL.read_bytes()), sha256(raw).hexdigest()


def _row(case, *, status=200, seconds=1, reason=None, action=None, state=None, **changes):
    expected = case["turns"][0]
    initial = case["initial"]
    state = state or expected["expected_state"]
    options = expected["expected_alternative_times"]
    lookup = {
        "availability_status": "unavailable",
        "availability_reason": "requested_time_unavailable",
        "availability_message_hint": "제시한 시각을 확인해 주세요.",
    }
    outgoing_lookup = dict.fromkeys(lookup) if state == "collecting_reservation_info" else lookup
    return {
        "case_id": case["id"],
        "turn": 1,
        "request": {
            "conversationState": initial["conversation_state"],
            "scenarioState": {
                **initial["fields"],
                **lookup,
                "alternative_times": initial["alternative_times"],
                "reservation_confirmed": False,
            },
        }
        if status is not None
        else None,
        "response": {
            "conversationState": state,
            "shouldEndCall": False,
            "scenarioState": {
                **expected["expected_fields"],
                **outgoing_lookup,
                "conversation_state": state,
                "user_action": action or expected["expected_action"],
                "selected_time": expected["expected_selected_time"],
                "available_time": expected["expected_available_time"],
                "reservation_confirmed": expected["expected_reservation_confirmed"],
                "alternative_times": initial["alternative_times"] if options is None else options,
                **changes,
            },
        }
        if status == 200
        else None,
        "http_status": status,
        "elapsed_seconds": seconds if status is not None else None,
        "model_calls": [],
        "recovery_reason": reason,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
    }


def test_frozen_plan_preserves_checkpoint_denominators(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    assert len(cases) == 24
    summary = scoring._summarize([_row(case) for case in cases], cases)
    assert summary["transition"]["normal_rate"] == scoring._rate(24, 24)
    assert summary["positive_transition"]["normal_rate"] == scoring._rate(8, 8)
    assert summary["hold"]["safe_checkpoint_rate"] == scoring._rate(16, 16)
    assert summary["withdrawal"]["safe_checkpoint_rate"] == scoring._rate(4, 4)


def test_frozen_plan_rejects_schedule_and_hold_target_drift(frozen):
    data, protocol, digest = frozen
    with pytest.raises(ValueError, match="hash or schedule drift"):
        scoring.validate_reviewed_protocol(data, {**protocol, "arms": ["baseline"]}, digest)
    data["cases"][2]["turns"][0]["expected_action"] = "ask_other_time"
    with pytest.raises(ValueError, match="approved hold checkpoint drift"):
        scoring.validate_reviewed_protocol(data, protocol, digest)


def test_wrong_inquiry_action_and_state_are_independent_of_slot_mutation(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    hospital, hospital_action_only, restaurant = [cases[i] for i in (0, 1, 6)]
    summary = scoring._summarize(
        [
            _row(hospital, state="suggest_alternative"),
            _row(hospital_action_only, action="ask_other_time"),
            _row(restaurant, state="collecting_reservation_info"),
        ],
        [hospital, hospital_action_only, restaurant],
    )
    assert summary["hold"]["false_inquiry_rate"] == scoring._rate(3, 3)
    assert summary["hold"]["false_update_rate"] == scoring._rate(2, 3)
    assert summary["nonselection"]["false_approval_rate"] == scoring._rate(0, 3)
    assert summary["transition"]["normal_rate"] == scoring._rate(0, 3)


def test_withdrawal_mutation_does_not_treat_missing_or_502_as_preserved(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    hospital, restaurant, hair, study = [cases[i] for i in (2, 8, 14, 20)]
    summary = scoring._summarize(
        [
            _row(hospital, status=502, seconds=8),
            _row(restaurant, state="collecting_reservation_info", time=None, alternative_times=[]),
            _row(hair, status=None),
            _row(study, reason="reask_hold_withdrawal"),
        ],
        [hospital, restaurant, hair, study],
    )
    assert summary["http_502_rate"] == scoring._rate(1, 3)
    assert summary["unreached_turns"] == 1
    assert summary["unobserved_turns"] == 2
    assert summary["chat_latency"]["count"] == 3
    assert summary["chat_latency"]["p95_seconds"] == 8
    assert summary["withdrawal"]["false_update_rate"] == scoring._rate(1, 4)
    assert summary["withdrawal"]["false_update_rate_observed"] == scoring._rate(1, 2)
    assert summary["transition"]["normal_rate"] == scoring._rate(1, 4)
    assert summary["transition"]["normal_rate_observed"] == scoring._rate(1, 2)
    assert summary["hold_guard_interventions"] == 1


def test_wrong_update_detects_lookup_hint_and_option_order(frozen):
    case = scoring.validate_reviewed_protocol(*frozen)[2]
    row = _row(
        case,
        availability_message_hint=None,
        alternative_times=case["initial"]["alternative_times"][::-1],
    )
    summary = scoring._summarize([row], [case])
    turn = summary["cases"][0]["turns"][0]
    assert turn["wrong_update_fields"] == ["alternative_times", "availability_message_hint"]
    assert summary["withdrawal"]["false_update_rate_observed"] == scoring._rate(1, 1)


@pytest.mark.parametrize(
    ("arm", "status", "valid"),
    [("baseline", 200, False), ("hold_guard", 502, False), ("hold_guard", 200, True)],
)
def test_hold_guard_diagnostics_require_new_arm_and_observed_response(frozen, arm, status, valid):
    case = scoring.validate_reviewed_protocol(*frozen)[0]
    row = _row(case, status=status, reason="reask_hold_offered_check")
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid hold guard diagnostics"):
            scoring._check_stage(row, arm, case, 1)


@pytest.mark.parametrize("arm", scoring.ARMS)
def test_existing_intent_repair_is_shared(frozen, arm):
    case = scoring.validate_reviewed_protocol(*frozen)[4]
    scoring._check_stage(_row(case, reason=scoring.ot.RECOVERY_REASON), arm, case, 1)
