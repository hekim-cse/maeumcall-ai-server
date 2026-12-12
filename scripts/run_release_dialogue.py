"""Evaluate frozen 32-scenario dialogue scripts via the unmodified /chat route.

Preflight is read-only and never sends model requests. Execution requires an
adopted, hash-pinned dataset and the selected production-path providers.
Raw dialogue text and responses remain outside the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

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
REVIEWED_V1_SHA256 = "5a82bf4a8cc77e7ef514bb3008c90f4b59802079254169911369f776d54d84a3"
CATALOG_V1_SHA256 = "e65b30d5e27df489d8c87b2d91080f715e064d4d4c6d8c82bb6066b314c96f32"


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


def provider_preflight() -> dict[str, Any]:
    missing = [
        name
        for name in ("torch", "transformers", "huggingface_hub", "accelerate")
        if importlib.util.find_spec(name) is None
    ]
    cached = False
    if not missing:
        from huggingface_hub import snapshot_download

        try:
            # A local-only lookup never downloads model weights.
            cached = _complete_snapshot(
                Path(
                    snapshot_download(
                        repo_id=config.HF_MODEL_NAME,
                        revision=config.HF_MODEL_REVISION,
                        local_files_only=True,
                    )
                )
            )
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
    from huggingface_hub import snapshot_download

    snapshot = Path(
        snapshot_download(
            repo_id=config.HF_MODEL_NAME, revision=config.HF_MODEL_REVISION, local_files_only=True
        )
    )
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
    if args.preflight:
        print(json.dumps(provider_preflight(), ensure_ascii=False, indent=2))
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
    if args.mode != "detailed" and not args.allow_openai:
        parser.error("--allow-openai is required to perform actual registered scenario requests")
    if args.dataset_sha256 != REVIEWED_V1_SHA256:
        parser.error("this G1 protocol requires the reviewed v1 dataset digest")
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
    needs_local_startup = args.mode != "registered" or config.HF_LOCAL_MODEL_ENABLED
    needs_openai = args.mode != "detailed"
    if (needs_local_startup and not preflight["local_nlu"]["ready_to_attempt_startup"]) or (
        needs_openai and not preflight["registered_scenario_openai"]["ready_to_attempt_request"]
    ):
        print(json.dumps(preflight, ensure_ascii=False, indent=2))
        parser.error("live providers are not configured; no model requests were sent")
    cases = [case for case in dataset.cases if args.mode == "both" or case.mode == args.mode]
    omitted = [case for case in dataset.cases if case not in cases]
    coverage = {
        "mode": args.mode,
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
    output = _private_directory(args.private_output)
    _write_report(
        output / "run_manifest.json",
        _metadata(preflight, args.dataset_sha256, catalog_digest=catalog_digest)
        | {"coverage": coverage, "run_timeout_seconds": args.run_timeout_seconds},
    )
    # Import the real application and run its natural startup path only after all gates.
    from fastapi.testclient import TestClient

    from llm.huggingface_provider import local_model_ready
    from main import app

    observations = []
    startup_started = time.perf_counter()
    with (
        _private_file(output / "raw_dialogue.jsonl") as journal,
        TestClient(app, raise_server_exceptions=False) as client,
    ):
        startup_seconds = time.perf_counter() - startup_started
        if needs_local_startup and not local_model_ready():
            raise RuntimeError("local model did not load the configured revision")

        def post(path, payload):
            return client.post(path, json=payload)

        def record(item):
            journal.write(json.dumps(item, ensure_ascii=False) + "\n")
            journal.flush()
            mark(item["case_id"], item["turn"], "completed")

        def mark(case_id, turn, status):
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

        eligible = mode == "detailed" and config.HF_WARMUP_ON_STARTUP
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
