import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import multiturn_reconfirm_runner as runner


@pytest.fixture
def frozen_cases():
    data = runner.REVIEWED.read_bytes()
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    return runner.validate_inputs(json.loads(data), data, protocol)


@pytest.fixture
def chat_client():
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()


def test_frozen_order_and_gold_exclusion(frozen_cases):
    assert set(frozen_cases[0]) == {"id", "scenario", "initial", "seed_utterance", "user_messages"}
    for block in range(4):
        schedule = runner.scheduled_dialogues(frozen_cases, block)
        assert [case["id"] for _, case in schedule] == [
            f"MU{index:02d}" for index in range(block * 3 + 1, block * 3 + 4) for _ in range(2)
        ]
        assert schedule[0][0] == ("current" if block % 2 == 0 else "reconfirm")
    with pytest.raises(ValueError, match="0 through 3"):
        runner.scheduled_dialogues(frozen_cases, -1)


def test_all_approved_seed_states_reached_through_chat(chat_client, frozen_cases):
    for case in frozen_cases:
        receipt = runner.seed_dialogue(chat_client, case)
        body = receipt["response"]
        assert receipt["http_status"] == 200
        assert body["conversationState"] == case["initial"]["conversation_state"]
        assert {field: body["scenarioState"][field] for field in case["initial"]["fields"]} == case[
            "initial"
        ]["fields"]


def test_native_and_policy_thread_actual_state_and_reply(chat_client, frozen_cases):
    case = frozen_cases[1]
    seed = runner.seed_dialogue(chat_client, case)
    decoded = json.dumps(
        {
            "intent": "reservation",
            "department": "알레르기내과",
            "date": None,
            "time": None,
            "user_name": None,
            "user_action": "continue_collecting",
            "selected_time": None,
        },
        ensure_ascii=False,
    )

    rows = {
        arm: list(runner.run_dialogue(chat_client, lambda _: decoded, arm, case, seed))
        for arm in runner.ARMS
    }

    current, candidate = rows["current"][0], rows["reconfirm"][0]
    assert current["http_status"] == candidate["http_status"] == 200
    assert current["response"]["scenarioState"]["department"] == "알레르기내과"
    assert candidate["response"]["scenarioState"]["department"] == "피부과"
    assert current["followup_field"] is None
    assert candidate["followup_field"] == "department"
    assert candidate["response"]["response"] == candidate["followup_question"]
    assert rows["reconfirm"][1]["response"]["scenarioState"]["department"] == "알레르기내과"

    for first, second in rows.values():
        assert [record["http_status"] for record in (first, second)] == [200, 200]
        assert second["request"]["scenarioState"] == first["response"]["scenarioState"]
        assert second["request"]["history"][-1] == {
            "role": "assistant",
            "text": first["response"]["response"],
        }
        assert len(first["model_calls"]) == 1
        assert len(second["model_calls"]) == 1


def test_native_failed_turn_does_not_reseed_or_retry_target_turn(chat_client, frozen_cases):
    case = frozen_cases[1]
    seed = runner.seed_dialogue(chat_client, case)
    first, second = runner.run_dialogue(chat_client, lambda _: "invalid", "current", case, seed)
    assert first["http_status"] != 200
    assert len(first["model_calls"]) == 2  # The production structured-output retry.
    assert second["request"] is None
    assert second["model_calls"] == []
    assert second["skip_reason"] == "prior_turn_failed"
