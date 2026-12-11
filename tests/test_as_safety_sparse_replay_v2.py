"""Future replay/preflight policy regressions without a model or container."""

import json
import os
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as revised
from scripts import run_as_safety_sparse_ablation as historical

STATE = {"container_id": "synthetic", "started_at": "now", "restart_count": 0}


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700)
    return path


def _completion(raw):
    return {
        "raw": json.dumps(raw),
        "finish_reason": "stop",
        "transport_error": None,
        "elapsed_seconds": 1.0,
    }


def _prepare_synthetic(directory: Path, *, fatal_slot=None, finish_counter_type=None):
    private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": historical.check(),
            "model_sha256": historical.base.MODELS["kanana"],
            "runtime": STATE,
        },
    )
    private_write(
        directory,
        "warmup.json",
        {
            "request_sha256": historical.base.digest(historical.base._warmup_request()),
            "evidence": _completion({}),
        },
    )
    gate = None
    counter = 0
    for index, (spec, message, lattice) in enumerate(historical.plan(), 1):
        stage = spec["stage"]
        messages, schema, _, skip = historical.request_for(spec, message, lattice, gate)
        assert not skip
        raw = (
            dict.fromkeys(historical.group_coordinates(lattice), "event")
            if stage == "gate"
            else {"decision": "no_event", "events": []}
        )
        evidence = _completion(raw)
        if index == fatal_slot:
            evidence = {
                **evidence,
                "raw": None,
                "finish_reason": "transport_error",
                "transport_error": "timeout",
            }
        record = {
            "kind": "call",
            "dependency_sha256": gate["evidence_sha256"] if stage.startswith("filtered_") else None,
            "request_sha256": historical.base.digest([messages, schema]),
            "input_tokens": 200,
            "evidence": evidence,
        }
        digest = private_write(directory, f"{index:03}.json", record)
        row = historical.interpret(spec, message, lattice, gate, record, digest)
        if stage == "gate":
            gate = row
        counter = index
        if index == fatal_slot:
            break
    finish_count = finish_counter_type(counter) if finish_counter_type else counter
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": finish_count, "completion_calls": finish_count, "runtime": STATE},
    )


@pytest.mark.parametrize("field", ["attempted_slots", "completion_calls"])
@pytest.mark.parametrize("invalid", [True, 1.0, "1"])
def test_finish_counter_requires_json_integer(field, invalid):
    finish = {"attempted_slots": 1, "completion_calls": 1, "runtime": STATE}
    finish[field] = invalid
    with pytest.raises(ValueError, match="finish attestation"):
        revised.validate_finish(finish, attempted_slots=1, completion_calls=1, runtime=STATE)


def test_finish_rejects_bool_runtime_counter_and_wrong_count():
    for runtime, attempted_slots in ((dict(STATE, restart_count=False), 1), (STATE, 2)):
        with pytest.raises(ValueError, match="finish attestation"):
            revised.validate_finish(
                {"attempted_slots": attempted_slots, "completion_calls": 1, "runtime": runtime},
                attempted_slots=1,
                completion_calls=1,
                runtime=STATE,
            )


def test_benign_staging_hardlink_is_allowed_without_mutation(tmp_path):
    directory = _private_dir(tmp_path / "evidence")
    private_write(directory, "001.json", {"payload": "published"})
    alias = directory / ".evidence-retained"
    os.link(directory / "001.json", alias)
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    assert revised.validate_evidence_inventory(directory, ["001.json"]) == (alias.name,)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before


@pytest.mark.parametrize(
    "kind", ["same_content_copy", "unrelated_hardlink", "symlink", "ordinary_name"]
)
def test_inventory_still_rejects_extras_without_published_inode_identity(tmp_path, kind):
    directory = _private_dir(tmp_path / "evidence")
    private_write(directory, "001.json", {"payload": "published"})
    path = directory / ".evidence-retained"
    if kind == "same_content_copy":
        path.write_bytes((directory / "001.json").read_bytes())
        path.chmod(0o600)
    elif kind == "unrelated_hardlink":
        unrelated = tmp_path / "unsupported"
        unrelated.write_text("other")
        unrelated.chmod(0o600)
        os.link(unrelated, path)
    elif kind == "symlink":
        path.symlink_to(directory / "001.json")
    else:
        os.link(directory / "001.json", directory / "unknown.json")
    with pytest.raises(ValueError):
        revised.validate_evidence_inventory(directory, {"001.json"})


def test_inventory_rejects_missing_expected_file(tmp_path):
    directory = _private_dir(tmp_path / "evidence")
    private_write(directory, "001.json", {"payload": "published"})
    with pytest.raises(ValueError, match="evidence sequence"):
        revised.validate_evidence_inventory(directory, {"001.json", "002.json"})


@pytest.mark.parametrize("position", [1, 179, 180])
def test_transport_fatal_never_complete_at_any_slot(position):
    stages = [{"transport_error": None} for _ in range(180)]
    stages[position - 1]["transport_error"] = "timeout"
    assert not revised.is_complete(stages, True)


def test_continuable_transport_still_complete_with_final_attestation():
    stages = [{"transport_error": None} for _ in range(180)]
    stages[0]["transport_error"] = "http_error"
    stages[-1]["transport_error"] = "http_status"
    assert revised.is_complete(stages, True)
    assert not revised.is_complete(stages[:-1], True)
    assert not revised.is_complete(stages, False)


def test_output_parent_is_validated_before_live_run(tmp_path):
    private_dir = tmp_path / "private-evidence"
    output = tmp_path / "does-not-exist" / "result.json"
    with pytest.raises(ValueError, match="result parent"):
        revised.guard_live_result_path(private_dir, output)
    assert not output.parent.exists()
    output.parent.mkdir()
    assert revised.guard_live_result_path(private_dir, output) == output.resolve()
    output.write_text("existing")
    with pytest.raises(FileExistsError):
        revised.guard_live_result_path(private_dir, output)
    target = tmp_path / "alias.json"
    target.symlink_to(tmp_path / "missing-output.json")
    with pytest.raises(FileExistsError):
        revised.guard_live_result_path(private_dir, target)
    with pytest.raises(ValueError, match="outside private"):
        revised.guard_live_result_path(private_dir, private_dir / "result.json")
    with pytest.raises(ValueError, match="result parent"):
        revised.guard_live_result_path(private_dir, output / "child.json")


def test_hardened_replay_rejects_bool_finish_at_first_fatal(tmp_path):
    directory = _private_dir(tmp_path / "evidence")
    _prepare_synthetic(directory, fatal_slot=1, finish_counter_type=bool)
    # v1 compared True == 1; v2 explicitly refuses fabricated counters.
    assert historical.replay(directory)["runtime_final_attested"] is True
    with pytest.raises(ValueError, match="finish attestation"):
        revised.replay(directory)


@pytest.mark.parametrize("fatal_slot", [179, 180])
def test_hardened_replay_never_scores_run_ended_by_fatal_transport(tmp_path, fatal_slot):
    directory = _private_dir(tmp_path / "evidence")
    _prepare_synthetic(directory, fatal_slot=fatal_slot)
    result = revised.replay(directory)
    assert result["runtime_final_attested"] is True
    assert result["attempted_slots"] == fatal_slot
    assert result["completion_calls"] == fatal_slot
    assert not result["complete"]
    assert result["rows"] is None and result["summary"] is None


def test_hardened_replay_matches_complete_v1_and_preserves_hardlink(tmp_path):
    directory = _private_dir(tmp_path / "evidence")
    _prepare_synthetic(directory)
    old = historical.replay(directory)
    public = tmp_path / "public.json"
    public.write_bytes(historical.base.bytes_json(old))
    alias = directory / ".evidence-after-publication"
    os.link(directory / "180.json", alias)
    assert revised.replay(directory) == old
    report = revised.verify_historical_benign_evidence(directory, public)
    assert report["revised_policy_replay_verified"]
    assert report["attempted_slots"] == 180
    assert alias.is_file()
    public.write_bytes(b"{}")
    with pytest.raises(ValueError, match="historical public result"):
        revised.verify_historical_benign_evidence(directory, public)
