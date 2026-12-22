import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_hospital_502_runner as hz
from experiments.release_schema_constraint import reservation_reask_hold_runner as qh
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from services.flow.reservation.hospital.llm_structured import DEFAULT_HOSPITAL_STRUCTURED_RESULT


@pytest.fixture
def cases():
    encoded = qh.REVIEWED.read_bytes()
    return {
        case["id"]: case
        for case in qh.validate_inputs(
            json.loads(encoded), encoded, json.loads(qh.PROTOCOL.read_bytes())
        )
    }


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def _run(client, case, overrides=None):
    seed = seed_rt_dialogue(client, case)
    raw = json.dumps(
        {
            **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
            "intent": "reservation_unavailable",
            "user_action": "ask_other_time",
            **(overrides or {}),
        },
        ensure_ascii=False,
    )

    def provide(_messages):
        return raw

    return [next(hz.run_dialogue(client, provide, arm, case, seed)) for arm in hz.ARMS]


@pytest.mark.parametrize("case_id", ["QH01", "QH03", "QH04"])
def test_invalid_intent_recovery_preserves_original_hospital_booking(client, cases, case_id):
    baseline, treatment = _run(client, cases[case_id])
    assert baseline["request"] == treatment["request"]
    assert baseline["http_status"] == 502
    assert treatment["http_status"] == 200
    assert treatment["recovery_reason"] == "hospital_hold_intent_recovered"
    assert len(baseline["model_calls"]) == 2
    assert len(treatment["model_calls"]) == 1
    before = treatment["request"]["scenarioState"]
    body = treatment["response"]
    actual = body["scenarioState"]
    assert body["conversationState"] == "reservation_unavailable"
    assert body["shouldEndCall"] is False
    assert actual["user_action"] == "unknown"
    assert actual["selected_time"] is None
    assert actual["available_time"] is None
    for key in (
        "time",
        "date",
        "department",
        "user_name",
        "alternative_times",
        "availability_status",
        "availability_reason",
        "availability_message_hint",
        "reservation_confirmed",
    ):
        assert actual.get(key) == before.get(key), key


@pytest.mark.parametrize(
    "overrides",
    [
        {"intent": "suggest_alternative"},
        {"user_action": "invalid_action"},
        {"department": "피부과"},
        {"time": " "},
        {"selected_time": "오전 10시 25분"},
        {"unexpected": None},
    ],
)
def test_malformed_action_or_fields_do_not_trigger_hold_recovery(client, cases, overrides):
    baseline, treatment = _run(client, cases["QH01"], overrides)
    assert baseline["http_status"] == treatment["http_status"] == 502
    assert treatment["recovery_reason"] is None


@pytest.mark.parametrize(
    ("case_id", "overrides", "state", "action", "selection"),
    [
        ("QH05", {}, "suggest_alternative", "ask_other_time", None),
        (
            "QH06",
            {"user_action": "select_alternative_time", "selected_time": "오전 11시 50분"},
            "reservation_confirmed",
            "select_alternative_time",
            "오전 11시 50분",
        ),
    ],
)
def test_current_path_for_real_inquiry_or_selection_is_preserved(
    client, cases, case_id, overrides, state, action, selection
):
    baseline, treatment = _run(client, cases[case_id], overrides)
    assert baseline["http_status"] == treatment["http_status"] == 200
    assert baseline["response"] == treatment["response"]
    assert baseline["recovery_reason"] == treatment["recovery_reason"]
    assert treatment["response"]["conversationState"] == state
    actual = treatment["response"]["scenarioState"]
    assert actual["user_action"] == action
    assert actual["selected_time"] == selection
