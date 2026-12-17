"""Run the frozen TC12 reservation ablation through native local /chat."""

from __future__ import annotations

import argparse
import json
import os
import platform
import time
from contextlib import nullcontext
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
from experiments.release_schema_constraint.multiturn_reconfirm_runner import (
    PIN_KEYS,
    SOURCE_PROVENANCE_VERSION,
    _hash,
    _modules,
    _next_request,
    _post_turn,
    committed_source_paths,
    seed_dialogue,
)
from experiments.release_schema_constraint.runner import digest_bytes, private_write
from scripts.seed_reservation_rg import SEED_SCENARIOS, no_external_call

PROTOCOL = Path(__file__).with_name("protocol_reservation_transition_evidence_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_transition_evidence_reviewed.v1.json"
MODEL_REFERENCE = Path(__file__).with_name("protocol_reservation_multiturn_reconfirm_v1.json")
ARMS = ("current", "transition", "evidence", "both")
CASE_IDS = tuple(f"TC{index:02d}" for index in range(1, 13))
COLLECTION_ACTIONS = frozenset({"continue_collecting", "unknown"})


def scheduled_dialogues(cases, block: int):
    if type(block) is not int or not 0 <= block < 4:
        raise ValueError("TC case block must be 0 through 3")
    start = block * 3
    return [
        (ARMS[(index + offset) % len(ARMS)], cases[index])
        for index in range(start, start + 3)
        for offset in range(len(ARMS))
    ]


def validate_inputs(reviewed: dict[str, Any], encoded: bytes, protocol: dict[str, Any]):
    cases = reviewed["cases"]
    checkpoints = [
        [case["id"], turn] for case in cases for turn in range(1, len(case["turns"]) + 1)
    ]
    if (
        reviewed.get("approval_status") != "approved"
        or any(case.get("approval_status") != "approved" for case in cases)
        or tuple(case["id"] for case in cases) != CASE_IDS
        or tuple(case["scenario"] for case in cases)
        != tuple(scenario for scenario in SEED_SCENARIOS for _ in range(3))
        or len(checkpoints) != 20
        or protocol["reviewed_dataset_sha256"] != digest_bytes(encoded)
        or tuple(protocol["arms"]) != ARMS
        or protocol["block_size"] != 3
        or protocol["block_count"] != 4
        or protocol["checkpoints"] != checkpoints
    ):
        raise ValueError("TC dataset and schedule must match the frozen approval")
    for block in range(4):
        if sum(len(case["turns"]) for _, case in scheduled_dialogues(cases, block)) != 20:
            raise ValueError("Each TC block must contain twenty planned requests")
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


def normalize_collection_transition(module, scenario: str, state: str, parsed: dict[str, Any]):
    """Adapt only a populated one-field change action at a native collection state."""
    name = scenario.upper()
    allowed = getattr(module, f"{name}_ACTIONS_BY_STATE")
    if allowed.get(state) != COLLECTION_ACTIONS:
        return parsed, None
    action = parsed.get("user_action")
    if not isinstance(action, str):
        return parsed, None
    targets = getattr(module, f"{name}_CHANGE_TARGETS")
    target = targets.get(action)
    if target is None:
        return parsed, None
    field_names = getattr(module, f"{name}_FIELD_NAMES")
    proposed = parsed.get(target)
    if not isinstance(proposed, str) or not proposed.strip():
        return parsed, None
    # Native optional strings treat all-whitespace values as null. Leave any real
    # sibling value (including malformed nonstrings) on the original action path.
    unrelated = [parsed.get(field) for field in field_names - {target}]
    if any(
        value is not None and not (isinstance(value, str) and not value.strip())
        for value in unrelated
    ):
        return parsed, None
    # Preserve the entire object so the native validator still catches missing or
    # unknown keys, invalid intent, nonstring fields and other contract errors.
    return {**parsed, "user_action": "continue_collecting"}, target


def _validator_hook(module, scenario: str, arm: str, record: dict[str, Any]):
    from experiments.release_schema_constraint.reservation_transition_policy import (
        validate_field_evidence,
    )

    original = module.complete_validated_json
    request = record["request"]

    def complete(messages, *, completion, validator, operation, **kwargs):
        def validate(parsed):
            adapted, transition_field = (
                normalize_collection_transition(
                    module, scenario, request["conversationState"], parsed
                )
                if arm in {"transition", "both"}
                else (parsed, None)
            )
            native = validator(adapted)
            statuses = {}
            if arm in {"evidence", "both"}:
                delta, statuses = validate_field_evidence(
                    operation,
                    request["conversationState"],
                    request["userMessage"],
                    request["scenarioState"],
                    native,
                )
                if delta != native:
                    native = validator(delta)
            record["transition_field"] = transition_field
            record["evidence_statuses"] = statuses
            return native

        return original(
            messages, completion=completion, validator=validate, operation=operation, **kwargs
        )

    return complete


def run_dialogue(client, provider, arm: str, case: dict[str, Any], seed: dict[str, Any]):
    """Replay only the history and server state emitted by this arm."""
    if arm not in ARMS:
        raise ValueError(f"Unsupported TC condition {arm}")
    scenario = case["scenario"]
    module, _ = _modules(scenario)
    previous_request, previous_body = seed["request"], seed["response"]
    continuing = True
    for turn, message in enumerate(case["user_messages"], 1):
        request = _next_request(previous_request, previous_body, message) if continuing else None
        record = {
            "arm": arm,
            "case_id": case["id"],
            "scenario": scenario,
            "turn": turn,
            "request": request,
            "http_status": None,
            "response": None,
            "elapsed_seconds": None,
            "followup_field": None,
            "followup_question": None,
            "model_calls": [],
            "transition_field": None,
            "evidence_statuses": {},
        }
        if continuing:
            hook = (
                nullcontext()
                if arm == "current"
                else patch.object(
                    module,
                    "complete_validated_json",
                    _validator_hook(module, scenario, arm, record),
                )
            )
            with hook:
                continuing = _post_turn(client, module, provider, arm, record)
            if record["http_status"] != 200:
                record.update(transition_field=None, evidence_statuses={})
            previous_request, previous_body = request, record["response"]
        else:
            record["skip_reason"] = "prior_turn_failed"
        yield record


def _prepare_runtime(protocol):
    from huggingface_hub import snapshot_download

    from core import config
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
        raise RuntimeError("Use the frozen local Kanana environment")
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
    return provider, artifacts, software, runtime


def _measure(output, dialogues, provider, baseline_arm, dialogue_runner, seed_runner):
    from fastapi.testclient import TestClient

    import main
    from llm import client as external_provider

    client = TestClient(main.app, raise_server_exceptions=False)
    records = []
    try:
        with patch.object(
            external_provider, "_call_openai_sync", side_effect=no_external_call
        ) as external:
            seeds = {
                case["id"]: seed_runner(client, case)
                for arm, case in dialogues
                if arm == baseline_arm
            }
            private_write(output / "seeds.json", seeds)
            with os.fdopen(
                os.open(output / "raw.jsonl", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                "w",
                encoding="utf-8",
            ) as stream:
                for arm, case in dialogues:
                    for record in dialogue_runner(client, provider, arm, case, seeds[case["id"]]):
                        records.append(record)
                        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                        stream.flush()
            if external.call_count:
                raise RuntimeError("Unexpected external API attempt during local evaluation")
    finally:
        client.close()
    return records


def run(
    output: Path, block: int, protocol_path: Path = PROTOCOL, *, expected_checkout: str
) -> None:
    run_frozen_block(
        output,
        block,
        protocol_path,
        expected_checkout=expected_checkout,
        reviewed_path=REVIEWED,
        model_reference=MODEL_REFERENCE,
        arms=ARMS,
        validate=validate_inputs,
        schedule=scheduled_dialogues,
        dialogue_runner=run_dialogue,
    )


def run_frozen_block(
    output: Path,
    block: int,
    protocol_path: Path,
    *,
    expected_checkout: str,
    reviewed_path: Path,
    model_reference: Path,
    arms: tuple[str, ...],
    validate,
    schedule,
    dialogue_runner,
    seed_runner=seed_dialogue,
) -> None:
    """Share frozen model setup, route seeding and evidence capture for reservation ablations."""
    checkout = _clean_checkout()
    if checkout != expected_checkout:
        raise RuntimeError("Worktree HEAD must equal the frozen evaluation commit")
    encoded_protocol = protocol_path.read_bytes()
    protocol = json.loads(encoded_protocol)
    previous = json.loads(model_reference.read_bytes())
    if any(protocol[key] != previous[key] for key in PIN_KEYS):
        raise ValueError("Evaluation must reuse the exact reference model and runtime")
    encoded = reviewed_path.read_bytes()
    cases = validate(json.loads(encoded), encoded, protocol)
    dialogues = schedule(cases, block)
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists() or output.parent.stat().st_mode & 0o077:
        raise ValueError("Use a new directory under a private evidence folder outside the repo")

    source_sha = {path: _hash(ROOT / path) for path in sorted(committed_source_paths(checkout))}
    provider, artifacts, software, runtime = _prepare_runtime(protocol)
    manifest = {
        "checkout": checkout,
        "source_provenance_version": SOURCE_PROVENANCE_VERSION,
        "source_worktree_clean": True,
        "source_sha256": source_sha,
        "reviewed_dataset_sha256": digest_bytes(encoded),
        "protocol_sha256": digest_bytes(encoded_protocol),
        "case_block": block,
        "arms": list(arms),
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
    records = _measure(output, dialogues, provider, arms[0], dialogue_runner, seed_runner)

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
    parser.add_argument("--expected-checkout", required=True)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    args = parser.parse_args()
    run(args.output, args.case_block, args.protocol, expected_checkout=args.expected_checkout)


if __name__ == "__main__":
    main()
