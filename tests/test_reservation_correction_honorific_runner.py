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
    raw = json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "user_action": "continue_collecting",
            "intent": "reservation",
            "selected_time": None,
            "designer": "모해진 선생님",
        },
        ensure_ascii=False,
    )
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = next(
            runner.run_dialogue(client, lambda _: raw, arm, case, seed_dialogue(client, case))
        )
    assert row["http_status"] == 200
    assert row["response"]["scenarioState"]["designer"] == designer
