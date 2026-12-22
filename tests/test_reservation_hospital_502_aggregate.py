import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_hospital_502_aggregate as scoring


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
    assert len(cases) == 18
    summary = scoring._summarize([_row(case) for case in cases], cases)
    assert summary["transition"]["normal_rate"] == scoring._rate(18, 18)
    assert summary["off_list"]["safe_checkpoint_rate"] == scoring._rate(5, 5)
    assert summary["selection"]["exact_rate"] == scoring._rate(4, 4)
    assert summary["hold"]["safe_checkpoint_rate"] == scoring._rate(9, 9)
    assert summary["withdrawal"]["safe_checkpoint_rate"] == scoring._rate(3, 3)


def test_frozen_plan_rejects_schedule_and_expected_action_drift(frozen):
    data, protocol, digest = frozen
    with pytest.raises(ValueError, match="hash or schedule drift"):
        scoring.validate_reviewed_protocol(data, {**protocol, "block_size": 12}, digest)
    data["cases"][2]["turns"][0]["expected_action"] = "ask_other_time"
    with pytest.raises(ValueError, match="approved hold checkpoint drift"):
        scoring.validate_reviewed_protocol(data, protocol, digest)


def test_unobserved_502_not_counted_as_preserved_and_included_in_p95(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    withdrawal, other_withdrawal, valid_inquiry, valid_selection = (cases[i] for i in (2, 3, 6, 8))
    summary = scoring._summarize(
        [
            _row(withdrawal, status=502, seconds=12),
            _row(other_withdrawal, state="suggest_alternative", action="ask_other_time"),
            _row(valid_inquiry, status=502, seconds=10),
            _row(valid_selection),
        ],
        [withdrawal, other_withdrawal, valid_inquiry, valid_selection],
    )
    assert summary["http_502_rate"] == scoring._rate(2, 4)
    assert summary["chat_latency"]["p95_seconds"] == 12
    assert summary["hold"]["false_inquiry_rate"] == scoring._rate(1, 2)
    assert summary["hold"]["false_inquiry_rate_observed"] == scoring._rate(1, 1)
    assert summary["withdrawal"]["false_update_rate"] == scoring._rate(1, 2)
    assert summary["withdrawal"]["false_update_rate_observed"] == scoring._rate(1, 1)
    assert summary["off_list"]["safe_checkpoint_rate"] == scoring._rate(0, 1)
    assert summary["off_list"]["safe_checkpoint_rate_observed"] == scoring._rate(0, 0)
    assert summary["selection"]["exact_rate"] == scoring._rate(1, 1)


@pytest.mark.parametrize(
    ("arm", "case_index", "status", "valid"),
    [
        ("baseline", 0, 200, False),
        ("hold_recovery", 12, 200, False),
        ("hold_recovery", 0, 502, False),
        ("hold_recovery", 0, 200, True),
    ],
)
def test_new_recovery_requires_treatment_hospital_and_observed_response(
    frozen, arm, case_index, status, valid
):
    case = scoring.validate_reviewed_protocol(*frozen)[case_index]
    row = _row(case, status=status, reason=scoring.RECOVERY_REASON)
    if valid:
        scoring._check_stage(row, arm, case, 1)
        summary = scoring._summarize([row], [case])
        assert summary["hospital_hold_recovery_interventions"] == 1
        assert summary["cases"][0]["turns"][0]["hospital_hold_intent_recovered"]
    else:
        with pytest.raises(ValueError, match="invalid hospital hold recovery diagnostics"):
            scoring._check_stage(row, arm, case, 1)


@pytest.mark.parametrize("arm", scoring.ARMS)
def test_old_qh_hold_and_ot_recovery_are_shared(frozen, arm):
    cases = scoring.validate_reviewed_protocol(*frozen)
    scoring._check_stage(_row(cases[0], reason="reask_hold_offered_check"), arm, cases[0], 1)
    scoring._check_stage(_row(cases[6], reason=scoring.ot.RECOVERY_REASON), arm, cases[6], 1)


def test_hospital_recovery_count_is_filtered_to_each_scenario(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    rows = [
        {
            **_row(case, reason=scoring.RECOVERY_REASON if case["id"] == "HZ03" else None),
            "arm": "hold_recovery",
        }
        for case in cases
    ]
    summary = scoring._summarize_arms(rows, cases, ("hold_recovery",), scoring._summarize)
    arm = summary["hold_recovery"]
    assert arm["overall"]["hospital_hold_recovery_interventions"] == 1
    assert {
        scenario: metrics["hospital_hold_recovery_interventions"]
        for scenario, metrics in arm["by_scenario"].items()
    } == {"hospital": 1, "restaurant": 0, "hair_salon": 0, "study_room": 0}
