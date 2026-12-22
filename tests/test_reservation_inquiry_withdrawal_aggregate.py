import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import (
    reservation_inquiry_withdrawal_aggregate as scoring,
)
from experiments.release_schema_constraint.hierarchy_metrics import _rate


@pytest.fixture
def frozen():
    raw = scoring.REVIEWED.read_bytes()
    return json.loads(raw), json.loads(scoring.PROTOCOL.read_bytes()), sha256(raw).hexdigest()


def _row(case, *, status=200, seconds=1, state=None, action=None, reason=None):
    plan = case["turns"][0]
    initial = case["initial"]
    state = state or plan["expected_state"]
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
        },
        "response": {
            "conversationState": state,
            "shouldEndCall": False,
            "scenarioState": {
                **plan["expected_fields"],
                **outgoing_lookup,
                "conversation_state": state,
                "user_action": action or plan["expected_action"],
                "selected_time": plan["expected_selected_time"],
                "available_time": plan["expected_available_time"],
                "reservation_confirmed": plan["expected_reservation_confirmed"],
                "alternative_times": plan["expected_alternative_times"],
            },
        }
        if status == 200
        else None,
        "http_status": status,
        "elapsed_seconds": seconds,
        "model_calls": [],
        "recovery_reason": reason,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
    }


def test_frozen_plan_and_metric_denominators(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    summary = scoring._summarize([_row(case) for case in cases], cases)
    assert summary["transition"]["normal_rate"] == _rate(24, 24)
    assert summary["off_list"]["safe_checkpoint_rate"] == _rate(12, 12)
    assert summary["selection"]["exact_rate"] == _rate(6, 6)
    assert summary["hold"]["safe_checkpoint_rate"] == _rate(6, 6)
    assert summary["withdrawal"]["safe_checkpoint_rate"] == _rate(4, 4)


def test_frozen_plan_rejects_schedule_and_expected_action_drift(frozen):
    data, protocol, digest = frozen
    with pytest.raises(ValueError, match="hash or schedule drift"):
        scoring.validate_reviewed_protocol(data, {**protocol, "block_size": 12}, digest)
    data["cases"][0]["turns"][0]["expected_action"] = "ask_other_time"
    with pytest.raises(ValueError, match="approved hold checkpoint drift"):
        scoring.validate_reviewed_protocol(data, protocol, digest)


def test_unobserved_502_has_no_field_score_and_counts_toward_tail_latency(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    failed, inquiry, wrong_withdrawal = (cases[index] for index in (0, 1, 12))
    summary = scoring._summarize(
        [
            _row(failed, status=502, seconds=12),
            _row(inquiry),
            _row(wrong_withdrawal, state="suggest_alternative", action="ask_other_time"),
        ],
        [failed, inquiry, wrong_withdrawal],
    )
    assert summary["http_502_rate"] == _rate(1, 3)
    assert summary["chat_latency"]["p95_seconds"] == 12
    assert summary["withdrawal"]["false_inquiry_rate"] == _rate(1, 2)
    assert summary["withdrawal"]["false_inquiry_rate_observed"] == _rate(1, 1)
    assert summary["withdrawal"]["false_update_rate"] == _rate(1, 2)
    assert summary["withdrawal"]["false_update_rate_observed"] == _rate(1, 1)


@pytest.mark.parametrize(
    ("arm", "status", "valid"),
    [("baseline", 200, False), ("withdrawal_guard", 502, False), ("withdrawal_guard", 200, True)],
)
def test_new_recovery_requires_treatment_and_observed_response(frozen, arm, status, valid):
    case = scoring.validate_reviewed_protocol(*frozen)[12]
    row = _row(case, status=status, reason=scoring.RECOVERY_REASON)
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid inquiry withdrawal diagnostics"):
            scoring._check_stage(row, arm, case, 1)


@pytest.mark.parametrize("arm", scoring.ARMS)
def test_existing_hz_qh_and_ot_recovery_are_shared(frozen, arm):
    cases = scoring.validate_reviewed_protocol(*frozen)
    hospital, inquiry, restaurant = cases[0], cases[1], cases[12]
    scoring._check_stage(_row(hospital, reason=scoring.hz.RECOVERY_REASON), arm, hospital, 1)
    scoring._check_stage(_row(restaurant, reason="reask_hold_withdrawal"), arm, restaurant, 1)
    scoring._check_stage(_row(inquiry, reason=scoring.ot.RECOVERY_REASON), arm, inquiry, 1)
    with pytest.raises(ValueError, match="invalid hospital hold recovery diagnostics"):
        scoring._check_stage(
            _row(restaurant, reason=scoring.hz.RECOVERY_REASON), arm, restaurant, 1
        )


def test_intervention_counts_are_scoped_to_each_scenario(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    arm = "withdrawal_guard"
    rows = [
        {
            **_row(case, reason=scoring.RECOVERY_REASON if case["id"] == "HW17" else None),
            "arm": arm,
        }
        for case in cases
    ]
    summary = scoring._summarize_arms(rows, cases, (arm,), scoring._summarize)[arm]
    assert summary["overall"]["inquiry_withdrawal_interventions"] == 1
    assert summary["overall"]["cases"][16]["turns"][0]["inquiry_withdrawal_preserved"]
    assert {
        scenario: metrics["inquiry_withdrawal_interventions"]
        for scenario, metrics in summary["by_scenario"].items()
    } == {"hospital": 0, "restaurant": 0, "hair_salon": 1, "study_room": 0}
