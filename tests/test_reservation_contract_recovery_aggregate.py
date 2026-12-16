import json
from copy import deepcopy
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_contract_recovery_aggregate as scoring
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    _planned_turns,
    _validate_protocol,
)


@pytest.fixture
def reviewed_cases():
    return scoring.REVIEWED.read_bytes()


def _row(case, turn, *, prior, returned, status=200, recovery=None, span=None):
    state = case["initial"]["conversation_state"]
    return {
        "case_id": case["id"],
        "turn": turn,
        "http_status": status,
        "request": {"conversationState": state, "scenarioState": prior},
        "response": {
            "scenarioState": {**returned, "conversation_state": state},
            "conversationState": state,
            "shouldEndCall": False,
        }
        if status == 200
        else {"error": "test validation failure"},
        "elapsed_seconds": 1.0,
        "model_calls": [],
        "recovery_reason": recovery,
        "span_statuses": span or {},
    }


def test_xr_protocol_has_twenty_turns_and_rotated_arms(reviewed_cases):
    protocol = json.loads(scoring.PROTOCOL.read_bytes())
    dataset = json.loads(reviewed_cases)
    cases = _validate_protocol(
        dataset, protocol, sha256(reviewed_cases).hexdigest(), scoring._XR_COHORT
    )
    planned = _planned_turns(cases[:4], 0, scoring.ARMS)
    assert len(planned) == 20
    assert len(protocol["checkpoints"]) == 20
    assert [arm for arm, case, turn in planned if case["id"] == "XR02" and turn == 1] == [
        "recovery",
        "span",
        "both",
        "current",
    ]


def test_counts_span_pair_outcomes_and_holds_without_hiding_failed_turn(reviewed_cases):
    explicit, tentative, whole, short = json.loads(reviewed_cases)["cases"][:4]
    initial = explicit["initial"]["fields"]
    prior_name = initial["user_name"]
    whole_name = whole["turns"][0]["expected_fields"]["user_name"]
    short_name = short["turns"][0]["expected_fields"]["user_name"]
    rows = [
        _row(
            explicit,
            1,
            prior=initial,
            returned={**initial, "user_name": whole_name},
            recovery="unsupported_correction",
        ),
        _row(tentative, 1, prior=initial, returned={**initial, "user_name": prior_name}),
        _row(tentative, 2, prior=initial, returned={}, status=502),
        _row(whole, 1, prior=initial, returned={**initial, "user_name": short_name}),
        _row(
            short,
            1,
            prior=initial,
            returned={**initial, "user_name": short_name},
            span={"user_name": "boundary_repair"},
        ),
    ]
    result = scoring._summarize_xr(rows, [explicit, tentative, whole, short])
    assert result["span_selection"]["whole_span"]["correct_rate"] == scoring._rate(0, 1)
    assert result["span_selection"]["whole_span"]["other_contrast_value"] == 1
    assert result["span_selection"]["short_span"]["correct_rate"] == scoring._rate(1, 1)
    assert result["tentative_hold_rate"] == scoring._rate(1, 1)
    assert result["http_502_rate"] == scoring._rate(1, 5)
    assert result["explicit_correction_rate"] == scoring._rate(2, 4)
    assert result["dialogue_success_rate"] == scoring._rate(2, 4)
    assert result["recovery_reasons"] == {"unsupported_correction": 1}
    assert result["span_statuses"] == {"boundary_repair": 1}

    draft = deepcopy(rows)
    draft[3].update(http_status=502, response={"error": "test failure"})
    whole_outcome = scoring._summarize_xr(draft, [explicit, tentative, whole, short])[
        "span_selection"
    ]["whole_span"]
    assert whole_outcome["correct_rate"] == scoring._rate(0, 1)
    assert whole_outcome["correct_rate_observed"] == scoring._rate(0, 0)
    assert whole_outcome["unobserved"] == 1


@pytest.mark.parametrize(
    ("arm", "status", "recovery", "span"),
    [
        ("current", 200, "sibling_values", {}),
        ("span", 200, "unknown_with_values", {}),
        ("both", 502, "unsupported_correction", {}),
        ("both", 200, "fabricated", {}),
        ("both", 200, None, {"irrelevant": "boundary_repair"}),
        ("recovery", 200, None, {"user_name": "boundary_repair"}),
        ("both", 200, None, {"user_name": "unconfirmed_span"}),
        ("both", 502, None, {"user_name": "boundary_repair"}),
    ],
)
def test_rejects_inapplicable_policy_diagnostics(reviewed_cases, arm, status, recovery, span):
    case = json.loads(reviewed_cases)["cases"][0]
    fields = case["initial"]["fields"]
    row = _row(case, 1, prior=fields, returned=fields, status=status, recovery=recovery, span=span)
    with pytest.raises(ValueError, match="invalid recovery or span diagnostics"):
        scoring._check_xr_stage(row, arm, case, 1)
