"""Synthetic evaluation-runner tests, never real model generation."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import run_release_dialogue as runner


def _argv(tmp_path, *extra):
    return [
        "run_release_dialogue",
        "--mode",
        "registered",
        "--registered-provider",
        "kanana",
        "--dataset",
        str(runner.ROOT / "evals/release_dialogue/reviewed_cases.v1.json"),
        "--dataset-sha256",
        runner.REVIEWED_V1_SHA256,
        "--private-output",
        str(tmp_path / "run"),
        *extra,
    ]


def _ready(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(runner.config, "HF_MODEL_NAME", runner.KANANA_MODEL)
    monkeypatch.setattr(runner.config, "HF_MODEL_REVISION", runner.KANANA_REVISION)
    monkeypatch.setattr(
        runner,
        "provider_preflight",
        lambda: {
            "local_nlu": {"ready_to_attempt_startup": True},
            "registered_scenario_openai": {"ready_to_attempt_request": False},
        },
    )


@pytest.mark.parametrize("failure", ["offline", "revision", "model", "allow_openai"])
def test_kanana_cli_preflight_fails_closed(monkeypatch, tmp_path, failure):
    _ready(monkeypatch)
    extra = []
    if failure == "offline":
        monkeypatch.delenv("HF_HUB_OFFLINE")
    elif failure == "revision":
        monkeypatch.setattr(runner.config, "HF_MODEL_REVISION", "main")
    elif failure == "model":
        monkeypatch.setattr(runner.config, "HF_MODEL_NAME", "another-model")
    else:
        extra = ["--allow-openai"]
    monkeypatch.setattr(sys, "argv", _argv(tmp_path, *extra))
    worker = Mock()
    monkeypatch.setattr(runner.subprocess, "run", worker)
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 2
    worker.assert_not_called()
    assert not (tmp_path / "run").exists()


def test_kanana_worker_does_not_require_openai_credentials(monkeypatch, tmp_path):
    _ready(monkeypatch)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path))
    worker = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(runner.subprocess, "run", worker)
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 0
    worker.assert_called_once()
    assert "--worker" in worker.call_args.args[0]


def test_hash_pins_local_weights():
    runner._verify_kanana_artifacts(
        {"files": {"model.safetensors": {"sha256": runner.KANANA_WEIGHT_SHA256}}}
    )
    with pytest.raises(ValueError, match="weight SHA-256"):
        runner._verify_kanana_artifacts({"files": {"model.safetensors": {"sha256": "changed"}}})


def test_worker_uses_actual_registered_graph_retry_and_restores_bindings(monkeypatch, tmp_path):
    import main
    from llm import client as openai_client
    from llm import huggingface_provider as hf
    from llm.errors import AIProviderUnavailableError
    from services.flow.scenario import graph as registered_graph

    _ready(monkeypatch)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path, "--worker"))
    monkeypatch.setattr(main, "HF_LOCAL_MODEL_ENABLED", False)
    monkeypatch.setattr(hf, "local_model_ready", lambda: True)
    monkeypatch.setattr(
        runner,
        "_metadata",
        lambda *a, **kw: {
            "local_model_artifacts": {
                "files": {"model.safetensors": {"sha256": runner.KANANA_WEIGHT_SHA256}}
            }
        },
    )
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(get_num_threads=lambda: 2))
    model = SimpleNamespace(
        device="synthetic",
        dtype="synthetic",
        generate=Mock(return_value=SimpleNamespace(shape=(1, 13))),
    )
    tokenizer = SimpleNamespace(chat_template="synthetic template")
    monkeypatch.setattr(hf, "load_hf_model", lambda: (tokenizer, model))
    original_generate = model.generate
    original_completion = registered_graph.complete_json_messages
    external = Mock(side_effect=AssertionError("external call must not run"))
    monkeypatch.setattr(openai_client, "_call_openai_sync", external)
    completions = []

    def complete(messages):
        completions.append([dict(message) for message in messages])
        model.generate(input_ids=SimpleNamespace(shape=(1, 10)))
        if len(completions) == 1:
            # The graph still owns JSON validation/retry, and original client aliases
            # cannot bypass the evaluation-only OpenAI guard.
            with pytest.raises(AIProviderUnavailableError):
                openai_client.complete_json_messages([])
            return "invalid JSON"
        return json.dumps({"action": "continue", "response": "가상의 응답", "etiquette_tip": None})

    monkeypatch.setattr(hf, "complete_hf_json", complete)
    runner.main()

    path = tmp_path / "run"
    report = json.loads((path / "result.json").read_text())
    manifest = json.loads((path / "run_manifest.json").read_text())
    runtime = json.loads((path / "local_runtime.json").read_text())
    generation_rows = [
        json.loads(line) for line in (path / "local_generations.jsonl").read_text().splitlines()
    ]
    assert manifest["registered_completion"]["evaluation_only"] is True
    assert report["coverage"]["registered_provider"] == "kanana"
    assert report["coverage"]["evaluated_normal_scenarios"] == 16
    assert report["release_decision"] == "not_evaluated_partial_cohort"
    assert runtime["torch_cpu_threads"] == 2
    assert len(runtime["tokenizer_chat_template_sha256"]) == 64
    assert runtime["device"] == "synthetic"
    assert report["local_generation_accounting"]["generation_attempts"] == 49
    assert report["local_generation_accounting"]["input_tokens_observed"] == 490
    assert report["local_generation_accounting"]["output_tokens_observed"] == 147
    assert report["local_generation_accounting"]["openai_attempts_blocked"] == 1
    assert report["local_generation_accounting"]["external_provider_calls"] == 0
    assert generation_rows[0]["case_id"] == generation_rows[1]["case_id"] == "RD17"
    assert generation_rows[0]["turn"] == generation_rows[1]["turn"] == 1
    raw_completions = [
        json.loads(line)
        for line in (path / "registered_completions.jsonl").read_text().splitlines()
    ]
    assert raw_completions[0]["raw"] == "invalid JSON"
    assert json.loads(raw_completions[1]["raw"])["action"] == "continue"
    assert "messages" not in raw_completions[0]
    assert len(raw_completions) == len(generation_rows)
    assert (path / "registered_completions.jsonl").stat().st_mode & 0o777 == 0o600
    assert len(completions[1]) > len(completions[0])
    assert model.generate is original_generate
    assert registered_graph.complete_json_messages is original_completion
    assert openai_client._call_openai_sync is external
    external.assert_not_called()
