import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_correction_honorific_runner as runner
from experiments.release_schema_constraint.multiturn_reconfirm_runner import seed_dialogue


@pytest.fixture
def cases():
    raw = runner.REVIEWED.read_bytes()
    return runner.validate_inputs(json.loads(raw), raw, json.loads(runner.PROTOCOL.read_bytes()))


def completion(case, **fields):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "user_action": "continue_collecting",
            "intent": "reservation",
            "selected_time": None,
            **fields,
        },
        ensure_ascii=False,
    )


def test_all_approved_turns_are_scheduled_without_gold(cases):
    for case in cases:
        assert set(case) == {"id", "scenario", "initial", "seed_utterance", "user_messages"}
    rows = [
        (arm, case["id"], turn)
        for block in range(runner.BLOCK_COUNT)
        for arm, case in runner.scheduled_dialogues(cases, block)
        for turn, _ in enumerate(case["user_messages"], 1)
    ]
    assert len(rows) == len(set(rows)) == 104
    for index, case in enumerate(cases):
        block = index // runner.BLOCK_SIZE
        arms = [arm for arm, item in runner.scheduled_dialogues(cases, block) if item is case]
        rotation = index % len(runner.ARMS)
        assert tuple(arms) == runner.ARMS[rotation:] + runner.ARMS[:rotation]


@pytest.mark.parametrize(
    ("arm", "designer"),
    [
        ("baseline", "모해진 선생님"),
        ("correction_only", "모해진 선생님"),
        ("honorific_only", "모해진"),
        ("combined", "모해진"),
    ],
)
def test_designer_normalization_is_independent_of_correction(cases, arm, designer):
    case = next(case for case in cases if case["id"] == "EH02")
    raw = completion(case, designer="모해진 선생님")
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = next(
            runner.run_dialogue(client, lambda _: raw, arm, case, seed_dialogue(client, case))
        )
    assert row["http_status"] == 200
    assert row["response"]["scenarioState"]["designer"] == designer


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize(
    ("raw_override", "fields", "retry_error"),
    [
        (" \t", {}, "response must not be empty"),
        (None, {"user_action": "change_unknown_field"}, "user_action must be one of"),
        (None, {"unexpected_field": "값"}, "unexpected=['unexpected_field']"),
    ],
    ids=["blank-completion", "invalid-action", "unknown-field"],
)
def test_invalid_completion_keeps_native_failure_and_skips_followup(
    cases, arm, raw_override, fields, retry_error
):
    case = next(case for case in cases if case["id"] == "EC02")
    raw = raw_override if raw_override is not None else completion(case, **fields)
    prompts = []

    def provider(messages):
        prompts.append(messages[-1]["content"])
        return raw

    with TestClient(main.app, raise_server_exceptions=False) as client:
        first, second = runner.run_dialogue(
            client, provider, arm, case, seed_dialogue(client, case)
        )
    assert first["http_status"] == 502
    assert first["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
    assert len(first["model_calls"]) == len(prompts) == 2
    assert retry_error in prompts[1]
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["request"] is second["http_status"] is second["elapsed_seconds"] is None
    assert not second["model_calls"]
    for row in (first, second):
        assert row["recovery_reason"] is None
        assert row["span_statuses"] == row["reference_statuses"] == row["evidence_statuses"] == {}
