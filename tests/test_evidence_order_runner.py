"""Validate ON16 scheduling and decoded cascade behavior with mocked responses."""

import copy
import hashlib
import json
from collections import Counter

import pytest

from experiments.release_schema_constraint import evidence_order_runner as runner

ARMS = ("forward_null", "reverse_null", "forward_explicit", "reverse_explicit")


@pytest.fixture
def frozen():
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    reviewed_bytes = runner.REVIEWED.read_bytes()
    assert hashlib.sha256(reviewed_bytes).hexdigest() == protocol["reviewed_dataset_sha256"]
    return protocol, json.loads(reviewed_bytes)


def test_all_blocks_follow_frozen_balanced_schedule(frozen):
    protocol, reviewed = frozen
    cases = runner._validate_reviewed(reviewed, protocol)
    positions = Counter()
    for block in range(4):
        schedule = runner.fixed_schedule(cases, protocol, block)
        assert [(arm, case["id"]) for arm, case in schedule] == [
            (arm, f"ON{4 * block + offset + 1:02d}")
            for offset in range(4)
            for arm in ARMS[offset:] + ARMS[:offset]
        ]
        positions.update((arm, position % 4) for position, (arm, _) in enumerate(schedule))
    assert positions == {(arm, position): 4 for arm in ARMS for position in range(4)}


@pytest.mark.parametrize("mutation", ["status", "wrong_source", "wrong_commitment"])
def test_invalid_approved_data_rejected(frozen, mutation):
    protocol, reviewed = frozen
    case = reviewed["cases"][0]
    if mutation == "status":
        case["approval_status"] = "draft"
    elif mutation == "wrong_source":
        case["proposals"][0]["source_unit"] = 1
    else:
        case["proposals"][0]["commitment_unit"] = None
    with pytest.raises(ValueError):
        runner._validate_reviewed(reviewed, protocol)


@pytest.mark.parametrize("arm", ARMS)
def test_cascade_preserves_canonical_units_and_excludes_gold(frozen, arm):
    _, reviewed = frozen
    case = reviewed["cases"][-1]
    altered_gold = copy.deepcopy(case)
    for proposal in altered_gold["proposals"]:
        proposal.update(role_unit="secret role", commitment_unit="secret commitment", decision="X")
    altered_gold["units"][0]["annotation"] = "secret annotation"
    none_value = "근거 없음" if arm.endswith("explicit") else None

    def exercise(entry):
        inputs = []

        def complete(messages, schema, record):
            inputs.append((messages, schema, record["stage"]))
            values = (
                {"duration": none_value, "party_size": "3", "start_time": "2"}
                if record["stage"] == "fit"
                else {"party_size": none_value, "start_time": "2"}
            )
            return json.dumps(values, ensure_ascii=False)

        row = runner.run_case(entry, arm, 3, complete)
        assert row["arm"] == arm
        assert row["units"] == case["units"]
        assert row["decisions"] == {"duration": "R", "party_size": "H", "start_time": "A"}
        first, second = row["calls"]
        assert json.loads(first["raw"])["duration"] == none_value
        assert first["evidence"]["duration"] is None
        assert second["fields"] == ["party_size", "start_time"]
        assert second["evidence"] == {"party_size": None, "start_time": "2"}
        return inputs

    assert exercise(case) == exercise(altered_gold)


@pytest.mark.parametrize(
    "arm,first_reply",
    [("forward_null", '{"time":null}'), ("reverse_explicit", '{"time":"근거 없음"}')],
)
def test_valid_absence_stops_cascade(frozen, arm, first_reply):
    _, reviewed = frozen
    stages = []

    def complete(messages, schema, record):
        stages.append(record["stage"])
        return first_reply

    row = runner.run_case(reviewed["cases"][0], arm, 0, complete)
    assert stages == ["fit"]
    assert row["decisions"] == {"time": "R"}
