import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_time_contract_runner as runner


@pytest.fixture
def cases():
    raw = runner.REVIEWED.read_bytes()
    return runner.validate_inputs(json.loads(raw), raw, json.loads(runner.PROTOCOL.read_bytes()))


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def test_frozen_schedule_contains_every_arm_and_only_inference_inputs(cases):
    pairs = [
        (arm, case["id"], turn)
        for block in range(runner.BLOCK_COUNT)
        for arm, case in runner.scheduled_dialogues(cases, block)
        for turn, _ in enumerate(case["user_messages"], 1)
    ]
    assert len(pairs) == len(set(pairs)) == 96
    for case in cases:
        assert set(case) == {"id", "scenario", "seed_utterance", "initial", "user_messages"}


def _completion(case, action="unknown", **fields):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "intent": "reservation",
            "user_action": action,
            "selected_time": None,
            **fields,
        },
        ensure_ascii=False,
    )


@pytest.mark.parametrize("arm", runner.ARMS)
def test_collection_prompt_changes_only_prompt_arms(client, cases, arm):
    case = cases[15]
    seed = runner.seed_rt_dialogue(client, case)
    seen = []

    def provider(messages):
        seen.append(messages)
        return _completion(case)

    row = next(runner.run_dialogue(client, provider, arm, case, seed))
    assert row["http_status"] == 200
    assert len(seen) == 1
    assert ("start_time에 새 시각만" in seen[0][0]["content"]) == (
        arm in {"prompt_only", "combined"}
    )


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize("index", [4, 9, 14, 19])
def test_native_alternative_selection_is_preserved(client, cases, arm, index):
    case = cases[index]
    seed = runner.seed_rt_dialogue(client, case)
    option = case["initial"]["alternative_times"][0]

    def provider(messages):
        assert "selected_time은 반드시 null이며" not in messages[0]["content"]
        return _completion(case, "select_alternative_time", selected_time=option)

    row = next(runner.run_dialogue(client, provider, arm, case, seed))
    assert row["http_status"] == 200
    assert row["response"]["scenarioState"]["selected_time"] == option
    assert row["response"]["conversationState"] == (
        "reservation_confirmed" if index == 4 else "reservation_available"
    )
    assert row["recovery_reason"] is None


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize("invalid", ["blank", "enum", "extra_field"])
def test_invalid_completion_does_not_rescue_or_start_followup(client, cases, arm, invalid):
    case = cases[11]
    seed = runner.seed_rt_dialogue(client, case)
    raw = {
        "blank": " ",
        "enum": _completion(case, "change_unknown_field"),
        "extra_field": _completion(case, unsupported_field="값"),
    }[invalid]
    rows = list(runner.run_dialogue(client, lambda _: raw, arm, case, seed))
    first, second = rows
    assert first["http_status"] == 502
    assert len(first["model_calls"]) == 2
    assert first["recovery_reason"] is None
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["http_status"] is None
    assert not second["model_calls"]


@pytest.mark.parametrize("arm", runner.ARMS)
def test_valid_retry_keeps_the_next_turn_reachable(client, cases, arm):
    case = cases[11]
    seed = runner.seed_rt_dialogue(client, case)
    raw = iter([_completion(case, "change_unknown_field"), _completion(case), _completion(case)])
    first, second = runner.run_dialogue(client, lambda _: next(raw), arm, case, seed)
    assert first["http_status"] == second["http_status"] == 200
    assert len(first["model_calls"]) == 2
    assert len(second["model_calls"]) == 1
    assert first["recovery_reason"] is second["recovery_reason"] is None
    assert second["request"]["scenarioState"] == first["response"]["scenarioState"]
