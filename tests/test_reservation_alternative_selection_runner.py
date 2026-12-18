import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_alternative_selection_runner as run
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue


@pytest.fixture
def cases():
    raw = run.REVIEWED.read_bytes()
    return run.validate_inputs(json.loads(raw), raw, json.loads(run.PROTOCOL.read_bytes()))


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def _completion(case, *, action="select_alternative_time", selected=None, **fields):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "intent": "reservation",
            "user_action": action,
            "selected_time": selected,
            **fields,
        },
        ensure_ascii=False,
    )


def test_all_112_turns_are_scheduled_without_gold(cases):
    rows = [
        (arm, case["id"], turn)
        for block in range(run.BLOCK_COUNT)
        for arm, case in run.scheduled_dialogues(cases, block)
        for turn, _ in enumerate(case["user_messages"], 1)
    ]
    assert len(rows) == len(set(rows)) == 112
    assert all(
        set(case) == {"id", "scenario", "seed_utterance", "initial", "user_messages"}
        for case in cases
    )


@pytest.mark.parametrize("arm", run.ARMS)
def test_only_prompt_arms_change_system_message_and_only_server_arms_repair(client, cases, arm):
    case = cases[12]
    seed = seed_rt_dialogue(client, case)
    selected = case["initial"]["alternative_times"][0]
    raw = _completion(case, selected=selected, time=selected)
    prompts = []

    def provider(messages):
        prompts.append(messages[0]["content"])
        return raw

    row = next(run.run_dialogue(client, provider, arm, case, seed))
    assert ("같은 시각의 24시간제" in prompts[0]) == (arm in {"prompt_only", "combined"})
    if arm in {"recovery_only", "combined"}:
        assert row["http_status"] == 200
        assert row["response"]["scenarioState"]["selected_time"] == selected
        assert row["recovery_reason"] == "alternative_selection_recovered"
        assert len(prompts) == 1
    else:
        assert row["http_status"] == 502
        assert row["recovery_reason"] is None
        assert len(prompts) == 2


@pytest.mark.parametrize("arm", run.ARMS)
@pytest.mark.parametrize("invalid", ["blank", "enum", "extra", "blank_selected_time"])
def test_invalid_completion_uses_native_retry_and_skips_followup(client, cases, arm, invalid):
    case = cases[5]
    selected = case["initial"]["alternative_times"][1]
    if invalid == "blank_selected_time":
        # An affirmative selection with a blank value must not invent a
        # slot. Use a two-turn fixture so native follow-up skipping is visible.
        case = {**case, "user_messages": [f"{selected}으로 할게요.", case["user_messages"][1]]}
    seed = seed_rt_dialogue(client, case)
    raw = {
        "blank": " ",
        "enum": _completion(case, action="change_unrecognized", selected=selected),
        "extra": _completion(case, selected=selected, unsupported_field="값"),
        "blank_selected_time": _completion(case, selected=" \t "),
    }[invalid]
    first, second = run.run_dialogue(client, lambda _: raw, arm, case, seed)
    assert first["http_status"] == 502
    assert first["recovery_reason"] is None
    assert len(first["model_calls"]) == 2
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["http_status"] is None
    assert not second["model_calls"]


@pytest.mark.parametrize("arm", ("recovery_only", "combined"))
def test_native_valid_selection_cannot_commit_a_withdrawn_time(client, cases, arm):
    case = cases[4]
    seed = seed_rt_dialogue(client, case)
    raw = _completion(case, selected=case["initial"]["alternative_times"][0])
    row = next(run.run_dialogue(client, lambda _: raw, arm, case, seed))
    state = row["response"]["scenarioState"]
    assert row["http_status"] == 200
    assert row["recovery_reason"] == "alternative_withdrawn"
    assert state["conversation_state"] == "reservation_unavailable"
    assert state["selected_time"] is None
    assert not state["reservation_confirmed"]
