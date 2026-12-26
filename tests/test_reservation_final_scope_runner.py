"""Exercise the additional FS recovery through the native chat route."""

import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_final_scope_runner as fs
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from experiments.release_schema_constraint.schema import _FLAT


@pytest.fixture(scope="module")
def cases():
    encoded = fs.REVIEWED.read_bytes()
    inputs = fs.validate_inputs(json.loads(encoded), encoded, json.loads(fs.PROTOCOL.read_bytes()))
    return {case["id"]: case for case in inputs}


def _run(case, arm, raw):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        seed = seed_rt_dialogue(client, case)
        (row,) = fs.run_dialogue(client, lambda _: raw, arm, case, seed)
    return row


@pytest.mark.parametrize(
    ("case_id", "arm", "expected_action", "expected_slot"),
    [
        ("FS01", "acceptance", "select_alternative_time", "오후 6시 45분"),
        ("FS01", "combined", "select_alternative_time", "오후 6시 45분"),
        ("FS02", "scope", "unknown", None),
        ("FS02", "combined", "unknown", None),
    ],
)
def test_same_slot_is_confirmed_only_with_an_explicit_booking(
    cases, case_id, arm, expected_action, expected_slot
):
    raw = json.dumps(
        {
            **_FLAT["restaurant_extraction"].defaults,
            "intent": "reservation",
            "user_action": "confirm",
            "time": "오후 6시 45분",
            "party_size": "3명",
        }
    )
    row = _run(cases[case_id], arm, raw)
    assert row["http_status"] == 200
    result = row["response"]["scenarioState"]
    assert result["user_action"] == expected_action
    assert result["selected_time"] == expected_slot
    if expected_slot is None:
        assert row["response"]["conversationState"] == "reservation_unavailable"
        assert result["alternative_times"] == row["request"]["scenarioState"]["alternative_times"]


@pytest.mark.parametrize(
    "overrides", [{"user_action": "invalid"}, {"other": "unexpected"}, {"user_action": " "}]
)
def test_invalid_outputs_exhaust_native_retries(cases, overrides):
    raw = json.dumps(
        {
            **_FLAT["restaurant_extraction"].defaults,
            "intent": "reservation",
            "user_action": "confirm",
            "time": "오후 6시 45분",
            **overrides,
        }
    )
    row = _run(cases["FS01"], "combined", raw)
    assert len(row["model_calls"]) == 2
    assert row["http_status"] == 502
    assert row["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
    assert row["recovery_reason"] is None
