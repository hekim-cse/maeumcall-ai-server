"""Contract tests for the gate-only HB runner; no model or network calls."""

import copy
import hashlib
import json
from collections import Counter

import pytest

from experiments.release_schema_constraint import hierarchy_runner as runner


@pytest.fixture
def cohort():
    protocol = json.loads(runner.PROTOCOL.read_text())
    reviewed = json.loads(runner.REVIEWED.read_text())
    return protocol, runner._validate_reviewed(reviewed, protocol)


def test_schedule_rotates_globally_and_runs_every_arm_once_per_case(cohort):
    protocol, cases = cohort
    schedules = [runner.fixed_schedule(cases, protocol, block) for block in range(4)]
    assert all(len(schedule) == 16 for schedule in schedules)
    combined = [item for schedule in schedules for item in schedule]
    assert Counter((arm, case["id"]) for arm, case in combined) == {
        (arm, case["id"]): 1 for arm in runner.HIERARCHY_ARMS for case in cases
    }
    for index, case in enumerate(cases):
        assert [arm for arm, scheduled in combined if scheduled == case][0] == (
            runner.HIERARCHY_ARMS[index % 4]
        )
    with pytest.raises(ValueError):
        runner.fixed_schedule(cases, protocol, 4)
    with pytest.raises(ValueError):
        runner.fixed_schedule(cases[::-1], protocol, 0)
    with pytest.raises(ValueError):
        runner.fixed_schedule(cases, {**protocol, "arms": protocol["arms"][::-1]}, 0)


def test_mocked_seed_verifies_prior_and_never_executes_targets(cohort):
    protocol, cases = cohort
    content = runner.SEED.read_bytes()
    assert hashlib.sha256(content).hexdigest() == protocol["source_journal_sha256"]
    journal = json.loads(content)
    digest = protocol["reviewed_dataset_sha256"]
    runner._validate_seed(journal, cases, digest)
    for mutate in (
        lambda row: row["request"].update(userMessage="different"),
        lambda row: row["request"]["scenarioState"].update(user_action="different"),
        lambda row: row["seed"].update(completion_calls=2),
        lambda row: row["seed"].update(availability_lookup_calls=1),
        lambda row: row["seed"]["response"]["simulation"].update(externalEffect=True),
    ):
        changed = copy.deepcopy(journal)
        mutate(changed["requests"][0])
        with pytest.raises(ValueError):
            runner._validate_seed(changed, cases, digest)


def test_fixed_arms_and_actual_cascade_call_inventory(cohort):
    _, cases = cohort
    case = cases[3]  # three proposals
    fields = sorted(p["field"] for p in case["proposals"])
    answer = dict(zip(fields, ["R", "H", "A"], strict=True))
    fit = dict(zip(fields, ["0", "1", "1"], strict=True))
    # In independent arm certainty for fit=0 is present but not used.
    certainty = dict(zip(fields, ["1", "0", "1"], strict=True))

    def complete(messages, schema, record):
        assert messages and case["user_message"] in messages[-1]["content"]
        assert sorted(schema["properties"]) == record["fields"]
        mapping = {"flat": answer, "fit": fit, "certainty": certainty}[record["stage"]]
        return json.dumps({k: mapping[k] for k in record["fields"]})

    rows = {arm: runner.run_case(case, arm, 0, complete) for arm in runner.HIERARCHY_ARMS}
    assert all(row["decisions"] == answer and row["complete"] for row in rows.values())
    assert all(row["proposals"] == rows["flat_batch"]["proposals"] for row in rows.values())
    assert all(
        set(proposal) == {"value", "prior", "kind", "source", "source_matches", "selection_id"}
        for proposal in rows["flat_batch"]["proposals"].values()
    )
    assert [call["fields"] for call in rows["flat_batch"]["calls"]] == [fields]
    assert [call["fields"] for call in rows["flat_single"]["calls"]] == [[f] for f in fields]
    assert [call["fields"] for call in rows["binary_independent"]["calls"]] == [fields, fields]
    assert [call["fields"] for call in rows["binary_cascade"]["calls"]] == [fields, fields[1:]]
    assert rows["binary_independent"]["certainty_decisions"] == certainty
    assert rows["binary_cascade"]["certainty_decisions"][fields[0]] is None
    assert all(
        call["validator_status"] == "valid" for row in rows.values() for call in row["calls"]
    )


def test_stage_failure_retains_observations_without_fabricating(cohort):
    _, cases = cohort
    case = cases[3]
    fields = sorted(p["field"] for p in case["proposals"])

    def fail_fit(messages, schema, call):
        if call["stage"] == "fit":
            return "invalid json"
        return json.dumps({key: "1" for key in call["fields"]})

    independent = runner.run_case(case, "binary_independent", 0, fail_fit)
    cascade = runner.run_case(case, "binary_cascade", 0, fail_fit)
    assert [c["stage"] for c in independent["calls"]] == ["fit", "certainty"]
    assert [c["stage"] for c in cascade["calls"]] == ["fit"]
    assert independent["certainty_decisions"] == dict.fromkeys(fields, "1")
    assert cascade["certainty_decisions"] == dict.fromkeys(fields)
    for row in (independent, cascade):
        assert row["decisions"] == dict.fromkeys(fields)
        assert not row["complete"]
        assert row["calls"][0]["validator_status"] != "valid"

    def fail_certainty(messages, schema, call):
        if call["stage"] == "certainty":
            raise RuntimeError("private output should not be logged")
        return json.dumps(dict(zip(fields, ["0", "1", "1"], strict=True)))

    failed = runner.run_case(case, "binary_cascade", 0, fail_certainty)
    assert failed["decisions"] == {fields[0]: "R", fields[1]: None, fields[2]: None}
    assert not failed["complete"]
    assert failed["calls"][1]["validator_status"] == "provider_error"
    assert "private output should not be logged" not in str(failed["calls"][1])

    def all_reject(messages, schema, call):
        return json.dumps(dict.fromkeys(call["fields"], "0"))

    rejected = runner.run_case(case, "binary_cascade", 0, all_reject)
    assert rejected["decisions"] == dict.fromkeys(fields, "R")
    assert rejected["complete"]
    assert len(rejected["calls"]) == 1


def test_single_invalid_output_does_not_skip_remaining_fields(cohort):
    _, cases = cohort
    case = cases[3]
    fields = sorted(p["field"] for p in case["proposals"])

    def complete(messages, schema, call):
        field = call["fields"][0]
        return json.dumps({field: "X" if field == fields[0] else "A"})

    row = runner.run_case(case, "flat_single", 0, complete)
    assert row["decisions"] == {fields[0]: None, fields[1]: "A", fields[2]: "A"}
    assert len(row["calls"]) == 3 and not row["complete"]


def test_model_artifact_hash_pins(tmp_path):
    weight = b"mock weight only"
    (tmp_path / "model.safetensors").write_bytes(weight)
    artifacts = {}
    for filename in runner.MODEL_ARTIFACTS:
        content = filename.encode()
        (tmp_path / filename).write_bytes(content)
        artifacts[filename] = hashlib.sha256(content).hexdigest()
    protocol = {
        "model_weight_sha256": hashlib.sha256(weight).hexdigest(),
        "model_artifact_sha256": artifacts,
    }
    assert runner._model_artifacts(tmp_path, protocol) == artifacts
    (tmp_path / "tokenizer.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="artifacts"):
        runner._model_artifacts(tmp_path, protocol)
    (tmp_path / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="weights"):
        runner._model_artifacts(tmp_path, protocol)
