"""Check RQ recovery and retry exhaustion through the real chat route."""

import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_inquiry_recovery_runner as rq
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from services.flow.reservation.hospital.llm_structured import DEFAULT_HOSPITAL_STRUCTURED_RESULT


def _run(raw):
    encoded = rq.REVIEWED.read_bytes()
    cases = rq.validate_inputs(json.loads(encoded), encoded, json.loads(rq.PROTOCOL.read_bytes()))
    case = next(case for case in cases if case["id"] == "RQ03")

    def provide(_messages):
        return raw

    with TestClient(main.app, raise_server_exceptions=False) as client:
        seed = seed_rt_dialogue(client, case)
        (row,) = rq.run_dialogue(client, provide, "combined", case, seed)
    return row


def _response(**overrides):
    return json.dumps(
        {
            **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
            "intent": "reservation_unavailable",
            "user_action": "ask_other_time",
            **overrides,
        }
    )


def test_reference_inquiry_reaches_recovery_before_retry():
    row = _run(_response())
    assert len(row["model_calls"]) == 1
    assert row["http_status"] == 200
    assert row["recovery_reason"] == "rq_inquiry_evidence"
    assert row["response"]["conversationState"] == "suggest_alternative"
    state = row["response"]["scenarioState"]
    assert state["user_action"] == "ask_other_time"
    assert state["selected_time"] is None
    assert state["time"] == row["request"]["scenarioState"]["time"]


@pytest.mark.parametrize(
    "raw",
    [
        _response(user_action="invalid_action"),
        _response(unknown_field="unexpected"),
        _response(user_action=" "),
        " ",
    ],
)
def test_invalid_completions_exhaust_native_retries_without_recovery(raw):
    row = _run(raw)
    assert len(row["model_calls"]) == 2
    assert row["http_status"] == 502
    assert row["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
    assert "scenarioState" not in row["response"]
    assert row["recovery_reason"] is None
