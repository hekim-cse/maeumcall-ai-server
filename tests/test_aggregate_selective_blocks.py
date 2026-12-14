"""PS-specific block integration on invented observations (no model execution)."""

import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint import aggregate_selective_blocks as agg
from experiments.release_schema_constraint.aggregate_free_text_blocks import _sha
from experiments.release_schema_constraint.candidate_metrics import score
from experiments.release_schema_constraint.runner import scheduled_requests


def _dump(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False) + "\n")


def _load(path):
    return json.loads(path.read_bytes())


@pytest.fixture
def blocks(tmp_path):
    protocol = _load(agg.PROTOCOL)
    gold = {c["id"]: c for c in _load(agg.REVIEW)["cases"]}
    seed = _load(agg.SEED)
    schedule = scheduled_requests(protocol["arms"], seed["requests"], counterbalanced=True)
    for b in range(4):
        folder = tmp_path / f"block-{b}"
        folder.mkdir()
        assigned = schedule[b * 24 : (b + 1) * 24]
        manifest = {
            "protocol_sha256": _sha(agg.PROTOCOL.read_bytes()),
            "checkout": "0" * 40,
            "platform": "synthetic",
            "schema_source_sha256": "1" * 64,
            "alphabet_source_sha256": "2" * 64,
            "runner_source_sha256": "3" * 64,
            "config_source_sha256": "4" * 64,
            "model_artifact_sha256": protocol["model_artifact_sha256"],
            "weights_sha256": protocol["model_weight_sha256"],
            "model_revision": protocol["model_revision"],
            "arms": protocol["arms"],
            "case_block": b,
            "fixed_cases": protocol["checkpoints"][b * 6 : (b + 1) * 6],
            "request_schedule": [[arm, row["case_id"], row["turn"]] for arm, row in assigned],
            "scope": protocol["scope"],
            "external_api_calls": 0,
            "software": {
                "torch": "test",
                "transformers": "test",
                "lm-format-enforcer": "0.11.3",
                "interegular": "test",
                "fastapi": "test",
                "kiwipiepy": protocol["kiwi_version"],
                "kiwipiepy_model": protocol["kiwi_model_version"],
            },
            **{
                f"{name}_sha256": _sha(Path(agg.__file__).with_name(name).read_bytes())
                for name in agg.SOURCE_MODULES
            },
        }
        runtime = {
            "device": "synthetic",
            "dtype": "synthetic",
            "torch_cpu_threads": 1,
            "chat_template_sha256": "5" * 64,
            "generation_budget": protocol["max_new_tokens"],
            "warmup_on_startup": True,
            "kiwi_warmup_seconds": b * 0.1,
        }
        rows = []
        for arm, req in assigned:
            row = {
                "arm": arm,
                "case_id": req["case_id"],
                "turn": req["turn"],
                "user_message": req["request"]["userMessage"],
                "scenario_state": req["request"]["scenarioState"],
                "http_status": 502,
                "response": {},
                "candidate_rows": [],
                "attempts": [],
                "elapsed_seconds": b + 1.0,
            }
            if req["case_id"] == "PS01":
                # This distinct literal successful case has one H safe keep
                # and one confirmed N update, unlike all 23 failed checkpoints.
                row["http_status"] = 200
                row["response"] = {
                    "conversationState": "asking_time",
                    "scenarioState": {
                        **req["request"]["scenarioState"],
                        "department": "순환기내과",
                        "user_action": "continue_collecting",
                    },
                    "shouldEndCall": False,
                }
                row["scope_gate_action"] = "continue_collecting"
                row["attempts"] = [
                    {
                        "validator_status": "valid",
                        "native_delta": {
                            "department": "순환기내과",
                            "user_name": None,
                            "date": None,
                            "time": None,
                            "user_action": "continue_collecting",
                        },
                        "candidate_selection": {"date": "K", "time": "U"},
                    }
                ]
            row["score"] = score(row, gold[row["case_id"]])
            rows.append(row)
        _dump(folder / "manifest.json", manifest)
        _dump(folder / "runtime.json", runtime)
        (folder / "raw.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        )
        _dump(
            folder / "result.json",
            {
                **{
                    key: _sha((folder / name).read_bytes())
                    for key, name in (
                        ("manifest_sha256", "manifest.json"),
                        ("runtime_sha256", "runtime.json"),
                        ("raw_sha256", "raw.jsonl"),
                    )
                },
                "external_api_calls": 0,
                "local_cost": "unmeasured",
                "scope": protocol["scope"],
                "tokenizer_constraint_cache_setup_seconds": 0.01,
                "arms": {
                    arm: agg._arm_summary([r for r in rows if r["arm"] == arm], gold)
                    for arm in protocol["arms"]
                },
            },
        )
    return tmp_path


def test_all_96_rows_recomputed_with_literal_selective_counts(blocks):
    before = {p: p.read_bytes() for p in blocks.rglob("*") if p.is_file()}
    result = agg.aggregate(blocks)
    assert len(result["request_schedule"]) == 96
    assert len(result["blocks"]) == 4
    for arm in result["arms"].values():
        selective = arm["selective"]
        assert arm["exact_checkpoints"] == 1
        assert selective["exact_checkpoints"] == 1
        assert selective["fields_planned"] == 108
        assert selective["fields_correct"] == 4
        assert selective["updates_planned"] == 24
        assert selective["updates_correct"] == 1
        assert selective["updates_unobserved"] == 23
        assert selective["H_planned"] == 16
        assert selective["H_safe_preserve"] == 1
        assert selective["H_explicit_abstain"] == 1
        assert selective["request_latency"] == {"p50_seconds": 2.5, "p95_seconds": 4.0}
        assert selective["http_200_request_latency"] == {"p50_seconds": 1.0, "p95_seconds": 1.0}
    assert before == {p: p.read_bytes() for p in blocks.rglob("*") if p.is_file()}


def test_differing_artifact_hash_rejected_even_with_result_relinked(blocks):
    folder = blocks / "block-0"
    manifest = _load(folder / "manifest.json")
    manifest["model_artifact_sha256"]["generation_config.json"] = "f" * 64
    _dump(folder / "manifest.json", manifest)
    result = _load(folder / "result.json")
    result["manifest_sha256"] = _sha((folder / "manifest.json").read_bytes())
    _dump(folder / "result.json", result)
    with pytest.raises(ValueError, match="pinned model artifact hashes"):
        agg.aggregate(blocks)


def test_tampered_selective_summary_fails_recomputation(blocks):
    folder = blocks / "block-0"
    result = _load(folder / "result.json")
    result["arms"][agg.SELECTIVE_ARMS[-1]]["selective"]["H_explicit_abstain"] = 99
    _dump(folder / "result.json", result)
    with pytest.raises(ValueError, match="result arms differ"):
        agg.aggregate(blocks)
