import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_reask_hold_runner as run
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue


@pytest.fixture
def cases():
    raw = run.REVIEWED.read_bytes()
    return run.validate_inputs(json.loads(raw), raw, json.loads(run.PROTOCOL.read_bytes()))


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def _other_time_output(case, intent):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "intent": intent,
            "user_action": "ask_other_time",
            "selected_time": None,
        },
        ensure_ascii=False,
    )


@pytest.mark.parametrize("index", [2, 8, 14, 20])
@pytest.mark.parametrize("action", ["ask_other_time", "unknown"])
def test_guard_holds_withdrawn_inquiry_before_legacy_adaptation(client, cases, index, action):
    case = cases[index]
    seed = seed_rt_dialogue(client, case)
    raw = json.dumps({**json.loads(_other_time_output(case, "reservation")), "user_action": action})
    prompts = []

    def provide(messages):
        prompts.append(messages)
        return raw

    baseline, guarded = [
        next(run.run_dialogue(client, provide, arm, case, seed)) for arm in run.ARMS
    ]
    assert baseline["request"] == guarded["request"]
    assert baseline["http_status"] == guarded["http_status"] == 200
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    assert baseline["response"]["conversationState"] != "reservation_unavailable"
    assert guarded["response"]["conversationState"] == "reservation_unavailable"
    actual = guarded["response"]["scenarioState"]
    before = guarded["request"]["scenarioState"]
    assert actual["user_action"] == "unknown"
    for name in (
        "start_time" if case["scenario"] == "study_room" else "time",
        "alternative_times",
        "availability_status",
        "availability_reason",
        "availability_message_hint",
    ):
        assert actual.get(name) == before.get(name)


@pytest.mark.parametrize("index", [4, 10, 16, 22])
def test_both_arms_keep_native_inquiry_and_intent_recovery(client, cases, index):
    case = cases[index]
    seed = seed_rt_dialogue(client, case)
    for intent in ("reservation", "reservation_unavailable"):
        raw = _other_time_output(case, intent)
        baseline, guarded = [
            next(run.run_dialogue(client, lambda _, response=raw: response, arm, case, seed))
            for arm in run.ARMS
        ]
        assert baseline["http_status"] == guarded["http_status"]
        assert baseline["response"] == guarded["response"]
        if index == 22 and intent == "reservation_unavailable":
            assert guarded["http_status"] == 502  # Outside the existing OT intent proof.
            continue
        assert guarded["http_status"] == 200
        assert guarded["response"]["scenarioState"]["user_action"] == "ask_other_time"
