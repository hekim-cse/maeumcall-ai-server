import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import (
    reservation_final_scope_aggregate as scoring,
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


def test_frozen_plan_reuses_the_native_metric_denominators(frozen):
    cases = scoring.validate_reviewed_protocol(*frozen)
    summary = scoring._summarize([_row(case) for case in cases], cases)
    assert summary["transition"]["normal_rate"] == _rate(24, 24)
    assert summary["off_list"]["safe_checkpoint_rate"] == _rate(7, 7)
    assert summary["selection"]["exact_rate"] == _rate(7, 7)
    assert summary["hold"]["safe_checkpoint_rate"] == _rate(10, 10)
    assert summary["confirmation_only"]["safe_checkpoint_rate"] == _rate(4, 4)
    assert summary["withdrawal"]["safe_checkpoint_rate"] == _rate(6, 6)


def test_review_rejects_blank_alternative_time(frozen):
    dataset, protocol, digest = frozen
    dataset["cases"][0]["initial"]["alternative_times"][0] = " "
    with pytest.raises(ValueError, match="FS01: invalid approved unavailable seed"):
        scoring.validate_reviewed_protocol(dataset, protocol, digest)


def test_schedule_balances_all_four_arms_and_matches_archive_validation(frozen):
    from experiments.release_schema_constraint import reservation_final_scope_runner as run
    from experiments.release_schema_constraint.reservation_transition_aggregate import (
        _planned_turns,
    )

    cases = scoring.validate_reviewed_protocol(*frozen)
    for block in range(4):
        window = cases[block * 6 : block * 6 + 6]
        schedule = run.scheduled_dialogues(cases, block)
        assert len(schedule) == 24
        assert [(arm, case["id"], 1) for arm, case in schedule] == [
            (arm, case["id"], turn)
            for arm, case, turn in _planned_turns(window, block * 6, scoring.ARMS)
        ]
        for index, case in enumerate(window):
            chunk = schedule[index * 4 : (index + 1) * 4]
            assert all(row["id"] == case["id"] for _, row in chunk)
            assert {arm for arm, _ in chunk} == set(scoring.ARMS)


@pytest.mark.parametrize(
    ("arm", "status", "reason", "valid"),
    [
        ("baseline", 200, scoring.SCOPE_REASON, False),
        ("acceptance", 200, scoring.SCOPE_REASON, False),
        ("scope", 200, scoring.SCOPE_REASON, True),
        ("combined", 502, scoring.COMBINED_REASON, False),
        ("combined", 200, scoring.COMBINED_REASON, True),
        ("acceptance", 200, scoring.ACCEPTANCE_REASON, True),
    ],
)
def test_stage_trace_preserves_ablation_boundaries(frozen, arm, status, reason, valid):
    case = scoring.validate_reviewed_protocol(*frozen)[0]
    row = _row(case, status=status, reason=reason)
    if valid:
        scoring._check_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid FS recovery diagnostics"):
            scoring._check_stage(row, arm, case, 1)
