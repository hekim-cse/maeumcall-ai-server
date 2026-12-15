"""Exercise the EV16 frozen schedule and raw evidence cascade without inference."""

import copy
import hashlib
import json
from collections import Counter

import pytest

from experiments.release_schema_constraint import candidate_evidence_runner as runner


@pytest.fixture
def frozen():
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    reviewed_bytes = runner.REVIEWED.read_bytes()
    assert hashlib.sha256(reviewed_bytes).hexdigest() == protocol["reviewed_dataset_sha256"]
    return protocol, json.loads(reviewed_bytes)


def test_exact_rotating_schedule_for_approved_version(frozen):
    protocol, reviewed = frozen
    cases = runner._validate_reviewed(reviewed, protocol)
    rotations = (
        ("baseline", "role_only", "certainty_only", "both"),
        ("role_only", "certainty_only", "both", "baseline"),
        ("certainty_only", "both", "baseline", "role_only"),
        ("both", "baseline", "role_only", "certainty_only"),
    )
    positions = Counter()
    for block in range(4):
        schedule = runner.fixed_schedule(cases, protocol, block)
        assert [(arm, case["id"]) for arm, case in schedule] == [
            (arm, f"EV{4 * block + offset + 1:02d}")
            for offset, rotation in enumerate(rotations)
            for arm in rotation
        ]
        positions.update((arm, position % 4) for position, (arm, _) in enumerate(schedule))
    assert positions == {(arm, position): 4 for arm in runner.ARMS for position in range(4)}


@pytest.mark.parametrize("mutation", ["status", "gold", "unit_start", "repeated_occurrence"])
def test_inconsistent_source_or_unapproved_gold_rejected(frozen, mutation):
    protocol, reviewed = frozen
    if mutation == "status":
        reviewed["cases"][0]["approval_status"] = "draft"
    elif mutation == "gold":
        reviewed["cases"][0]["proposals"][0]["commitment_unit"] = None
    elif mutation == "unit_start":
        reviewed["cases"][0]["units"][0]["start"] = 1
    else:
        case = reviewed["cases"][-1]
        proposal = next(p for p in case["proposals"] if p["field"] == "start_time")
        assert proposal["source_unit"] == 2
        proposal["source_unit"] = 1
    with pytest.raises(ValueError):
        runner._validate_reviewed(reviewed, protocol)


def test_real_cascade_stage_switch_isolation_and_no_gold_leak(frozen):
    _, reviewed = frozen
    case = reviewed["cases"][-1]
    altered_gold = copy.deepcopy(case)
    for proposal in altered_gold["proposals"]:
        proposal.update(role_unit="secret role", commitment_unit="secret commitment", decision="X")
    altered_gold["units"][0]["gold_marker"] = "secret unit annotation"

    def exercise(arm, entry):
        model_inputs = {}

        def complete(messages, schema, record):
            stage = record["stage"]
            assert stage not in model_inputs
            model_inputs[stage] = (messages, schema)
            if stage in runner.EVIDENCE_STAGES[arm]:
                values = (
                    {"date": None, "duration": "3", "start_time": "2"}
                    if stage == "fit"
                    else {"duration": "3", "start_time": None}
                )
            else:
                values = (
                    {"date": "0", "duration": "1", "start_time": "1"}
                    if stage == "fit"
                    else {"duration": "1", "start_time": "0"}
                )
            return json.dumps(values)

        result = runner.run_case(entry, arm, 3, complete)
        assert result["decisions"] == {"date": "R", "duration": "A", "start_time": "H"}
        assert result["units"] == case["units"]
        assert result["calls"][1]["fields"] == ["duration", "start_time"]
        assert {c["stage"] for c in result["calls"] if "evidence" in c} == runner.EVIDENCE_STAGES[
            arm
        ]
        if "certainty" in runner.EVIDENCE_STAGES[arm]:
            assert result["calls"][1]["evidence"] == {"duration": "3", "start_time": None}
        return model_inputs

    baseline = exercise("baseline", case)
    for arm in runner.ARMS:
        model_inputs = exercise(arm, case)
        assert model_inputs == exercise(arm, altered_gold)
        assert {
            stage for stage in model_inputs if model_inputs[stage] != baseline[stage]
        } == runner.EVIDENCE_STAGES[arm]


@pytest.mark.parametrize(
    "reply,decision", [("null", None), ('{"user_name":"3"}', None), ('{"user_name":null}', "R")]
)
def test_fit_rejection_or_invalid_selection_does_not_call_certainty(frozen, reply, decision):
    _, reviewed = frozen
    calls = []

    def complete(messages, schema, record):
        calls.append(record["stage"])
        return reply

    row = runner.run_case(reviewed["cases"][0], "both", 0, complete)
    assert calls == ["fit"]
    assert row["decisions"] == {"user_name": decision}
    if decision == "R":
        assert row["calls"][0]["evidence"] == {"user_name": None}
    else:
        assert "evidence" not in row["calls"][0]
        assert row["calls"][0]["validator_status"] != "valid"


def test_failed_certainty_keeps_valid_role_rejection(frozen):
    _, reviewed = frozen

    def complete(messages, schema, record):
        if record["stage"] == "fit":
            return '{"date":null,"duration":"3","start_time":"2"}'
        raise RuntimeError("provider failure")

    row = runner.run_case(reviewed["cases"][-1], "both", 3, complete)
    assert row["decisions"] == {"date": "R", "duration": None, "start_time": None}
    first, second = row["calls"]
    assert first["validator_status"] == "valid"
    assert second["validator_status"] == "provider_error"
    assert "evidence" not in second
    assert second["generator_entries"] == 0
