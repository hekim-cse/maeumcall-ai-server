"""Synthetic evaluation-runner tests, never real model generation."""

from __future__ import annotations

import hashlib
import json
import sys
from contextlib import nullcontext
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


@pytest.mark.parametrize(
    ("decoding", "mode", "parser_failure"),
    [
        ("native", "registered", False),
        ("hangul_json_v3", "registered", False),
        ("hangul_json_v3", "registered", True),
        ("native", "both", False),
    ],
)
def test_worker_uses_actual_registered_graph_retry_and_restores_bindings(
    monkeypatch, tmp_path, decoding, mode, parser_failure
):
    import main
    from llm import client as openai_client
    from llm import huggingface_provider as hf
    from llm.errors import AIProviderUnavailableError
    from services.flow.scenario import graph as registered_graph

    _ready(monkeypatch)
    extra = ["--worker", "--registered-decoding", decoding, "--mode", mode]
    prefix_objects = []
    parser_failures = []
    packages = {"torch": "synthetic", "transformers": "synthetic"}
    artifacts = {
        "files": {
            "model.safetensors": {"sha256": runner.KANANA_WEIGHT_SHA256},
            "tokenizer.json": {"sha256": "synthetic"},
        }
    }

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
                "native_packages": packages,
                "native_local_model_artifacts": artifacts,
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
            if parser_failure and len(prefix_objects) == 8 and not parser_failures:
                parser_failures.append(True)
                raise ValueError("synthetic parser setup failure")
            value = object()
            prefix_objects.append(value)
            return value

        monkeypatch.setattr(alphabet, "build_hangul_complete_prefix_fn", prefix)
    monkeypatch.setattr(sys, "argv", _argv(tmp_path, *extra))
    monkeypatch.setattr(main, "HF_LOCAL_MODEL_ENABLED", False)
    monkeypatch.setattr(hf, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(hf, "local_model_ready", lambda: True)
    monkeypatch.setattr(
        runner,
        "_metadata",
        lambda *a, **kw: {
            "runtime": {"packages": packages},
            "local_model_artifacts": artifacts,
        },
    )
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(get_num_threads=lambda: 2, no_grad=nullcontext)
    )

    class Encoded(dict):
        def to(self, device):
            assert device == "synthetic"
            return self

    class Generated(list):
        shape = (1, 13)

    model = SimpleNamespace(
        device="synthetic",
        dtype="synthetic",
        generate=Mock(return_value=Generated([list(range(13))])),
    )
    tokenizer = Mock(chat_template="synthetic template", eos_token_id=2)
    tokenizer.return_value = Encoded(input_ids=SimpleNamespace(shape=(1, 10)))
    completions = []

    def chat_template(messages, *, tokenize, add_generation_prompt):
        assert tokenize is False and add_generation_prompt is True
        completions.append([dict(message) for message in messages])
        return "synthetic prompt"

    tokenizer.apply_chat_template.side_effect = chat_template
    monkeypatch.setattr(hf, "load_hf_model", lambda *args, **kwargs: (tokenizer, model))
    original_generate = model.generate
    original_completion = registered_graph.complete_json_messages
    # Isolate retry accounting from server-only farewell handling.
    monkeypatch.setattr(registered_graph, "has_explicit_farewell", lambda _, **kwargs: False)
    external = Mock(side_effect=AssertionError("external call must not run"))
    monkeypatch.setattr(openai_client, "_call_openai_sync", external)
    valid = {"action": "continue", "response": "가상의 응답", "etiquette_tip": None}
    invalid_enum = json.dumps({**valid, "action": "pause"})
    blank_response = json.dumps({**valid, "response": "   "})
    scripted = iter(
        [
            "invalid JSON",  # RD17 T1 retry succeeds.
            json.dumps(valid),
            invalid_enum,  # RD17 T2 retry succeeds.
            json.dumps(valid),
            blank_response,  # RD17 T3 retry succeeds.
            json.dumps(valid),
            invalid_enum,  # RD18 T1 both attempts fail; T2/T3 not executed.
            blank_response,
        ]
    )

    registered_completions = []

    def decode(tokens, *, skip_special_tokens):
        assert list(tokens) == [10, 11, 12]
        assert skip_special_tokens is True
        if "etiquette_tip" not in completions[-1][0]["content"]:
            # The detailed graph has a different output contract. Deliberately
            # fail it here, but count its actual native generation separately.
            return "invalid detailed JSON"
        registered_completions.append(completions[-1])
        if len(registered_completions) == 1:
            # Alias calls cannot bypass the evaluation-only OpenAI guard.
            with pytest.raises(AIProviderUnavailableError):
                openai_client.complete_json_messages([])
        return next(scripted, json.dumps(valid))

    tokenizer.decode.side_effect = decode
    # hf.complete_hf_json stays real: only the tokenizer and model are faked.
    runner.main()

    path = tmp_path / "run"
    report = json.loads((path / "result.json").read_text())
    manifest = json.loads((path / "run_manifest.json").read_text())
    runtime = json.loads((path / "local_runtime.json").read_text())
    generation_rows = [
        json.loads(line) for line in (path / "local_generations.jsonl").read_text().splitlines()
    ]
    assert manifest["registered_completion"]["evaluation_only"] is True
    assert manifest["local_generation_accounting"]["scope"] == mode
    assert ("generation_accounting" in manifest["registered_completion"]) == (mode == "registered")
    assert report["coverage"]["registered_provider"] == "kanana"
    assert report["coverage"]["registered_decoding"] == decoding
    assert runtime["registered_decoding"] == decoding
    expected_registered_generations = 47 if parser_failure else 50
    expected_registered_wrapper_calls = expected_registered_generations + int(parser_failure)
    if decoding == "hangul_json_v3":
        assert manifest["registered_comparison"]["protocol_sha256"] == "synthetic"
        build_tokenizer_data.assert_called_once()
        assert len(prefix_objects) == expected_registered_generations
        assert len(set(prefix_objects)) == expected_registered_generations
        assert all(
            call.kwargs["prefix_allowed_tokens_fn"] is prefix
            for call, prefix in zip(original_generate.call_args_list, prefix_objects, strict=True)
        )
        assert report["local_generation_accounting"]["constraint_setup_counts_missing"] == int(
            parser_failure
        )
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
    assert report["coverage"]["evaluated_normal_scenarios"] == (32 if mode == "both" else 16)
    assert report["release_decision"] == (
        "not_evaluated_pending_manual_semantic_review_and_release_gates"
        if mode == "both"
        else "not_evaluated_partial_cohort"
    )
    assert runtime["torch_cpu_threads"] == 2
    assert len(runtime["tokenizer_chat_template_sha256"]) == 64
    assert runtime["device"] == "synthetic"
    accounting = report["local_generation_accounting"]
    registered = accounting["by_mode"]["registered"]
    assert accounting["generation_attempts"] == original_generate.call_count
    assert accounting["generation_wrapper_calls"] == len(generation_rows)
    assert registered["generation_attempts"] == expected_registered_generations
    assert registered["generation_wrapper_calls"] == expected_registered_wrapper_calls
    assert registered["input_tokens_observed"] == 10 * expected_registered_generations
    assert registered["output_tokens_observed"] == 3 * expected_registered_generations
    assert accounting["openai_attempts_blocked"] == 1
    assert accounting["external_provider_calls"] == 0
    assert registered["output_token_counts_missing"] == 0
    assert registered["pre_generation_failures"] == int(parser_failure)
    registered_rows = [r for r in generation_rows if r["mode"] == "registered"]
    assert registered_rows[0]["case_id"] == registered_rows[1]["case_id"] == "RD17"
    assert registered_rows[0]["turn"] == registered_rows[1]["turn"] == 1
    if parser_failure:
        failed = [r for r in registered_rows if not r["model_generate_entered"]]
        assert len(failed) == 1
        assert failed[0]["case_id"] == "RD19" and failed[0]["turn"] == 1
        assert failed[0]["status"] == "failed" and failed[0]["output_tokens"] is None
    if mode == "both":
        assert set(accounting["by_mode"]) == {"detailed", "registered"}
        detailed = accounting["by_mode"]["detailed"]
        assert detailed["generation_attempts"] > 0
        assert all(r["mode"] == "detailed" for r in generation_rows if r not in registered_rows)
        assert accounting["generation_attempts"] == (
            detailed["generation_attempts"] + registered["generation_attempts"]
        )
        assert accounting["input_tokens_observed"] == (
            detailed["input_tokens_observed"] + registered["input_tokens_observed"]
        )
    else:
        assert set(accounting["by_mode"]) == {"registered"}
    private = path / "detailed_completions.jsonl"
    if mode == "both":
        assert private.stat().st_mode & 0o777 == 0o600
        records = [json.loads(line) for line in private.read_text().splitlines()]
        assert len(records) == detailed["generation_attempts"]
        assert all(r["raw"] == "invalid detailed JSON" and r["mode"] == "detailed" for r in records)
        assert all(set(r) == {"raw", "case_id", "turn", "mode"} for r in records)
    else:
        assert not private.exists()
    raw_completions = [
        json.loads(line)
        for line in (path / "registered_completions.jsonl").read_text().splitlines()
    ]
    assert raw_completions[0]["raw"] == "invalid JSON"
    assert json.loads(raw_completions[1]["raw"])["action"] == "continue"
    assert "messages" not in raw_completions[0]
    assert len(raw_completions) == len(registered_rows)
    assert (path / "registered_completions.jsonl").stat().st_mode & 0o777 == 0o600
    assert len(registered_completions[1]) > len(registered_completions[0])
    observations = {(row["case_id"], row["turn"]): row for row in report["observations"]}
    for turn in (1, 2, 3):
        assert observations["RD17", turn]["http_status"] == 200
        assert observations["RD17", turn]["outcome"] == "valid_response"
    assert observations["RD18", 1]["http_status"] == 502
    assert observations["RD18", 1]["error_code"] == "AI_RESPONSE_VALIDATION_FAILED"
    for turn in (2, 3):
        assert observations["RD18", turn]["outcome"] == "unexecuted"
    raw_dialogue = [
        json.loads(line) for line in (path / "raw_dialogue.jsonl").read_text().splitlines()
    ]
    first_response = next(
        row["response"] for row in raw_dialogue if row["case_id"] == "RD17" and row["turn"] == 1
    )
    assert first_response["response"] == "가상의 응답"
    assert "unknown_key" not in json.dumps(first_response)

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


@pytest.mark.parametrize("mismatch", ["package", "tokenizer"])
def test_constrained_environment_mismatch_stops_before_app_startup(monkeypatch, tmp_path, mismatch):
    import fastapi.testclient

    _ready(monkeypatch)
    monkeypatch.setattr(
        sys,
        "argv",
        _argv(
            tmp_path,
            "--worker",
            "--registered-decoding",
            "hangul_json_v3",
            "--registered-native-result-dir",
            str(tmp_path / "native"),
        ),
    )
    packages = {"torch": "fixed", "transformers": "fixed"}
    artifacts = {
        "files": {
            "model.safetensors": {"sha256": runner.KANANA_WEIGHT_SHA256},
            "tokenizer.json": {"sha256": "fixed"},
        }
    }
    monkeypatch.setattr(
        runner,
        "_registered_comparison",
        lambda _: {
            "native_packages": packages,
            "native_local_model_artifacts": artifacts,
            "native_warmup": runner.config.HF_WARMUP_ON_STARTUP,
        },
    )
    current = {
        "runtime": {"packages": packages},
        "local_model_artifacts": artifacts,
    }
    if mismatch == "package":
        current["runtime"] = {"packages": {**packages, "transformers": "changed"}}
    else:
        current["local_model_artifacts"] = {
            "files": {**artifacts["files"], "tokenizer.json": {"sha256": "changed"}}
        }
    monkeypatch.setattr(runner, "_metadata", lambda *a, **kw: current)
    client = Mock(side_effect=AssertionError("app startup must not run"))
    monkeypatch.setattr(fastapi.testclient, "TestClient", client)
    with pytest.raises(ValueError, match="differ.*native registered arm"):
        runner.main()
    client.assert_not_called()
    assert not (tmp_path / "run").exists()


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
        "runtime": {"packages": {"torch": "fixed", "transformers": "fixed"}},
        "local_model_artifacts": {
            "files": {
                "model.safetensors": {"sha256": runner.KANANA_WEIGHT_SHA256},
                "tokenizer.json": {"sha256": "fixed"},
            }
        },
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
    assert comparison["native_packages"] == manifest["runtime"]["packages"]
    assert comparison["native_local_model_artifacts"] == manifest["local_model_artifacts"]
    runner._verify_registered_comparison_environment(manifest, comparison)
    mismatched_packages = {**manifest, "runtime": {"packages": {"torch": "changed"}}}
    with pytest.raises(ValueError, match="runtime package versions differ"):
        runner._verify_registered_comparison_environment(mismatched_packages, comparison)
    mismatched_tokenizer = {
        **manifest,
        "local_model_artifacts": {
            "files": {
                **manifest["local_model_artifacts"]["files"],
                "tokenizer.json": {"sha256": "changed"},
            }
        },
    }
    with pytest.raises(ValueError, match="local model snapshot artifacts differ"):
        runner._verify_registered_comparison_environment(mismatched_tokenizer, comparison)
    source["services/fixture.py"] = "different"
    with pytest.raises(ValueError, match="service or frozen replay source changed"):
        runner._registered_comparison(native)
    source["services/fixture.py"] = "unchanged"
    (native / "raw_dialogue.jsonl").write_text("changed")
    with pytest.raises(ValueError, match="artifact SHA-256 differs"):
        runner._registered_comparison(native)
