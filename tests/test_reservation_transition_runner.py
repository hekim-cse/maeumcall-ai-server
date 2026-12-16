import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_transition_runner as runner


@pytest.fixture
def cases():
    raw = runner.REVIEWED.read_bytes()
    return runner.validate_inputs(json.loads(raw), raw, json.loads(runner.PROTOCOL.read_bytes()))


@pytest.fixture
def chat_client():
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()


def _date_completion(action, value="2036-04-18", **overrides):
    return json.dumps(
        {
            "intent": "reservation",
            "department": None,
            "date": value,
            "time": None,
            "user_name": None,
            "user_action": action,
            "selected_time": None,
            **overrides,
        }
    )


def test_schedule_balances_arm_positions_and_excludes_gold(cases):
    assert set(cases[0]) == {"id", "scenario", "initial", "seed_utterance", "user_messages"}
    counts = {arm: [0] * len(runner.ARMS) for arm in runner.ARMS}
    for block in range(4):
        schedule = runner.scheduled_dialogues(cases, block)
        assert sum(len(case["user_messages"]) for _, case in schedule) == 20
        for offset, (arm, case) in enumerate(schedule):
            assert case is cases[block * 3 + offset // 4]
            counts[arm][offset % 4] += 1
    assert all(counts[arm] == [3] * 4 for arm in runner.ARMS)


def test_native_chat_seeds_each_approved_case(chat_client, cases):
    for case in cases:
        seed = runner.seed_dialogue(chat_client, case)
        assert seed["response"]["conversationState"] == case["initial"]["conversation_state"]
        state = seed["response"]["scenarioState"]
        assert {field: state[field] for field in case["initial"]["fields"]} == case["initial"][
            "fields"
        ]


@pytest.mark.parametrize(
    ("arm", "expected_status", "attempts"),
    [("current", 502, 2), ("transition", 200, 1), ("evidence", 502, 2), ("both", 200, 1)],
)
@pytest.mark.parametrize(
    ("case_id", "target_field", "value", "expected_state"),
    [
        ("TC01", "date", "2036-04-18", "asking_time"),
        ("TC04", "user_name", "윤하진", "collecting_reservation_info"),
        ("TC07", "service_type", "두피 클렌징", "collecting_reservation_info"),
        ("TC10", "party_size", "6명", "collecting_reservation_info"),
    ],
)
def test_native_chat_separates_transition_repair_from_evidence(
    arm, expected_status, attempts, case_id, target_field, value, expected_state, chat_client, cases
):
    case = next(case for case in cases if case["id"] == case_id)
    seed = runner.seed_dialogue(chat_client, case)
    prior = case["initial"]["fields"]
    completion = json.dumps(
        {
            **dict.fromkeys(prior),
            target_field: value,
            "intent": "reservation",
            "user_action": f"change_{target_field}",
            "selected_time": None,
        },
        ensure_ascii=False,
    )
    row = next(runner.run_dialogue(chat_client, lambda _: completion, arm, case, seed))

    assert row["http_status"] == expected_status
    assert len(row["model_calls"]) == attempts
    assert row["evidence_statuses"] == {}
    if expected_status == 200:
        assert row["transition_field"] == target_field
        body = row["response"]
        state = body["scenarioState"]
        assert body["conversationState"] == state["conversation_state"] == expected_state
        assert body["shouldEndCall"] is False
        assert {field: state[field] for field in prior} == {**prior, target_field: value}
    else:
        assert row["transition_field"] is None
        assert row["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"


@pytest.mark.parametrize(
    "completion",
    [
        _date_completion("change_date", "  "),
        _date_completion("change_date", department="내과"),
        _date_completion("change_date", unknown_field=None),
        _date_completion("change_date", selected_time="11시"),
        _date_completion("change_date", time=[]),
        _date_completion("change_date", intent="confirmation"),
    ],
)
def test_transition_does_not_accept_unrelated_contract_violations(completion, chat_client, cases):
    case = cases[0]
    seed = runner.seed_dialogue(chat_client, case)
    row = next(runner.run_dialogue(chat_client, lambda _: completion, "transition", case, seed))
    assert row["http_status"] == 502
    assert row["transition_field"] is None
    assert len(row["model_calls"]) == 2


def test_native_evidence_mask_updates_real_same_arm_request(chat_client, cases):
    case = cases[2]
    seed = runner.seed_dialogue(chat_client, case)
    rows = {}
    for arm in ("current", "evidence"):
        outputs = iter(
            [
                _date_completion("continue_collecting"),
                _date_completion("continue_collecting", "2036-04-13"),
            ]
        )
        rows[arm] = list(
            runner.run_dialogue(
                chat_client, lambda _, outputs=outputs: next(outputs), arm, case, seed
            )
        )

    assert rows["current"][0]["response"]["scenarioState"]["date"] == "2036-04-18"
    assert rows["evidence"][0]["response"]["scenarioState"]["date"] == "2036-04-09"
    assert rows["evidence"][0]["evidence_statuses"] == {"date": "ungrounded_role"}
    assert rows["evidence"][1]["response"]["scenarioState"]["date"] == "2036-04-13"
    for first, second in rows.values():
        assert [row["http_status"] for row in (first, second)] == [200, 200]
        assert second["request"]["scenarioState"] == first["response"]["scenarioState"]
        assert second["request"]["history"][-1]["text"] == first["response"]["response"]
        assert second["followup_field"] is None


def test_failed_native_turn_preserves_unattempted_followup(chat_client, cases):
    case = cases[2]
    seed = runner.seed_dialogue(chat_client, case)
    first, second = runner.run_dialogue(chat_client, lambda _: "{}", "both", case, seed)
    assert first["http_status"] == 502
    assert len(first["model_calls"]) == 2
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["request"] is second["http_status"] is second["elapsed_seconds"] is None
    assert second["model_calls"] == []
