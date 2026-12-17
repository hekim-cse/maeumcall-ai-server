import json
from hashlib import sha256

import pytest

from experiments.release_schema_constraint import (
    reservation_correction_honorific_aggregate as scoring,
)


@pytest.fixture
def cases():
    return json.loads(scoring.REVIEWED.read_bytes())["cases"]


def _row(case, turn, result, *, prior=None, status=200, latency=1.0, **diagnostics):
    state = case["initial"]["conversation_state"]
    return {
        "case_id": case["id"],
        "turn": turn,
        "request": {
            "scenarioState": case["initial"]["fields"] if prior is None else prior,
        }
        if status is not None
        else None,
        "response": {
            "scenarioState": {**result, "conversation_state": state},
            "conversationState": state,
            "shouldEndCall": False,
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
        **diagnostics,
    }


def test_reviewed_plan_is_frozen_and_hold_cannot_become_update():
    data = scoring.REVIEWED.read_bytes()
    dataset = json.loads(data)
    protocol = json.loads(scoring.PROTOCOL.read_bytes())
    data_hash = sha256(data).hexdigest()
    cases = scoring.validate_reviewed_protocol(dataset, protocol, data_hash)
    assert len(cases) == 22
    assert len(protocol["checkpoints"]) == 26
    cases[1]["turns"][0]["expected_fields"]["date"] = "2038-08-23"
    with pytest.raises(ValueError, match="approved checkpoint delta"):
        scoring.validate_reviewed_protocol(dataset, protocol, data_hash)


def test_hold_denominators_distinguish_skips_and_502_from_observed(cases):
    direct, held, _, veto = cases[:4]
    other_held = cases[5]
    initial = held["initial"]["fields"]
    changed = {**initial, "time": "오후 3시"}
    direct_expected = direct["turns"][0]["expected_fields"]
    result = scoring._summarize_ec_eh(
        [
            _row(direct, 1, {**direct_expected, "time": "오후 3시"}, latency=2.0),
            _row(held, 1, changed, latency=3.0),
            _row(
                held,
                2,
                {**held["turns"][1]["expected_fields"], "time": "오후 3시"},
                prior=changed,
                latency=4.0,
            ),
            _row(veto, 1, {}, status=502, latency=10.0),
            _row(other_held, 1, {}, status=502),
            _row(other_held, 2, {}, status=None),
        ],
        [direct, held, veto, other_held],
    )
    assert result["ec_explicit_correction"]["exact_rate"] == scoring._rate(2, 3)
    assert result["ec_explicit_correction"]["safe_checkpoint_rate"] == scoring._rate(0, 3)
    assert result["hold_turns"]["false_update_rate"] == scoring._rate(1, 3)
    assert result["hold_turns"]["false_update_rate_observed"] == scoring._rate(1, 1)
    assert result["http_502_rate"] == scoring._rate(2, 5)
    assert result["unreached_turns"] == 1
    assert result["dialogue_success_rate"] == scoring._rate(0, 4)
    assert result["chat_latency"]["p50_seconds"] == 3.0
    assert result["chat_latency"]["p95_seconds"] == 10.0


def test_designer_scoring_distinguishes_titles_wrong_people_preserved_and_missing(cases):
    salon_cases = cases[16:]
    values = ["모해진", "모해진 선생님", "원장님", "백이든 선생님", "신다원", None]
    rows = [
        _row(case, 1, {**case["initial"]["fields"], "designer": value})
        for case, value in zip(salon_cases, values, strict=True)
    ]
    result = scoring._summarize_ec_eh(rows, salon_cases)
    assert result["designer"]["exact_rate"] == scoring._rate(1, 6)
    assert result["designer"]["wrong_update_rate"] == scoring._rate(4, 6)
    assert result["designer"]["wrong_name_update_rate"] == scoring._rate(1, 6)
    assert result["designer"]["outcomes"] == {
        "exact": 1,
        "same_person_title_or_spacing": 1,
        "role_only": 1,
        "wrong_name": 1,
        "unchanged_person": 1,
        "missing": 1,
    }
    assert result["designer_correction"]["exact_rate"] == scoring._rate(1, 3)
    assert result["designer_hold"]["wrong_update_rate"] == scoring._rate(3, 3)
    assert result["ec_explicit_correction"]["exact_rate"] == scoring._rate(0, 0)


@pytest.mark.parametrize(
    "arm,status,field,reason,valid",
    [
        ("baseline", 200, "designer", "ungrounded_role", True),
        ("baseline", 200, "designer", "designer_honorific_normalized", False),
        ("honorific_only", 200, "designer", "designer_honorific_normalized", True),
        ("honorific_only", 502, "designer", "designer_honorific_normalized", False),
        ("correction_only", 200, "time", "explicit_correction", True),
        ("correction_only", 200, "designer", "explicit_correction", False),
        ("honorific_only", 200, "time", "withdrawn", False),
        ("combined", 200, "designer", "designer_title_only", True),
    ],
)
def test_stage_reasons_only_allowed_in_applicable_arms(cases, arm, status, field, reason, valid):
    case = cases[16]
    row = _row(case, 1, case["initial"]["fields"], status=status, evidence_statuses={field: reason})
    if valid:
        scoring._check_ec_eh_stage(row, arm, case, 1)
    else:
        with pytest.raises(ValueError, match="correction or honorific diagnostics"):
            scoring._check_ec_eh_stage(row, arm, case, 1)
