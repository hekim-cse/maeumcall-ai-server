"""Verify the frozen RC16 cohort and exact prompt ablations without inference."""

import copy
import hashlib
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from experiments.release_schema_constraint import hierarchy_runner as reference
from experiments.release_schema_constraint import role_commitment_runner as runner


@pytest.fixture
def cohort():
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    reviewed_bytes = runner.REVIEWED.read_bytes()
    assert hashlib.sha256(reviewed_bytes).hexdigest() == protocol["reviewed_dataset_sha256"]
    return protocol, json.loads(reviewed_bytes)


def test_approved_cohort_has_fixed_candidates_and_balanced_cycle(cohort):
    protocol, reviewed = cohort
    cases = runner._validate_reviewed(reviewed, protocol)
    rotations = [
        ("baseline", "role_only", "certainty_only", "both"),
        ("role_only", "certainty_only", "both", "baseline"),
        ("certainty_only", "both", "baseline", "role_only"),
        ("both", "baseline", "role_only", "certainty_only"),
    ]
    counts = Counter()
    for block in range(4):
        schedule = runner.fixed_schedule(cases, protocol, block)
        assert [(arm, case["id"]) for arm, case in schedule] == [
            (arm, f"RC{4 * block + offset + 1:02d}")
            for offset, rotation in enumerate(rotations)
            for arm in rotation
        ]
        counts.update((arm, index % 4) for index, (arm, _) in enumerate(schedule))
    assert counts == {(arm, index): 4 for arm in runner.ARMS for index in range(4)}
    with pytest.raises(ValueError, match="cohort"):
        runner.fixed_schedule(cases[::-1], protocol, 0)
    with pytest.raises(ValueError, match="block"):
        runner.fixed_schedule(cases, protocol, 4)


@pytest.mark.parametrize("mutation", ["approval", "case_approval", "certainty", "state_projection"])
def test_rejects_draft_or_inconsistent_gold(cohort, mutation):
    protocol, reviewed = cohort
    case = reviewed["cases"][0]
    if mutation == "approval":
        reviewed["approval_status"] = "draft"
    elif mutation == "case_approval":
        case["approval_status"] = "draft"
    elif mutation == "certainty":
        del case["proposals"][0]["certainty"]
    else:
        case["expected_fields_if_approved"]["date"] = None
    with pytest.raises(ValueError):
        runner._validate_reviewed(reviewed, protocol)


def test_stage_messages_preserve_exact_baseline_and_real_cascade(cohort):
    _, reviewed = cohort
    case = next(case for case in reviewed["cases"] if case["id"] == "RC12")

    def response_log(func):
        log = {}

        def complete(messages, schema, call):
            stage = call["stage"]
            assert stage not in log
            log[stage] = (messages, schema)
            if stage == "fit":
                return '{"designer":"1","time":"1","user_name":"0"}'
            return '{"designer":"1","time":"0"}'

        row = func(complete)
        assert row["decisions"] == {"designer": "A", "time": "H", "user_name": "R"}
        assert [call["fields"] for call in row["calls"]] == [
            ["designer", "time", "user_name"],
            ["designer", "time"],
        ]
        return log

    baseline = response_log(
        lambda complete: reference.run_case(case, "binary_cascade", 2, complete)
    )
    changed_stages = {
        "baseline": set(),
        "role_only": {"fit"},
        "certainty_only": {"certainty"},
        "both": {"fit", "certainty"},
    }
    relabeled = copy.deepcopy(case)
    for proposal in relabeled["proposals"]:
        proposal.update(decision="bogus", fit=None, certainty=None, review_reason="gold marker")
    for arm in runner.ARMS:
        observed = response_log(lambda complete, arm=arm: runner.run_case(case, arm, 2, complete))
        isolated = response_log(
            lambda complete, arm=arm: runner.run_case(relabeled, arm, 2, complete)
        )
        assert isolated == observed
        for stage, (messages, schema) in observed.items():
            reference_messages, reference_schema = baseline[stage]
            assert schema == reference_schema
            assert (messages != reference_messages) is (stage in changed_stages[arm])


@pytest.mark.parametrize("reply,decision", [("invalid JSON", None), ('{"date":"0"}', "R")])
def test_failed_or_rejected_fit_skips_certainty_without_retry(cohort, reply, decision):
    _, reviewed = cohort
    case = reviewed["cases"][0]

    def complete(messages, schema, call):
        assert call["stage"] == "fit"
        return reply

    row = runner.run_case(case, "both", 0, complete)
    assert len(row["calls"]) == 1
    assert row["decisions"] == {"date": decision}
    assert row["certainty_decisions"] == {"date": None}
    assert row["complete"] is (decision is not None)


@pytest.mark.parametrize("failed_stage", ["fit", "certainty"])
@pytest.mark.parametrize(
    "failure,validator_status",
    [
        ("enum", "ValueError"),
        ("extra_key", "ValueError"),
        ("blank", "JSONDecodeError"),
        ("provider", "provider_error"),
    ],
)
def test_invalid_stage_is_unobserved_and_keeps_known_rejects(
    cohort, failed_stage, failure, validator_status
):
    _, reviewed = cohort
    case = next(case for case in reviewed["cases"] if case["id"] == "RC12")
    fit = {"designer": "1", "time": "1", "user_name": "0"}
    stage_attempts = []

    def complete(messages, schema, call):
        stage = call["stage"]
        stage_attempts.append(stage)
        if stage != failed_stage:
            assert stage == "fit"
            return json.dumps(fit)
        if failure == "provider":
            raise RuntimeError("pre-generation failure detail")
        if failure == "blank":
            return ""
        if failure == "enum":
            return json.dumps(dict.fromkeys(call["fields"], "A"))
        return json.dumps({**dict.fromkeys(call["fields"], "1"), "unexpected": "1"})

    row = runner.run_case(case, "both", 2, complete)
    expected_attempts = ["fit"] if failed_stage == "fit" else ["fit", "certainty"]
    assert stage_attempts == [call["stage"] for call in row["calls"]] == expected_attempts
    failed_call = row["calls"][-1]
    assert failed_call["validator_status"] == validator_status
    assert "decision" not in failed_call
    if failure == "provider":
        assert failed_call["generator_entries"] == 0
        assert "generation_seconds" not in failed_call
        assert "raw" not in failed_call
        assert "pre-generation failure detail" not in str(failed_call)
    assert row["fit_decisions"] == (dict.fromkeys(fit) if failed_stage == "fit" else fit)
    assert row["certainty_decisions"] == dict.fromkeys(fit)
    assert row["decisions"] == {
        "designer": None,
        "time": None,
        "user_name": "R" if failed_stage == "certainty" else None,
    }
    assert not row["complete"]


def test_freeze_inputs_and_fingerprints_reach_shared_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(reference, "_clean_checkout", lambda: "mock checkout")
    captured = {}

    def fake_block(args, protocol, schedule, **kwargs):
        captured.update(protocol=protocol, schedule=schedule, **kwargs)

    monkeypatch.setattr(reference, "_run_frozen_block", fake_block)
    runner.run(SimpleNamespace(protocol=runner.PROTOCOL, output=tmp_path / "new", case_block=1))
    assert captured["checkout"] == "mock checkout"
    assert captured["case_runner"] is runner.run_case
    assert {case["id"] for _, case in captured["schedule"]} == {"RC05", "RC06", "RC07", "RC08"}
    provenance = captured["source_evidence"]
    assert provenance["reviewed_dataset_sha256"] == captured["protocol"]["reviewed_dataset_sha256"]
    for key, path in runner.SOURCE_FILES.items():
        assert provenance[key] == hashlib.sha256((runner.ROOT / path).read_bytes()).hexdigest()
