import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_other_time_intent_runner as run
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue


@pytest.fixture
def cases():
    raw = run.REVIEWED.read_bytes()
    return run.validate_inputs(json.loads(raw), raw, json.loads(run.PROTOCOL.read_bytes()))


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def _other_time_output(case, **overrides):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "intent": "reservation_unavailable",
            "user_action": "ask_other_time",
            "selected_time": None,
            **overrides,
        },
        ensure_ascii=False,
    )


def test_every_arm_and_case_is_scheduled_without_answer_keys(cases):
    planned = [
        (arm, case["id"], len(case["user_messages"]))
        for block in range(4)
        for arm, case in run.scheduled_dialogues(cases, block)
    ]
    assert len(planned) == len(set(planned)) == 48
    assert {length for _, _, length in planned} == {1}
    assert all(
        set(case) == {"id", "scenario", "seed_utterance", "initial", "user_messages"}
        for case in cases
    )


@pytest.mark.parametrize("arm", run.ARMS)
@pytest.mark.parametrize("index", [0, 6, 12, 18])
def test_repairs_only_the_state_name_intent_for_grounded_other_time(client, cases, arm, index):
    case = cases[index]
    seed = seed_rt_dialogue(client, case)
    output = _other_time_output(case)
    row = next(run.run_dialogue(client, lambda _: output, arm, case, seed))

    if arm == "baseline":
        assert row["http_status"] == 502
        assert row["recovery_reason"] is None
        assert len(row["model_calls"]) == 2
        return

    body = row["response"]
    state = body["scenarioState"]
    assert row["http_status"] == 200
    assert row["recovery_reason"] == "other_time_intent_recovered"
    assert len(row["model_calls"]) == 1
    assert body["conversationState"] == (
        "suggest_alternative" if index == 0 else "collecting_reservation_info"
    )
    assert state["selected_time"] is None
    assert not state["reservation_confirmed"]


@pytest.mark.parametrize("index", [3, 4, 5, 10, 16, 22])
def test_unrelated_time_or_withdrawal_cannot_trigger_repair(client, cases, index):
    case = cases[index]
    seed = seed_rt_dialogue(client, case)
    output = _other_time_output(case)
    row = next(run.run_dialogue(client, lambda _: output, "intent_recovery", case, seed))
    assert row["http_status"] == 502
    assert row["recovery_reason"] is None
    assert len(row["model_calls"]) == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"selected_time": "오전 9시 25분"},
        {"user_action": "bogus"},
        {"unsupported_field": "값"},
        {"intent": "cancellation"},
        {"time": "오전 11시 55분"},
    ],
)
def test_invalid_output_beyond_the_intent_field_stays_invalid(client, cases, fields):
    case = cases[0]
    seed = seed_rt_dialogue(client, case)
    output = _other_time_output(case, **fields)
    row = next(run.run_dialogue(client, lambda _: output, "intent_recovery", case, seed))
    assert row["http_status"] == 502
    assert row["recovery_reason"] is None
    assert len(row["model_calls"]) == 2
