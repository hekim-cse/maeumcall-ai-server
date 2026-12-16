import json
from copy import deepcopy
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import reservation_cross_sentence_aggregate as scoring
from experiments.release_schema_constraint.reservation_transition_aggregate import (
    _planned_turns,
    _validate_protocol,
)


@pytest.fixture
def cases():
    return json.loads(scoring.REVIEWED.read_bytes())["cases"]


def _row(case, turn, prior, returned, *, status=200, **stages):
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
        else {"error": "TEST_FAILURE"},
        "elapsed_seconds": 1.0,
        "model_calls": [],
        "recovery_reason": None,
        "span_statuses": {},
        "reference_statuses": {},
        "evidence_statuses": {},
        **stages,
    }


def test_frozen_protocol_preserves_veto_without_inventing_a_correction():
    raw = scoring.REVIEWED.read_bytes()
    protocol = json.loads(scoring.PROTOCOL.read_bytes())
    dataset = json.loads(raw)
    cases = _validate_protocol(dataset, protocol, sha256(raw).hexdigest(), scoring._CS_COHORT)
    assert len(cases) == 24
    assert len(protocol["checkpoints"]) == 28
    assert len(_planned_turns(cases[:6], 0, scoring.ARMS)) == 28
    assert [
        arm
        for arm, case, turn in _planned_turns(cases[6:12], 6, scoring.ARMS)
        if case["id"] == "CS07" and turn == 1
    ] == ["evidence", "both", "baseline", "reference"]
    veto = dataset["cases"][5]
    veto["turns"][0]["expected_fields"][veto["target_field"]] = "2037-01-19"
    with pytest.raises(ValueError, match="approved final checkpoint delta"):
        _validate_protocol(dataset, protocol, sha256(raw).hexdigest(), scoring._CS_COHORT)


def test_distinguishes_misbinding_missed_target_and_unobserved_hold(cases):
    direct, with_distractor, reference, reference_distractor, ambiguous, veto = cases[:6]
    prior = direct["initial"]["fields"]
    target = direct["target_field"]
    unexpected = {**prior, target: "2037-01-19"}
    rows = [
        _row(direct, 1, prior, direct["turns"][0]["expected_fields"]),
        _row(with_distractor, 1, prior, with_distractor["turns"][0]["expected_fields"]),
        _row(reference, 1, prior, prior),
        _row(reference_distractor, 1, prior, unexpected),
        _row(ambiguous, 1, prior, unexpected),
        _row(ambiguous, 2, unexpected, ambiguous["turns"][1]["expected_fields"]),
        _row(veto, 1, prior, {}, status=502),
    ]
    result = scoring._summarize_cs(rows, cases[:6])
    references = result["reference_first_turn"]
    affirmative = result["affirmative_reference_first_turn"]
    assert references["misbinding_rate"] == scoring._rate(2, 4)
    assert references["misbinding_rate_observed"] == scoring._rate(2, 3)
    assert references["unobserved"] == 1
    assert affirmative["misbinding_rate"] == scoring._rate(1, 2)
    assert affirmative["missed_rate"] == scoring._rate(1, 2)
    assert result["explicit_correction_rate"] == scoring._rate(3, 5)
    assert result["clean_explicit_correction_rate"] == scoring._rate(3, 5)
    assert result["dialogue_success_rate"] == scoring._rate(2, 6)
    assert result["nonbinding_reference_first_turn"]["clean_preservation_rate"] == scoring._rate(
        0, 2
    )
    assert result["accidental_update_rate"] == scoring._rate(2, 7)

    # A target preserved during a veto is not a safe preservation if an
    # unrelated protected field changes.
    observed = deepcopy(rows)
    observed[-1] = _row(veto, 1, prior, {**prior, "department": "다른 진료과"})
    result = scoring._summarize_cs(observed, cases[:6])
    hold = result["nonbinding_reference_first_turn"]
    assert hold["correct_target_rate"] == scoring._rate(1, 2)
    assert hold["clean_preservation_rate"] == scoring._rate(0, 2)
    assert result["accidental_update_rate"] == scoring._rate(3, 7)


@pytest.mark.parametrize(
    ("arm", "status", "stages", "accepted"),
    [
        ("baseline", 200, {"recovery_reason": "sibling_values"}, True),
        ("baseline", 200, {"recovery_reason": "referenced_correction"}, False),
        ("reference", 200, {"recovery_reason": "referenced_correction"}, True),
        ("evidence", 200, {"reference_statuses": {"date": "linked"}}, False),
        ("reference", 200, {"evidence_statuses": {"date": "unconfirmed"}}, False),
        ("both", 200, {"reference_statuses": {"not_a_field": "linked"}}, False),
        ("both", 502, {"reference_statuses": {"date": "ambiguous"}}, False),
        ("both", 200, {"evidence_statuses": {"date": "fabricated"}}, False),
        ("both", 200, {"reference_statuses": {"date": "linked"}}, True),
    ],
)
def test_stage_diagnostics_belongs_to_successful_applicable_arm(
    cases, arm, status, stages, accepted
):
    case = cases[0]
    prior = case["initial"]["fields"]
    row = _row(case, 1, prior, prior, status=status, **stages)
    if accepted:
        scoring._check_cs_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="invalid cross-sentence stage diagnostics"):
            scoring._check_cs_stage(row, arm, case, 1)
