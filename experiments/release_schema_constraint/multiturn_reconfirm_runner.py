"""Run a frozen MU12 paired diagnostic through the local reservation /chat route."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import platform
import subprocess
import time
from contextlib import ExitStack
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import patch

from experiments.release_schema_constraint.hierarchy_runner import (
    ROOT,
    _clean_checkout,
    _load_verified_snapshot,
    _model_artifacts,
)
from experiments.release_schema_constraint.multiturn_reconfirm import reconfirm_delta
from experiments.release_schema_constraint.runner import digest_bytes, private_write
from scripts.seed_reservation_rg import SEED_SCENARIOS, no_external_call, seed_request

PROTOCOL = Path(__file__).with_name("protocol_reservation_multiturn_reconfirm_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_multiturn_reconfirm_reviewed.v1.json"
ON_PROTOCOL = Path(__file__).with_name("protocol_reservation_evidence_order_v1.json")
ARMS = ("current", "reconfirm")
CASE_IDS = tuple(f"MU{index:02d}" for index in range(1, 13))
SIMULATION = {"mode": "simulation", "externalEffect": False}
SOURCE_PROVENANCE_VERSION = 2
PIN_KEYS = (
    "model_name",
    "model_revision",
    "model_weight_sha256",
    "model_artifact_sha256",
    "max_new_tokens",
    "runtime",
    "software",
)
SOURCE_PATHS = (
    "core/config.py",
    "data/reservation_availability_catalog.json",
    "experiments/release_schema_constraint/hierarchy_runner.py",
    "experiments/release_schema_constraint/multiturn_reconfirm.py",
    "experiments/release_schema_constraint/multiturn_reconfirm_runner.py",
    "experiments/release_schema_constraint/reservation_grounding.py",
    "experiments/release_schema_constraint/runner.py",
    "experiments/release_schema_constraint/selective_fields.py",
    "llm/huggingface_provider.py",
    "llm/structured_output.py",
    "main.py",
    "routes/chat_routes.py",
    "schemas/chat_models.py",
    "scripts/seed_reservation_rg.py",
    "services/flow/registry.py",
)
SOURCE_MODULE_TREES = (
    "core",
    "experiments/release_schema_constraint",
    "llm",
    "schemas",
    "services/flow",
)


def committed_source_paths(checkout: str) -> frozenset[str]:
    """Freeze the source inventory from Git, including shared reservation graph code."""
    try:
        listing = subprocess.check_output(
            [
                "git",
                "--no-replace-objects",
                "ls-tree",
                "-r",
                "-z",
                "--name-only",
                checkout,
                "--",
                *SOURCE_PATHS,
                *SOURCE_MODULE_TREES,
            ],
            cwd=ROOT,
            stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Cannot list source paths from frozen checkout {checkout}") from exc
    tracked = [path.decode() for path in listing.split(b"\0") if path]
    if set(SOURCE_PATHS) - set(tracked):
        raise ValueError("Frozen checkout is missing an explicit MU12 source dependency")
    return frozenset(path for path in tracked if path in SOURCE_PATHS or path.endswith(".py"))


def scheduled_dialogues(
    cases: list[dict[str, Any]], block: int
) -> list[tuple[str, dict[str, Any]]]:
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("MU case block must be 0 through 3")
    dialogues = []
    for index in range(block * 3, (block + 1) * 3):
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        dialogues.extend((arm, cases[index]) for arm in order)
    return dialogues


def validate_inputs(
    reviewed: dict[str, Any], encoded: bytes, protocol: dict[str, Any]
) -> list[dict[str, Any]]:
    cases = reviewed["cases"]
    if (
        reviewed.get("approval_status") != "approved"
        or any(case.get("approval_status") != "approved" for case in cases)
        or tuple(case["id"] for case in cases) != CASE_IDS
        or tuple(case["scenario"] for case in cases)
        != tuple(scenario for scenario in SEED_SCENARIOS for _ in range(3))
    ):
        raise ValueError("Changed or unapproved MU case roster")
    checkpoints = [
        [case["id"], turn] for case in cases for turn in range(1, len(case["turns"]) + 1)
    ]
    if (
        protocol["reviewed_dataset_sha256"] != digest_bytes(encoded)
        or tuple(protocol["arms"]) != ARMS
        or protocol["block_size"] != 3
        or protocol["block_count"] != 4
        or protocol["checkpoints"] != checkpoints
        or len(checkpoints) != 20
    ):
        raise ValueError("MU dataset and schedule must match the frozen protocol")
    for block in range(4):
        if sum(len(case["turns"]) for _, case in scheduled_dialogues(cases, block)) != 10:
            raise ValueError("Each MU block must contain ten measured requests")
    # Expected values and case type are used only by the independent scorer.
    return [
        {
            "id": case["id"],
            "scenario": case["scenario"],
            "initial": deepcopy(case["initial"]),
            "seed_utterance": case["seed_utterance"],
            "user_messages": [turn["user_message"] for turn in case["turns"]],
        }
        for case in cases
    ]


def _modules(scenario: str):
    package = f"services.flow.reservation.{scenario}"
    return importlib.import_module(f"{package}.llm_structured"), importlib.import_module(
        f"{package}.nodes"
    )


def seed_dialogue(client, case: dict[str, Any]) -> dict[str, Any]:
    """Obtain native scenario metadata using a seed-only mocked extraction."""
    from schemas.chat_models import ChatResponse

    scenario = case["scenario"]
    module, nodes = _modules(scenario)
    default = getattr(module, f"DEFAULT_{scenario.upper()}_STRUCTURED_RESULT")
    prior = case["initial"]
    if set(default) - {"intent", "user_action", "selected_time"} != set(prior["fields"]):
        raise ValueError(f"{case['id']}: fields differ from the native reservation contract")
    payload = {
        **default,
        **prior["fields"],
        "intent": "reservation",
        "user_action": "continue_collecting",
    }
    request = seed_request(scenario, case["seed_utterance"])
    with (
        patch.object(
            module, "complete_hf_json", return_value=json.dumps(payload, ensure_ascii=False)
        ) as completion,
        patch.object(
            nodes, f"resolve_{scenario}_availability", side_effect=no_external_call
        ) as availability,
    ):
        http = client.post("/chat", json=request)
    if http.status_code != 200 or completion.call_count != 1 or availability.call_count:
        raise RuntimeError(f"{case['id']}: unable to seed native /chat ({http.status_code})")
    body = http.json()
    ChatResponse.model_validate(body)
    state = body["scenarioState"]
    if (
        body["conversationState"] != prior["conversation_state"]
        or state["conversation_state"] != prior["conversation_state"]
        or state["intent"] != "reservation"
        or state["user_action"] != "continue_collecting"
        or body["simulation"] != SIMULATION
        or body["shouldEndCall"]
        or any(
            field not in state or state[field] != value for field, value in prior["fields"].items()
        )
    ):
        raise RuntimeError(f"{case['id']}: native seed differs from frozen initial values")
    return {
        "request": request,
        "response": body,
        "http_status": http.status_code,
        "mock_completion": payload,
    }


def _next_request(request: dict[str, Any], body: dict[str, Any], message: str) -> dict[str, Any]:
    return {
        "category": request["category"],
        "title": request["title"],
        "description": request["description"],
        "userMessage": message,
        "history": [
            *request["history"],
            {"role": "user", "text": request["userMessage"]},
            {"role": "assistant", "text": body["response"]},
        ],
        "conversationState": body["conversationState"],
        "scenarioState": deepcopy(body["scenarioState"]),
    }


def _post_turn(client, module, provider, arm: str, record: dict[str, Any]) -> bool:
    from functools import partial

    from llm.structured_output import complete_validated_json
    from routes import chat_routes
    from schemas.chat_models import ChatResponse

    original_graph = chat_routes.complete_graph_if_supported
    followup = (None, None)
    request = record["request"]

    def capture_completion(messages):
        started = time.perf_counter()
        raw, error_type = None, None
        try:
            raw = provider(messages)
            return raw
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            record["model_calls"].append(
                {
                    "raw": raw,
                    "elapsed_seconds": time.perf_counter() - started,
                    "error_type": error_type,
                }
            )

    def reconfirm_validated(messages, *, completion, validator, operation, **kwargs):
        def validate(parsed):
            nonlocal followup
            native = validator(parsed)
            delta, field, question = reconfirm_delta(
                operation,
                request["conversationState"],
                request["userMessage"],
                request["scenarioState"],
                native,
            )
            normalized = native if delta == native else validator(delta)
            followup = (field, question)
            return normalized

        return complete_validated_json(
            messages, completion=completion, validator=validate, operation=operation, **kwargs
        )

    def respond(req):
        response = original_graph(req)
        field, question = followup
        if response is not None and field and question and not response.shouldEndCall:
            record["followup_field"], record["followup_question"] = followup
            return response.model_copy(
                update={
                    "response": question,
                    "recommendedReplies": [],
                    "scenarioState": {**response.scenarioState, "last_ai_message": question},
                }
            )
        return response

    with ExitStack() as stack:
        stack.enter_context(patch.object(module, "complete_hf_json", capture_completion))
        if arm == "reconfirm":
            stack.enter_context(
                patch.object(module, "complete_validated_json", reconfirm_validated)
            )
            stack.enter_context(patch.object(chat_routes, "complete_graph_if_supported", respond))
        # Reproduce the historical reservation protocol in all comparison arms.
        frozen = partial(module.complete_validated_json, legacy_retry=True)
        stack.enter_context(patch.object(module, "complete_validated_json", frozen))
        started = time.perf_counter()
        http = client.post("/chat", json=request)
        record["elapsed_seconds"] = time.perf_counter() - started
    record["http_status"] = http.status_code
    try:
        record["response"] = http.json()
    except ValueError:
        record["response"] = http.text
    if http.status_code != 200:
        record["followup_field"] = None
        record["followup_question"] = None
        return False

    body = record["response"]
    ChatResponse.model_validate(body)
    if body.get("simulation") != SIMULATION:
        raise RuntimeError("Unexpected /chat simulation metadata")
    return not body["shouldEndCall"]


def run_dialogue(client, provider, arm: str, case: dict[str, Any], seed: dict[str, Any]):
    """Thread actual responses in one arm; preserve every planned turn in the journal."""
    module, _ = _modules(case["scenario"])
    previous_request, previous_body = seed["request"], seed["response"]
    continuing = True
    for turn, message in enumerate(case["user_messages"], 1):
        request = _next_request(previous_request, previous_body, message) if continuing else None
        record = {
            "arm": arm,
            "case_id": case["id"],
            "scenario": case["scenario"],
            "turn": turn,
            "request": request,
            "http_status": None,
            "response": None,
            "elapsed_seconds": None,
            "followup_field": None,
            "followup_question": None,
            "model_calls": [],
        }
        if continuing:
            continuing = _post_turn(client, module, provider, arm, record)
            previous_request, previous_body = request, record["response"]
        else:
            record["skip_reason"] = "prior_turn_failed"
        yield record


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(output: Path, block: int, protocol_path: Path = PROTOCOL) -> None:
    checkout = _clean_checkout()
    encoded_protocol = protocol_path.read_bytes()
    protocol = json.loads(encoded_protocol)
    previous = json.loads(ON_PROTOCOL.read_bytes())
    if any(protocol[key] != previous[key] for key in PIN_KEYS):
        raise ValueError("MU must reuse the exact ON model and runtime")
    encoded = REVIEWED.read_bytes()
    cases = validate_inputs(json.loads(encoded), encoded, protocol)
    dialogues = scheduled_dialogues(cases, block)
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists() or output.parent.stat().st_mode & 0o077:
        raise ValueError("Use a new directory under a private evidence folder outside the repo")

    from fastapi.testclient import TestClient
    from huggingface_hub import snapshot_download

    import main
    from core import config
    from llm import client as external_provider
    from llm import huggingface_provider as hf
    from services.flow.reservation.common.availability_provider import DEFAULT_CATALOG_PATH

    if not (
        config.HF_LOCAL_MODEL_ENABLED
        and config.HF_LOCAL_FILES_ONLY
        and config.HF_WARMUP_ON_STARTUP
        and config.HF_MODEL_NAME == protocol["model_name"]
        and config.HF_MODEL_REVISION == protocol["model_revision"]
        and os.getenv("HF_HUB_OFFLINE") == "1"
        and os.getenv("TRANSFORMERS_OFFLINE") == "1"
        and protocol["max_new_tokens"] == 180
    ):
        raise RuntimeError("Use the frozen ON local model environment")
    software = {name: version(name) for name in protocol["software"]}
    if software != protocol["software"]:
        raise RuntimeError("Frozen software versions differ")
    configured_catalog = os.getenv("RESERVATION_AVAILABILITY_CATALOG_PATH")
    if (
        configured_catalog
        and Path(configured_catalog).expanduser().resolve() != DEFAULT_CATALOG_PATH
    ):
        raise RuntimeError("Use the checked-in reservation simulation catalog")
    local_snapshot = Path(
        snapshot_download(
            repo_id=config.HF_MODEL_NAME, revision=config.HF_MODEL_REVISION, local_files_only=True
        )
    ).resolve()
    artifacts = _model_artifacts(local_snapshot, protocol)
    start = time.perf_counter()
    tokenizer, model, provider = _load_verified_snapshot(
        hf, local_snapshot, protocol["model_revision"]
    )
    ready_seconds = time.perf_counter() - start
    import torch

    runtime = {
        "device": str(model.device),
        "dtype": str(model.dtype),
        "torch_cpu_threads": torch.get_num_threads(),
        "chat_template_sha256": digest_bytes(
            json.dumps(tokenizer.chat_template, ensure_ascii=False, sort_keys=True).encode()
        ),
        "generation_budget": protocol["max_new_tokens"],
        "warmup_on_startup": config.HF_WARMUP_ON_STARTUP,
        "ready_seconds": ready_seconds,
    }
    if any(runtime.get(key) != value for key, value in protocol["runtime"].items()):
        raise RuntimeError("Frozen runtime differs before measurement")
    source_sha = {path: _hash(ROOT / path) for path in sorted(committed_source_paths(checkout))}
    manifest = {
        "checkout": checkout,
        "source_provenance_version": SOURCE_PROVENANCE_VERSION,
        "source_worktree_clean": True,
        "source_sha256": source_sha,
        "reviewed_dataset_sha256": digest_bytes(encoded),
        "protocol_sha256": digest_bytes(encoded_protocol),
        "case_block": block,
        "arms": list(ARMS),
        "schedule": [
            [arm, case["id"], turn]
            for arm, case in dialogues
            for turn in range(1, len(case["user_messages"]) + 1)
        ],
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "weights_sha256": protocol["model_weight_sha256"],
        "model_artifact_sha256": artifacts,
        "software": software,
        "scope": protocol["scope"],
        "platform": platform.platform(),
        "latency_scope": "in-process HTTP POST /chat; excludes model startup and actual network",
        "model_execution": "native complete_hf_json; native structured-output retries enabled",
    }
    if _clean_checkout() != checkout:
        raise RuntimeError("Frozen worktree changed before measurement")
    output.mkdir(mode=0o700)
    private_write(output / "runtime.json", runtime)
    private_write(output / "manifest.json", manifest)
    client = TestClient(main.app, raise_server_exceptions=False)
    records = []
    try:
        with patch.object(
            external_provider, "_call_openai_sync", side_effect=no_external_call
        ) as external:
            seeds = {
                case["id"]: seed_dialogue(client, case) for arm, case in dialogues if arm == ARMS[0]
            }
            private_write(output / "seeds.json", seeds)
            with os.fdopen(
                os.open(output / "raw.jsonl", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                "w",
                encoding="utf-8",
            ) as stream:
                for arm, case in dialogues:
                    for record in run_dialogue(client, provider, arm, case, seeds[case["id"]]):
                        records.append(record)
                        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                        stream.flush()
            if external.call_count:
                raise RuntimeError("Unexpected external API attempt during local evaluation")
    finally:
        client.close()
    if _clean_checkout() != checkout or any(
        _hash(ROOT / key) != sha for key, sha in source_sha.items()
    ):
        raise RuntimeError("Frozen worktree changed during measurement")
    private_write(
        output / "result.json",
        {
            "raw_sha256": _hash(output / "raw.jsonl"),
            "seeds_sha256": _hash(output / "seeds.json"),
            "manifest_sha256": _hash(output / "manifest.json"),
            "runtime_sha256": _hash(output / "runtime.json"),
            "requests": len(records),
            "observed_requests": sum(row["http_status"] is not None for row in records),
            "http_errors": sum(row["http_status"] not in (None, 200) for row in records),
            "model_calls": sum(len(row["model_calls"]) for row in records),
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-block", type=int, required=True)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    args = parser.parse_args()
    run(args.output, args.case_block, args.protocol)


if __name__ == "__main__":
    main()
