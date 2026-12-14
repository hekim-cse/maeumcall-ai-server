"""Aggregate replays frozen gate journals; all responses here are mocked."""

import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import hierarchy_aggregate as aggregate_module
from experiments.release_schema_constraint import hierarchy_runner as runner


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n")


def _rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def _write_rows(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def _relink(directory, name):
    result = json.loads((directory / "result.json").read_text())
    result[f"{Path(name).stem}_sha256"] = aggregate_module._sha((directory / name).read_bytes())
    _write(directory / "result.json", result)


@pytest.fixture
def blocks(tmp_path):
    protocol = json.loads(runner.PROTOCOL.read_text())
    review = json.loads(runner.REVIEWED.read_text())
    cases = review["cases"]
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
            **aggregate_module._source_hashes(),
            "checkout": "0" * 40,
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
                record.update(input_tokens=100, output_tokens=5, generation_seconds=0.000001)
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

            rows.append(runner.run_case(case, arm, block, complete))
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
    runtime = json.loads(path.read_text())
    runtime["chat_template_sha256"] = "b" * 64
    _write(path, runtime)
    _relink(directory, "runtime.json")
    with pytest.raises(ValueError, match="runtime drift|differs from protocol"):
        aggregate_module.aggregate(blocks)
