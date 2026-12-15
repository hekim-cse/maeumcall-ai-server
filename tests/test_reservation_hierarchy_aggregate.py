"""Aggregate replays frozen gate journals; all responses here are mocked."""

import json
import subprocess
from pathlib import Path

import pytest

from experiments.release_schema_constraint import hierarchy_aggregate as aggregate_module
from experiments.release_schema_constraint import hierarchy_runner as runner


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write_rows(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )


def _relink(directory, name):
    result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    result[f"{Path(name).stem}_sha256"] = aggregate_module._sha((directory / name).read_bytes())
    _write(directory / "result.json", result)


@pytest.fixture
def blocks(tmp_path):
    protocol = json.loads(runner.PROTOCOL.read_text(encoding="utf-8"))
    review = json.loads(runner.REVIEWED.read_text(encoding="utf-8"))
    cases = review["cases"]
    checkout = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=runner.ROOT, text=True
    ).strip()
    for block in range(4):
        directory = tmp_path / f"block-{block}"
        directory.mkdir()
        schedule = runner.fixed_schedule(cases, protocol, block)
        manifest = {
            "protocol_sha256": aggregate_module._sha(runner.PROTOCOL.read_bytes()),
            "reviewed_dataset_sha256": protocol["reviewed_dataset_sha256"],
            "source_journal_sha256": protocol["source_journal_sha256"],
            "scope": protocol["scope"],
            "model_name": protocol["model_name"],
            "model_revision": protocol["model_revision"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "software": protocol["software"],
            "arms": protocol["arms"],
            "external_api_calls": 0,
            "case_block": block,
            "fixed_cases": list(runner.CHECKPOINTS[block * 4 : (block + 1) * 4]),
            "request_schedule": [[arm, case["id"]] for arm, case in schedule],
            **aggregate_module._source_hashes(checkout),
            "checkout": checkout,
            "platform": "mock",
        }
        runtime = {
            "device": "cpu",
            "dtype": "float32",
            "torch_cpu_threads": 2,
            "chat_template_sha256": "a" * 64,
            "generation_budget": protocol["max_new_tokens"],
            "warmup_on_startup": True,
            "ready_seconds": block + 1.0,
            "tokenizer_constraint_setup_seconds": 0.2,
            **protocol.get("runtime", {}),
        }
        rows = []
        for arm, case in schedule:
            fields = {p["field"]: p for p in case["proposals"]}

            def complete(messages, schema, record, *, fields=fields):
                stage = record["stage"]
                record.update(
                    input_tokens=100,
                    output_tokens=5,
                    generation_seconds=0.000001,
                    generator_entries=1,
                )
                return json.dumps(
                    {
                        key: {
                            "flat": fields[key]["decision"],
                            "fit": "1" if fields[key]["fit"] else "0",
                            "certainty": "0" if fields[key]["decision"] == "H" else "1",
                        }[stage]
                        for key in record["fields"]
                    }
                )

            row = runner.run_case(case, arm, block, complete)
            # Fixture represents the historic schema, before explicit generator entries.
            for call in row["calls"]:
                call.pop("generator_entries", None)
            rows.append(row)
        _write(directory / "manifest.json", manifest)
        _write(directory / "runtime.json", runtime)
        _write_rows(directory / "raw.jsonl", rows)
        hashes = {
            f"{Path(name).stem}_sha256": aggregate_module._sha((directory / name).read_bytes())
            for name in ("manifest.json", "runtime.json", "raw.jsonl")
        }
        _write(
            directory / "result.json",
            {
                **hashes,
                "requests": 16,
                "calls": sum(len(row["calls"]) for row in rows),
                "completed": True,
                "external_api_calls": 0,
            },
        )
    return tmp_path


def test_complete_mocked_aggregate_replays_all_decisions(blocks):
    result = aggregate_module.aggregate(blocks)
    assert result["requests"] == 64
    assert result["generator_entries"] == result["stage_attempts"] == 100
    assert result["generator_count_unknown_stage_attempts"] == 0
    assert len(result["blocks"]) == 4
    assert all(arm["classification"]["correct"] == 24 for arm in result["arms"].values())
    arms = result["arms"]
    assert arms["flat_batch"]["calls"]["calls"] == 16
    assert arms["flat_single"]["calls"]["calls"] == 24
    assert arms["binary_independent"]["calls"]["calls"] == 32
    assert arms["binary_cascade"]["calls"]["calls"] == 28


@pytest.mark.parametrize(
    "mutate,match",
    [
        (
            lambda rows: rows[0]["decisions"].update({next(iter(rows[0]["decisions"])): None}),
            "differs from replay",
        ),
        (lambda rows: rows[0]["calls"][0].update(raw="{}"), "validator mismatch"),
        (lambda rows: rows[0].update(user_message="changed"), "fixed input"),
        (lambda rows: rows.append(rows[0]), "schedule mismatch"),
        (
            lambda rows: rows[0]["calls"][0].update(
                generation_seconds=rows[0]["calls"][0]["elapsed_seconds"],
                constraint_setup_seconds=0.1,
            ),
            "exceed raw stage time",
        ),
    ],
)
def test_relinked_tampered_raw_is_still_rejected(blocks, mutate, match):
    directory = blocks / "block-0"
    path = directory / "raw.jsonl"
    rows = _rows(path)
    mutate(rows)
    _write_rows(path, rows)
    _relink(directory, "raw.jsonl")
    with pytest.raises(ValueError, match=match):
        aggregate_module.aggregate(blocks)


def test_runtime_drift_rejected_even_if_link_rewritten(blocks):
    directory = blocks / "block-1"
    path = directory / "runtime.json"
    runtime = json.loads(path.read_text(encoding="utf-8"))
    runtime["chat_template_sha256"] = "b" * 64
    _write(path, runtime)
    _relink(directory, "runtime.json")
    with pytest.raises(ValueError, match="runtime drift|differs from protocol"):
        aggregate_module.aggregate(blocks)


def test_historical_sources_are_bound_to_commit_not_worktree(blocks):
    path = blocks / "block-0" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["runner_source_sha256"] = "b" * 64
    _write(path, manifest)
    _relink(path.parent, path.name)
    with pytest.raises(ValueError, match="runner_source_sha256"):
        aggregate_module.aggregate(blocks)


def test_v2_receipt_distinguishes_generator_entry_and_stage_attempt(blocks):
    # A provider failure prior to generation is an attempted stage, but zero entries.
    for directory in sorted(blocks.glob("block-*")):
        manifest_path = directory / "manifest.json"
        raw_path = directory / "raw.jsonl"
        result_path = directory / "result.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.update(
            source_provenance_version=2,
            source_worktree_clean=True,
            local_verified_snapshot=True,
            model_snapshot_path="/private/mock/snapshot",
        )
        rows = _rows(raw_path)
        for row in rows:
            for call in row["calls"]:
                call["generator_entries"] = 1
        if directory.name == "block-0":
            row = rows[0]
            call = row["calls"][0]
            for key in ("raw", "decision", "input_tokens", "output_tokens", "generation_seconds"):
                call.pop(key)
            call.update(
                generator_entries=0,
                validator_status="provider_error",
                provider_error_type="RuntimeError",
                provider_error_kind="other",
            )
            row["complete"] = False
            row["decisions"] = dict.fromkeys(row["decisions"])
        _write(manifest_path, manifest)
        _write_rows(raw_path, rows)
        result = json.loads(result_path.read_text(encoding="utf-8"))
        result.update(
            stage_attempts=result["calls"],
            generator_entries=sum(
                call["generator_entries"] for row in rows for call in row["calls"]
            ),
        )
        _write(result_path, result)
        _relink(directory, "manifest.json")
        _relink(directory, "raw.jsonl")
    result = aggregate_module.aggregate(blocks)
    assert result["stage_attempts"] == 100
    assert result["generator_entries"] == 99
    assert result["generator_count_unknown_stage_attempts"] == 0
    assert result["arms"]["flat_batch"]["classification"]["unobserved"] == 1
    # Re-linking contradictory generation evidence cannot bypass validation.
    directory = blocks / "block-0"
    raw_path = directory / "raw.jsonl"
    result_path = directory / "result.json"
    rows = _rows(raw_path)
    rows[0]["calls"][0]["generator_entries"] = 1
    result = json.loads(result_path.read_text(encoding="utf-8"))
    result["generator_entries"] += 1
    _write(result_path, result)
    _write_rows(raw_path, rows)
    _relink(directory, "raw.jsonl")
    with pytest.raises(ValueError, match="Generator entry is missing measured time"):
        aggregate_module.aggregate(blocks)
    rows[0]["calls"][0]["generator_entries"] = 2
    _write_rows(raw_path, rows)
    _relink(directory, "raw.jsonl")
    with pytest.raises(ValueError, match="repeated generator entry"):
        aggregate_module.aggregate(blocks)
