"""Evaluate frozen 32-scenario dialogue scripts via the unmodified /chat route.

Preflight is read-only and never sends model requests. Execution requires an
adopted, hash-pinned dataset and the selected providers. Registered Kanana is
an evaluation-only completion substitution; the production graph is unchanged.
Raw dialogue text and responses remain outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import logging
import os
import platform
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any
from unittest.mock import patch

from core import config
from evals.release_dialogue.runner import (
    DraftDataset,
    load_frozen_dataset,
    replay_dialogue,
    summarize,
    validate_coverage,
)
from services.flow.registry import FLOW_REGISTRY

ROOT = Path(__file__).resolve().parents[1]
FRESH_GN_SHA256 = "75b3a5bd9d184381b91c2fe826066b440349c5f2b6f8831259420c529148b848"
REVIEWED_V1_SHA256 = "5a82bf4a8cc77e7ef514bb3008c90f4b59802079254169911369f776d54d84a3"
CATALOG_V1_SHA256 = "e65b30d5e27df489d8c87b2d91080f715e064d4d4c6d8c82bb6066b314c96f32"
KANANA_MODEL = "kakaocorp/kanana-1.5-2.1b-instruct-2505"
KANANA_REVISION = "7df4bc35ccd610e451809d7106e1c3cf82bfd44c"
KANANA_WEIGHT_SHA256 = "9a9d12e01656388e49114191ab235b8bec3b2214264341732798c698f0dd039f"
REGISTERED_CONSTRAINED_PROTOCOL = (
    ROOT / "evals/release_dialogue/registered_kanana_constrained_protocol.v1.json"
)
REGISTERED_LMFE_VERSION = "0.11.3"
REGISTERED_NATIVE_ARTIFACTS = (
    "run_manifest.json",
    "raw_dialogue.jsonl",
    "result.json",
    "registered_completions.jsonl",
    "local_generations.jsonl",
    "local_runtime.json",
)


def _catalog_digest() -> str:
    path = Path(
        os.getenv("RESERVATION_AVAILABILITY_CATALOG_PATH")
        or ROOT / "data/reservation_availability_catalog.json"
    ).expanduser()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _complete_snapshot(snapshot: Path) -> bool:
    """A cache directory alone is not proof that its weight download finished."""

    def populated(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 0

    if not all(
        populated(snapshot / name)
        for name in ("config.json", "tokenizer_config.json", "tokenizer.json")
    ):
        return False
    if any(populated(snapshot / name) for name in ("model.safetensors", "pytorch_model.bin")):
        return True
    for index in ("model.safetensors.index.json", "pytorch_model.bin.index.json"):
        if populated(snapshot / index):
            try:
                weights = set(json.loads((snapshot / index).read_bytes())["weight_map"].values())
            except (OSError, KeyError, AttributeError, TypeError, ValueError):
                return False
            if weights and all(
                isinstance(name, str) and Path(name).name == name and populated(snapshot / name)
                for name in weights
            ):
                return True
    return False


def _local_model_snapshot() -> Path:
    """Resolve the same local directory or cached Hub ID as the runtime loader."""
    local = Path(config.HF_MODEL_NAME)
    if local.is_dir():
        return local.resolve()
    from huggingface_hub import snapshot_download

    return Path(
        snapshot_download(
            repo_id=config.HF_MODEL_NAME, revision=config.HF_MODEL_REVISION, local_files_only=True
        )
    )


def provider_preflight() -> dict[str, Any]:
    missing = [
        name
        for name in ("torch", "transformers", "huggingface_hub", "accelerate")
        if importlib.util.find_spec(name) is None
    ]
    cached = False
    if not missing:
        try:
            # A local-only lookup never downloads model weights.
            cached = _complete_snapshot(_local_model_snapshot())
        except (OSError, ValueError):
            cached = False
    alternate_openai = bool(os.environ.get("OPENAI_BASE_URL"))
    openai_sdk = importlib.util.find_spec("openai") is not None
    return {
        "local_nlu": {
            "enabled": config.HF_LOCAL_MODEL_ENABLED,
            "local_files_only": config.HF_LOCAL_FILES_ONLY,
            "model": config.HF_MODEL_NAME,
            "revision": config.HF_MODEL_REVISION,
            "missing_packages": missing,
            "cached_snapshot": cached,
            "ready_to_attempt_startup": bool(
                config.HF_LOCAL_MODEL_ENABLED
                and config.HF_LOCAL_FILES_ONLY
                and not missing
                and cached
            ),
        },
        "registered_scenario_openai": {
            "sdk_available": openai_sdk,
            "credential_configured": bool(config.OPENAI_API_KEY),
            "alternate_endpoint_configured": alternate_openai,
            "model": config.OPENAI_MODEL,
            "ready_to_attempt_request": bool(
                openai_sdk and config.OPENAI_API_KEY and not alternate_openai
            ),
        },
        "model_calls": 0,
    }


def _kanana_preflight(preflight: dict) -> dict:
    offline = os.getenv("HF_HUB_OFFLINE", "").strip().lower() in {"1", "true", "yes", "on"}
    pinned = config.HF_MODEL_NAME == KANANA_MODEL and config.HF_MODEL_REVISION == KANANA_REVISION
    return {
        "provider": "kanana",
        "evaluation_only": True,
        "hf_hub_offline": offline,
        "pinned_model": pinned,
        "ready_to_attempt_request": bool(
            offline and pinned and preflight["local_nlu"]["ready_to_attempt_startup"]
        ),
    }


def _source_hashes() -> dict[str, str]:
    paths = [
        ROOT / "main.py",
        ROOT / "requirements.txt",
        ROOT / "requirements-ml.txt",
    ]
    for directory in ("core", "llm", "routes", "schemas", "services", "evals/release_dialogue"):
        paths.extend((ROOT / directory).rglob("*.py"))
    for directory in ("data/prompts", "data/scenario"):
        paths.extend(path for path in (ROOT / directory).rglob("*") if path.is_file())
    paths.append(Path(__file__))
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(set(paths))
    }


def _local_model_artifacts(preflight: dict) -> dict | None:
    if not preflight["local_nlu"]["ready_to_attempt_startup"]:
        return None
    import torch

    snapshot = _local_model_snapshot()
    files = {}
    for path in sorted(snapshot.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                files[str(path.relative_to(snapshot))] = {
                    "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
                    "bytes": path.stat().st_size,
                }
    return {
        "files": files,
        "mps_available": torch.backends.mps.is_available(),
        "cuda_available": torch.cuda.is_available(),
    }


def _metadata(preflight: dict, digest: str, *, catalog_digest: str | None) -> dict:
    versions = {}
    for name in (
        "fastapi",
        "starlette",
        "httpx",
        "pydantic",
        "langgraph",
        "openai",
        "torch",
        "transformers",
        "huggingface_hub",
        "accelerate",
    ):
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return {
        "created_at_utc": datetime.now(UTC).isoformat(),
        "dataset_sha256": digest,
        "service_checkout_head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "service_and_runner_source_sha256": _source_hashes(),
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "packages": versions,
        },
        "preflight": preflight,
        "local_model_artifacts": _local_model_artifacts(preflight),
        "inference_configuration": {
            "hf_dtype": config.HF_MODEL_DTYPE,
            "hf_cpu_threads": config.HF_CPU_THREADS,
            "hf_warmup_on_startup": config.HF_WARMUP_ON_STARTUP,
            "openai_timeout": config.OPENAI_TIMEOUT,
            "reservation_catalog_sha256": catalog_digest,
        },
        "measurement_scope": "FastAPI ASGI /chat including provider inference; excludes network hops, mobile, TTS and deployment",
        "latency_quantile": "nearest rank",
        "retry_policy": "no runner retries; existing service provider and validation retry policy unchanged",
        "model_provenance": "configured HF revision and OpenAI model ID; OpenAI service revision is not independently pinned",
    }


def _verify_kanana_artifacts(local_artifacts: dict | None) -> None:
    files = (local_artifacts or {}).get("files", {})
    if files.get("model.safetensors", {}).get("sha256") != KANANA_WEIGHT_SHA256:
        raise ValueError("cached Kanana model weight SHA-256 differs from frozen revision")


def _registered_comparison(native_result_dir: Path) -> dict:
    """Verify the frozen native run and unchanged service paths before requests."""
    native_result_dir = native_result_dir.resolve()
    if native_result_dir == ROOT or native_result_dir.is_relative_to(ROOT):
        raise ValueError("native comparison result must be private and outside the repository")
    raw_protocol = REGISTERED_CONSTRAINED_PROTOCOL.read_bytes()
    protocol = json.loads(raw_protocol)
    if (
        protocol["dataset_sha256"] != REVIEWED_V1_SHA256
        or protocol["model_revision"] != KANANA_REVISION
        or protocol["model_weight_sha256"] != KANANA_WEIGHT_SHA256
        or protocol["max_new_tokens"] != 180
        or protocol["max_attempts"] != 2
        or protocol["lmfe_version"] != REGISTERED_LMFE_VERSION
    ):
        raise ValueError("registered constrained protocol configuration differs")
    hashes = protocol["native_artifact_sha256"]
    if set(hashes) != set(REGISTERED_NATIVE_ARTIFACTS):
        raise ValueError("registered native hash set differs")
    for name in REGISTERED_NATIVE_ARTIFACTS:
        path = native_result_dir / name
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[name]:
                raise ValueError(f"native comparison artifact SHA-256 differs: {name}")
    manifest = json.loads((native_result_dir / "run_manifest.json").read_bytes())
    result = json.loads((native_result_dir / "result.json").read_bytes())
    coverage = manifest.get("coverage", {})
    expected_turns = {(f"RD{index:02d}", turn) for index in range(17, 33) for turn in range(1, 4)}
    observed_turns = {(row["case_id"], row["turn"]) for row in result.get("observations", [])}
    if (
        observed_turns != expected_turns
        or manifest.get("dataset_sha256") != REVIEWED_V1_SHA256
        or coverage.get("mode") != "registered"
        or coverage.get("registered_provider") != "kanana"
        or coverage.get("registered_decoding", "native") != "native"
        or not coverage.get("registered_evaluation_only_substitution")
        or coverage.get("evaluated_normal_scenarios") != 16
        or result.get("planned_dialogues") != 16
        or result.get("planned_turns") != 48
        or len(result.get("observations", [])) != 48
    ):
        raise ValueError("native comparison is not the frozen full registered cohort")
    current_hashes = _source_hashes()
    previous_hashes = manifest["service_and_runner_source_sha256"]
    mutable_runner = str(Path(__file__).relative_to(ROOT))
    actual_service = {key: value for key, value in current_hashes.items() if key != mutable_runner}
    expected_service = {
        key: value for key, value in previous_hashes.items() if key != mutable_runner
    }
    if actual_service != expected_service:
        raise ValueError("service or frozen replay source changed since the native run")
    schema_hashes = {
        name: hashlib.sha256(
            (ROOT / "experiments/release_schema_constraint" / name).read_bytes()
        ).hexdigest()
        for name in ("schema.py", "alphabet.py")
    }
    if protocol["constraint_source_sha256"] != schema_hashes:
        raise ValueError("registered constraint source differs from the frozen protocol")
    if metadata.version("lm-format-enforcer") != REGISTERED_LMFE_VERSION:
        raise ValueError("registered constraint requires pinned LMFE 0.11.3")
    return {
        "protocol_sha256": hashlib.sha256(raw_protocol).hexdigest(),
        "native_artifact_sha256": hashes,
        "constraint_source_sha256": schema_hashes,
        "lmfe_version": REGISTERED_LMFE_VERSION,
        "native_runtime": json.loads((native_result_dir / "local_runtime.json").read_bytes()),
        "native_packages": manifest["runtime"]["packages"],
        "native_local_model_artifacts": manifest["local_model_artifacts"],
        "native_warmup": manifest.get("inference_configuration", {}).get("hf_warmup_on_startup"),
        "pairing_unit": "dialogue; actual returned history may differ after the first turn",
    }


def _verify_registered_comparison_environment(manifest: dict, comparison: dict) -> None:
    """Fail before startup or chat if the pinned native environment differs."""
    if manifest["runtime"]["packages"] != comparison["native_packages"]:
        raise ValueError("runtime package versions differ from native registered arm")
    if manifest["local_model_artifacts"] != comparison["native_local_model_artifacts"]:
        raise ValueError("local model snapshot artifacts differ from native registered arm")


def _generation_summary(rows: list[dict], *, constrained: bool) -> dict:
    """Count model entries, not failed pre-generation parser preparations."""
    entered = [row for row in rows if row["model_generate_entered"]]
    return {
        "generation_wrapper_calls": len(rows),
        "pre_generation_failures": len(rows) - len(entered),
        "generation_attempts": len(entered),
        "completed_generations": sum(row["status"] == "completed" for row in entered),
        "input_tokens_observed": sum(row["input_tokens"] or 0 for row in entered),
        "output_tokens_observed": sum(row["output_tokens"] or 0 for row in entered),
        "input_token_counts_missing": sum(row["input_tokens"] is None for row in entered),
        "output_token_counts_missing": sum(row["output_tokens"] is None for row in entered),
        "constraint_setup_seconds_observed": (
            sum(row["constraint_setup_seconds"] or 0 for row in rows) if constrained else None
        ),
        "constraint_setup_counts_missing": (
            sum(row["constraint_setup_seconds"] is None for row in rows) if constrained else None
        ),
    }


def _runtime_metadata(tokenizer, model) -> dict:
    import torch

    return {
        "device": str(model.device),
        "dtype": str(model.dtype),
        "torch_cpu_threads": torch.get_num_threads(),
        "tokenizer_chat_template_sha256": hashlib.sha256(
            json.dumps(tokenizer.chat_template, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        "max_new_tokens": 180,
        "do_sample": False,
        "repetition_penalty": 1.05,
    }


def _private_directory(path: Path) -> Path:
    path = path.resolve()
    # A separate directory prevents accidental raw transcript publication.
    if path == ROOT or path.is_relative_to(ROOT):
        raise ValueError("private output must be outside the repository")
    path.mkdir(mode=0o700, parents=False, exist_ok=False)
    return path


def _private_file(path: Path):
    return os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    )


def _write_report(path: Path, data: Any) -> None:
    with _private_file(path) as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument(
        "--validate-draft",
        type=Path,
        help="Validate unreviewed draft structure/coverage only, never invoke models",
    )
    parser.add_argument("--mode", choices=("both", "detailed", "registered"), default="both")
    parser.add_argument(
        "--registered-provider",
        choices=("openai", "kanana"),
        default="openai",
        help="Registered scenario completion provider; Kanana is evaluation-only",
    )
    parser.add_argument(
        "--registered-decoding",
        choices=("native", "hangul_json_v3"),
        default="native",
        help="Kanana registered evaluation-only decoding arm; native is the baseline",
    )
    parser.add_argument(
        "--registered-native-result-dir",
        type=Path,
        help="Private frozen native result required by the constrained comparison arm",
    )
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--dataset-sha256")
    parser.add_argument("--private-output", type=Path)
    parser.add_argument(
        "--run-timeout-seconds",
        type=int,
        default=3600,
        help="Hard wall-clock limit for the complete worker process; no timeout retries",
    )
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--allow-openai",
        action="store_true",
        help="Explicitly allow actual API requests (may incur provider charges)",
    )
    args = parser.parse_args()
    if args.registered_provider == "kanana" and args.allow_openai:
        parser.error("--allow-openai cannot be used with --registered-provider kanana")
    constrained = args.registered_decoding == "hangul_json_v3"
    if constrained and (args.registered_provider != "kanana" or args.mode != "registered"):
        parser.error("hangul_json_v3 requires registered-only Kanana evaluation")
    if not constrained and args.registered_native_result_dir is not None:
        parser.error("native comparison result is only accepted in the constrained arm")
    if args.preflight:
        providers = provider_preflight()
        providers["registered_scenario_kanana"] = _kanana_preflight(providers)
        providers["selected_registered_provider"] = args.registered_provider
        providers["selected_registered_decoding"] = args.registered_decoding
        print(json.dumps(providers, ensure_ascii=False, indent=2))
        return
    if args.validate_draft:
        draft = DraftDataset.model_validate_json(args.validate_draft.read_bytes())
        validate_coverage(
            draft, {key: registration.mode.value for key, registration in FLOW_REGISTRY.items()}
        )
        print(
            json.dumps(
                {
                    "status": "unreviewed",
                    "normal_scenarios": len(
                        {case.scenario_key for case in draft.cases if case.kind == "normal"}
                    ),
                    "cases": len(draft.cases),
                    "model_calls": 0,
                }
            )
        )
        return
    if not args.dataset or not args.dataset_sha256 or not args.private_output:
        parser.error("dataset, dataset-sha256, and private-output are required")
    uses_registered = args.mode != "detailed"
    kanana_registered = uses_registered and args.registered_provider == "kanana"
    if uses_registered and args.registered_provider == "openai" and not args.allow_openai:
        parser.error("--allow-openai is required to perform actual registered scenario requests")
    if args.dataset_sha256 == FRESH_GN_SHA256:
        if args.mode != "both" or not kanana_registered or constrained or args.allow_openai:
            parser.error("GN requires both cohorts, native Kanana and no external provider")
    elif args.dataset_sha256 != REVIEWED_V1_SHA256:
        parser.error("this G1 protocol requires the reviewed v1 dataset digest")
    if constrained and args.registered_native_result_dir is None:
        parser.error("the constrained arm requires --registered-native-result-dir")
    comparison = None
    if constrained:
        try:
            comparison = _registered_comparison(args.registered_native_result_dir)
            if comparison["native_warmup"] != config.HF_WARMUP_ON_STARTUP:
                raise ValueError("local warmup setting differs from native registered arm")
        except (OSError, ValueError, KeyError, TypeError, metadata.PackageNotFoundError) as exc:
            parser.error(str(exc))
    if args.run_timeout_seconds < 1:
        parser.error("run timeout must be positive")
    dataset = load_frozen_dataset(args.dataset, args.dataset_sha256)
    validate_coverage(
        dataset, {key: registration.mode.value for key, registration in FLOW_REGISTRY.items()}
    )
    try:
        catalog_digest = None if args.mode == "registered" else _catalog_digest()
    except OSError:
        parser.error("required reservation catalog is unavailable")
    if catalog_digest is not None and catalog_digest != CATALOG_V1_SHA256:
        parser.error("reservation catalog differs from the G1 frozen catalog")
    preflight = provider_preflight()
    preflight["registered_scenario_kanana"] = _kanana_preflight(preflight)
    preflight["selected_registered_provider"] = (
        args.registered_provider if uses_registered else None
    )
    needs_local_startup = (
        args.mode != "registered" or config.HF_LOCAL_MODEL_ENABLED or kanana_registered
    )
    needs_openai = uses_registered and args.registered_provider == "openai"
    if (
        (needs_local_startup and not preflight["local_nlu"]["ready_to_attempt_startup"])
        or (
            needs_openai and not preflight["registered_scenario_openai"]["ready_to_attempt_request"]
        )
        or (
            kanana_registered
            and not preflight["registered_scenario_kanana"]["ready_to_attempt_request"]
        )
    ):
        print(json.dumps(preflight, ensure_ascii=False, indent=2))
        parser.error("live providers are not configured; no model requests were sent")
    cases = [case for case in dataset.cases if args.mode == "both" or case.mode == args.mode]
    omitted = [case for case in dataset.cases if case not in cases]
    coverage = {
        "mode": args.mode,
        "registered_provider": args.registered_provider if uses_registered else None,
        "registered_decoding": args.registered_decoding if uses_registered else None,
        "registered_evaluation_only_substitution": kanana_registered,
        "full_dataset": not omitted,
        "evaluated_normal_scenarios": len(
            {case.scenario_key for case in cases if case.kind == "normal"}
        ),
        "omitted_scenarios": sorted(
            {case.scenario_key for case in omitted if case.kind == "normal"}
        ),
        "omitted_case_ids": [case.id for case in omitted],
        "omitted_dialogues": len(omitted),
        "omitted_turns": sum(len(case.turns) for case in omitted),
    }
    if not args.worker:
        output = args.private_output.resolve()
        if (
            output.exists()
            or output == ROOT
            or output.is_relative_to(ROOT)
            or not output.parent.is_dir()
        ):
            parser.error(
                "private output must be a new directory outside the repository with existing parent"
            )
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "scripts.run_release_dialogue", *sys.argv[1:], "--worker"],
                timeout=args.run_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            if not output.exists():
                _private_directory(output)
            marker = output / "attempt_status.json"
            pending = None
            if marker.exists():
                try:
                    status = json.loads(marker.read_bytes())
                    if status.get("status") == "running":
                        pending = status
                except (OSError, ValueError):
                    pass
            _write_report(
                output / "interrupted.json",
                {
                    "reason": "worker_hard_timeout",
                    "timeout_seconds": args.run_timeout_seconds,
                    "timed_out_attempt": pending,
                    "complete": False,
                    "selected_cohort_complete": False,
                    "release_decision": "not_evaluated_interrupted",
                },
            )
            parser.exit(
                124,
                "Evaluation worker timed out; private partial journal retained; no score was issued.\n",
            )
        raise SystemExit(completed.returncode)
    manifest = _metadata(preflight, args.dataset_sha256, catalog_digest=catalog_digest)
    if kanana_registered:
        _verify_kanana_artifacts(manifest["local_model_artifacts"])
        manifest["model_provenance"] = "frozen local Kanana weights; no OpenAI generation permitted"
        manifest["registered_completion"] = {
            "provider": "kanana",
            "evaluation_only": True,
            "decoding": args.registered_decoding,
            "runtime_record": "local_runtime.json",
            "registered_completion_journal": "registered_completions.jsonl",
        }
        if args.mode == "both":
            manifest["detailed_completion_journal"] = "detailed_completions.jsonl"
        manifest["local_generation_accounting"] = {
            "journal": "local_generations.jsonl",
            "scope": args.mode,
            "row_mode_field": "mode",
        }
        if args.mode == "registered":
            manifest["registered_completion"]["generation_accounting"] = "local_generations.jsonl"
        if constrained:
            _verify_registered_comparison_environment(manifest, comparison)
            manifest["registered_comparison"] = comparison
    output = _private_directory(args.private_output)
    _write_report(
        output / "run_manifest.json",
        manifest | {"coverage": coverage, "run_timeout_seconds": args.run_timeout_seconds},
    )
    # Import the real application and run its natural startup path only after all gates.
    from fastapi.testclient import TestClient

    from llm import client as openai_client
    from llm.errors import AIProviderUnavailableError
    from llm.huggingface_provider import complete_hf_json, load_hf_model, local_model_ready
    from main import app
    from services.flow.scenario import graph as registered_graph

    observations = []
    generation_counts = []
    constraint_cache_setup_seconds = None
    current_attempt = {"case_id": None, "turn": None, "mode": None}
    case_modes = {case.id: case.mode for case in cases}
    blocked_openai_calls = 0

    def deny_openai(*args, **kwargs):
        nonlocal blocked_openai_calls
        blocked_openai_calls += 1
        raise AIProviderUnavailableError("OpenAI is disabled for local evaluation")

    startup_started = time.perf_counter()
    with ExitStack() as stack:
        if not needs_openai:
            stack.enter_context(patch.object(openai_client, "_call_openai_sync", deny_openai))
        journal = stack.enter_context(_private_file(output / "raw_dialogue.jsonl"))
        client = stack.enter_context(TestClient(app, raise_server_exceptions=False))
        startup_seconds = time.perf_counter() - startup_started
        if needs_local_startup and not local_model_ready():
            raise RuntimeError("local model did not load the configured revision")
        if kanana_registered:
            tokenizer, model = load_hf_model()
            runtime = _runtime_metadata(tokenizer, model)
            runtime["registered_decoding"] = args.registered_decoding
            if constrained:
                native_runtime = comparison["native_runtime"]
                if any(runtime.get(key) != value for key, value in native_runtime.items()):
                    raise ValueError(
                        "runtime device/dtype/threads/tokenizer or generation settings differ"
                    )
                from lmformatenforcer.integrations.transformers import (
                    build_token_enforcer_tokenizer_data,
                )

                from experiments.release_schema_constraint.alphabet import (
                    build_hangul_complete_prefix_fn,
                )
                from experiments.release_schema_constraint.schema import build_schema

                # One cache per run; one independent parser per generation/retry.
                started = time.perf_counter()
                tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
                schema = build_schema("registered_scenario_turn", None, conditioned=True)
                constraint_cache_setup_seconds = time.perf_counter() - started
                runtime["constraint_cache_setup_seconds"] = constraint_cache_setup_seconds
                runtime["schema_sha256"] = hashlib.sha256(
                    json.dumps(schema, ensure_ascii=False, sort_keys=True).encode()
                ).hexdigest()
                runtime["lmfe_version"] = REGISTERED_LMFE_VERSION
            _write_report(output / "local_runtime.json", runtime)
            generations = stack.enter_context(_private_file(output / "local_generations.jsonl"))
            if args.mode == "both":
                # Detailed graphs hold imported aliases of complete_hf_json. Observe
                # the provider beneath them only inside the private evaluation.
                from llm import huggingface_provider

                detailed = stack.enter_context(_private_file(output / "detailed_completions.jsonl"))
                generate_text = huggingface_provider._complete_hf_messages

                def record_detailed(*args, **kwargs):
                    raw = generate_text(*args, **kwargs)
                    if current_attempt["mode"] == "detailed":
                        detailed.write(
                            json.dumps(current_attempt | {"raw": raw}, ensure_ascii=False) + "\n"
                        )
                        detailed.flush()
                    return raw

                stack.enter_context(
                    patch.object(huggingface_provider, "_complete_hf_messages", record_detailed)
                )

            original_generate = model.generate

            def measured_generate(*args, **kwargs):
                item = current_attempt.copy() | {
                    "status": "failed",
                    "model_generate_entered": False,
                    "output_tokens": None,
                    "constraint_setup_seconds": None,
                }
                input_ids = kwargs.get("input_ids")
                input_count = int(input_ids.shape[-1]) if input_ids is not None else None
                item["input_tokens"] = input_count
                started = time.perf_counter()
                try:
                    if constrained:
                        if (
                            kwargs.get("max_new_tokens") != 180
                            or kwargs.get("do_sample") is not False
                            or kwargs.get("repetition_penalty") != 1.05
                            or kwargs.get("prefix_allowed_tokens_fn") is not None
                        ):
                            raise ValueError("native Kanana generation configuration changed")
                        # LMFE may log raw prompt prefixes on internal errors; never emit them.
                        old_logging_disable = logging.root.manager.disable
                        try:
                            logging.disable(logging.CRITICAL)
                            setup = time.perf_counter()
                            kwargs["prefix_allowed_tokens_fn"] = build_hangul_complete_prefix_fn(
                                schema, tokenizer_data
                            )
                            item["constraint_setup_seconds"] = time.perf_counter() - setup
                            item["model_generate_entered"] = True
                            result = original_generate(*args, **kwargs)
                        finally:
                            logging.disable(old_logging_disable)
                    else:
                        item["model_generate_entered"] = True
                        result = original_generate(*args, **kwargs)
                    if input_count is not None:
                        item["output_tokens"] = int(result.shape[-1]) - input_count
                    item["status"] = "completed"
                    return result
                finally:
                    item["elapsed_seconds"] = time.perf_counter() - started
                    generations.write(json.dumps(item, ensure_ascii=False) + "\n")
                    generations.flush()
                    generation_counts.append(item)

            stack.enter_context(patch.object(model, "generate", measured_generate))
            completions = stack.enter_context(
                _private_file(output / "registered_completions.jsonl")
            )

            def measured_completion(messages):
                item = current_attempt.copy() | {"status": "failed", "raw": None}
                try:
                    raw = complete_hf_json(messages)
                    item.update(status="completed", raw=raw)
                    return raw
                except Exception as exc:
                    item["error_type"] = type(exc).__name__
                    raise
                finally:
                    completions.write(json.dumps(item, ensure_ascii=False) + "\n")
                    completions.flush()

            stack.enter_context(
                patch.object(registered_graph, "complete_json_messages", measured_completion)
            )

        def post(path, payload):
            return client.post(path, json=payload)

        def record(item):
            journal.write(json.dumps(item, ensure_ascii=False) + "\n")
            journal.flush()
            mark(item["case_id"], item["turn"], "completed")

        def mark(case_id, turn, status):
            if status == "running":
                current_attempt.update(case_id=case_id, turn=turn, mode=case_modes[case_id])
            # Atomically replace the marker so the watchdog can identify an in-flight request.
            data = {"case_id": case_id, "turn": turn, "status": status}
            temporary = output / "attempt_status.tmp"
            with open(temporary, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
            temporary.replace(output / "attempt_status.json")

        for case in cases:
            observations.extend(
                replay_dialogue(
                    case, post, record, lambda case_id, turn: mark(case_id, turn, "running")
                )
            )
    report = summarize(cases, observations)
    latency_by_mode = {}
    for mode in ("detailed", "registered"):
        ids = {case.id for case in cases if case.mode == mode}
        latencies = [
            item["elapsed_seconds"]
            for item in observations
            if item["case_id"] in ids and item["elapsed_seconds"] is not None
        ]
        if not latencies:
            continue
        from evals.release_dialogue.runner import _nearest_rank

        eligible = (mode == "detailed" or kanana_registered) and config.HF_WARMUP_ON_STARTUP
        warm = latencies[1:] if eligible else []
        latency_by_mode[mode] = {
            "first_request_seconds": latencies[0],
            "observed_count": len(latencies),
            "after_first_count": len(latencies) - 1,
            "after_first_p50": _nearest_rank(latencies[1:], 0.5),
            "after_first_p95": _nearest_rank(latencies[1:], 0.95),
            "warm_sample_count": len(warm),
            "warm_p50": _nearest_rank(warm, 0.5),
            "warm_p95": _nearest_rank(warm, 0.95),
            "warm_gate_evaluated": bool(warm),
        }
    report["latency_seconds"]["by_mode"] = latency_by_mode
    report["coverage"] = coverage
    if kanana_registered:
        report["local_generation_accounting"] = {
            "constraint_cache_setup_seconds": constraint_cache_setup_seconds,
            "scope": "actual model.generate entries after startup; warmup and pre-generation failures excluded from attempts and token counts",
            "evaluated_modes": sorted(set(case_modes.values())),
            **_generation_summary(generation_counts, constrained=constrained),
            "by_mode": {
                mode: _generation_summary(
                    [row for row in generation_counts if row["mode"] == mode],
                    constrained=constrained and mode == "registered",
                )
                for mode in sorted(set(case_modes.values()))
            },
            "openai_attempts_blocked": blocked_openai_calls,
            "external_provider_calls": 0,
        }
    report["application_startup_seconds"] = startup_seconds
    report["selected_cohort_complete"] = all(
        item["outcome"] != "unexecuted" for item in observations
    )
    report["complete"] = not omitted and report["selected_cohort_complete"]
    if omitted:
        report["release_decision"] = "not_evaluated_partial_cohort"
    report["observations"] = observations
    _write_report(output / "result.json", report)
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "observations"},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
