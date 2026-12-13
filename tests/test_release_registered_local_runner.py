"""Synthetic evaluation-runner tests, never real model generation."""

from __future__ import annotations

import hashlib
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


@pytest.mark.parametrize("decoding", ["native", "hangul_json_v3"])
def test_worker_uses_actual_registered_graph_retry_and_restores_bindings(
    monkeypatch, tmp_path, decoding
):
    import main
    from llm import client as openai_client
    from llm import huggingface_provider as hf
    from llm.errors import AIProviderUnavailableError
    from services.flow.scenario import graph as registered_graph

    _ready(monkeypatch)
    extra = ["--worker", "--registered-decoding", decoding]
    prefix_objects = []

    if decoding == "hangul_json_v3":
        extra += ["--registered-native-result-dir", str(tmp_path / "native")]
        monkeypatch.setattr(
            runner,
            "_registered_comparison",
            lambda _: {
                "protocol_sha256": "synthetic",
                "native_runtime": {
                    "device": "synthetic",
                    "dtype": "synthetic",
                    "torch_cpu_threads": 2,
                },
                "native_warmup": runner.config.HF_WARMUP_ON_STARTUP,
            },
        )
        from experiments.release_schema_constraint import alphabet

        token_data = object()
        build_tokenizer_data = Mock(return_value=token_data)
        monkeypatch.setitem(
            sys.modules,
            "lmformatenforcer.integrations.transformers",
            SimpleNamespace(build_token_enforcer_tokenizer_data=build_tokenizer_data),
        )

        def prefix(schema, data):
            assert data is token_data
            assert set(schema["required"]) == {"action", "response", "etiquette_tip"}
            assert schema["properties"]["action"]["enum"] == ["continue", "end"]
            value = object()
            prefix_objects.append(value)
            return value

        monkeypatch.setattr(alphabet, "build_hangul_complete_prefix_fn", prefix)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path, *extra))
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
        model.generate(
            input_ids=SimpleNamespace(shape=(1, 10)),
            max_new_tokens=180,
            do_sample=False,
            repetition_penalty=1.05,
        )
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
    assert report["coverage"]["registered_decoding"] == decoding
    assert runtime["registered_decoding"] == decoding
    if decoding == "hangul_json_v3":
        assert manifest["registered_comparison"]["protocol_sha256"] == "synthetic"
        build_tokenizer_data.assert_called_once()
        assert len(prefix_objects) == 49
        assert len(set(prefix_objects)) == 49
        assert all(
            call.kwargs["prefix_allowed_tokens_fn"] is prefix
            for call, prefix in zip(original_generate.call_args_list, prefix_objects, strict=True)
        )
        assert report["local_generation_accounting"]["constraint_setup_counts_missing"] == 0
    else:
        assert not prefix_objects
        assert all(
            "prefix_allowed_tokens_fn" not in call.kwargs
            for call in original_generate.call_args_list
        )
    assert all(
        call.kwargs["max_new_tokens"] == 180
        and call.kwargs["do_sample"] is False
        and call.kwargs["repetition_penalty"] == 1.05
        for call in original_generate.call_args_list
    )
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


def test_constrained_flag_requires_registered_kanana_and_native_evidence(monkeypatch, tmp_path):
    _ready(monkeypatch)
    worker = Mock()
    monkeypatch.setattr(runner.subprocess, "run", worker)
    for extra in (
        ["--registered-decoding", "hangul_json_v3", "--mode", "both"],
        ["--registered-decoding", "hangul_json_v3", "--registered-provider", "openai"],
        ["--registered-decoding", "hangul_json_v3"],
    ):
        monkeypatch.setattr(sys, "argv", _argv(tmp_path, *extra))
        with pytest.raises(SystemExit) as exc:
            runner.main()
        assert exc.value.code == 2
    worker.assert_not_called()


def test_native_comparison_hash_and_unchanged_service_binding(monkeypatch, tmp_path):
    native = tmp_path / "native"
    native.mkdir()
    mutable_runner = str(runner.Path(runner.__file__).relative_to(runner.ROOT))
    source = {"services/fixture.py": "unchanged", mutable_runner: "new-runner"}
    monkeypatch.setattr(runner, "_source_hashes", lambda: source.copy())
    manifest = {
        "dataset_sha256": runner.REVIEWED_V1_SHA256,
        "coverage": {
            "mode": "registered",
            "registered_provider": "kanana",
            "registered_evaluation_only_substitution": True,
            "evaluated_normal_scenarios": 16,
        },
        "service_and_runner_source_sha256": {**source, mutable_runner: "native-runner"},
    }
    files = {
        "run_manifest.json": manifest,
        "result.json": {
            "planned_dialogues": 16,
            "planned_turns": 48,
            "observations": [
                {"case_id": f"RD{index:02d}", "turn": turn}
                for index in range(17, 33)
                for turn in range(1, 4)
            ],
        },
    }
    for name in runner.REGISTERED_NATIVE_ARTIFACTS:
        (native / name).write_text(json.dumps(files.get(name, {})))
    protocol = {
        "dataset_sha256": runner.REVIEWED_V1_SHA256,
        "model_revision": runner.KANANA_REVISION,
        "model_weight_sha256": runner.KANANA_WEIGHT_SHA256,
        "max_new_tokens": 180,
        "max_attempts": 2,
        "lmfe_version": runner.REGISTERED_LMFE_VERSION,
        "native_artifact_sha256": {
            name: hashlib.sha256((native / name).read_bytes()).hexdigest()
            for name in runner.REGISTERED_NATIVE_ARTIFACTS
        },
        "constraint_source_sha256": {
            name: hashlib.sha256(
                (runner.ROOT / "experiments/release_schema_constraint" / name).read_bytes()
            ).hexdigest()
            for name in ("schema.py", "alphabet.py")
        },
    }
    protocol_path = tmp_path / "protocol.json"
    protocol_path.write_text(json.dumps(protocol))
    monkeypatch.setattr(runner, "REGISTERED_CONSTRAINED_PROTOCOL", protocol_path)
    monkeypatch.setattr(runner.metadata, "version", lambda _: runner.REGISTERED_LMFE_VERSION)
    comparison = runner._registered_comparison(native)
    assert comparison["native_artifact_sha256"] == protocol["native_artifact_sha256"]
    assert len(comparison["protocol_sha256"]) == 64
    source["services/fixture.py"] = "different"
    with pytest.raises(ValueError, match="service or frozen replay source changed"):
        runner._registered_comparison(native)
    source["services/fixture.py"] = "unchanged"
    (native / "raw_dialogue.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="artifact SHA-256 differs"):
        runner._registered_comparison(native)
