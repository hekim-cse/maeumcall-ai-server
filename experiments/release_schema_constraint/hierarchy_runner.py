"""Offline fixed-proposal HB16 classification diagnostic (no /chat or extraction).

A turn is a user-approved synthetic proposal set, not an observed extraction.
The runner records one attempt per scheduled stage and does not infer new values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import subprocess
import time
from collections.abc import Callable, Mapping
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import patch

from experiments.release_schema_constraint.runner import (
    digest_bytes,
    private_write,
    provider_error_metadata,
)

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = Path(__file__).with_name("protocol_reservation_hierarchy_v1.json")
REVIEWED = ROOT / "evals/release_dialogue/reservation_hierarchy_reviewed.v1.json"
SEED = ROOT / "evals/release_dialogue/reservation_hierarchy_seed.v1.json"
HIERARCHY_ARMS = ("flat_batch", "flat_single", "binary_independent", "binary_cascade")
CHECKPOINTS = tuple(f"HB{i:02d}" for i in range(1, 17))
MODEL_ARTIFACTS = (
    "config.json",
    "generation_config.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
)
SOFTWARE = ("torch", "transformers", "lm-format-enforcer", "interegular")

Completion = Callable[[list[dict[str, str]], dict[str, Any], dict[str, Any]], str]
MessageBuilder = Callable[..., list[dict[str, str]]]
SchemaBuilder = Callable[[dict[str, Any], str], dict[str, Any]]
ResponseParser = Callable[
    [str, dict[str, Any], str], tuple[dict[str, str], dict[str, str | None] | None]
]
CaseRunner = Callable[[dict[str, Any], str, int, Completion], dict[str, Any]]


def fixed_schedule(
    cases: list[dict[str, Any]], protocol: Mapping[str, Any], case_block: int
) -> list[tuple[str, dict[str, Any]]]:
    """Slice cases after global cyclic order is assigned; no result-based arm order."""
    if (
        tuple(protocol["arms"]) != HIERARCHY_ARMS
        or tuple(protocol["checkpoints"]) != CHECKPOINTS
        or tuple(case["id"] for case in cases) != CHECKPOINTS
        or protocol["block_size"] != 4
        or protocol["block_count"] != 4
        or type(case_block) is not int
        or not 0 <= case_block < 4
    ):
        raise ValueError("Unexpected HB16 frozen cohort or block")
    schedule = [
        (HIERARCHY_ARMS[(index + arm_position) % 4], case)
        for index, case in enumerate(cases)
        for arm_position in range(4)
    ]
    return schedule[case_block * 16 : (case_block + 1) * 16]


def _clean_checkout() -> str:
    """Bind a run to a clean checkout, including all untracked paths."""
    head_command = ["git", "rev-parse", "HEAD"]
    before = subprocess.check_output(head_command, cwd=ROOT, text=True).strip()
    changes = subprocess.check_output(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
        ],
        cwd=ROOT,
    )
    after = subprocess.check_output(head_command, cwd=ROOT, text=True).strip()
    if changes or before != after:
        raise RuntimeError(
            "Frozen gate runs require a clean, unchanged tracked and untracked checkout"
        )
    return before


def _call_stage(
    *,
    stage: str,
    operation: str,
    state: str,
    prior_fields: dict[str, Any],
    user_message: str,
    proposals: dict[str, Any],
    calls: list[dict[str, Any]],
    completion: Completion,
    message_builder: MessageBuilder | None = None,
    schema_builder: SchemaBuilder | None = None,
    response_parser: ResponseParser | None = None,
) -> dict[str, str]:
    from experiments.release_schema_constraint.hierarchy_fields import (
        hierarchy_messages,
        hierarchy_schema,
        parse_hierarchy_decisions,
    )

    if not proposals:
        raise ValueError("Do not call an empty stage")
    record: dict[str, Any] = {"stage": stage, "fields": sorted(proposals), "generator_entries": 0}
    # Input/contract construction errors are experiment errors, not model outcomes.
    start = time.perf_counter()
    build_messages = message_builder if message_builder is not None else hierarchy_messages
    messages = build_messages(operation, state, prior_fields, user_message, proposals, stage)
    make_schema = schema_builder if schema_builder is not None else hierarchy_schema
    schema = make_schema(proposals, stage)
    calls.append(record)
    try:
        try:
            raw = completion(messages, schema, record)
        except Exception as exc:
            record.update(provider_error_metadata(exc))
            record["validator_status"] = "provider_error"
            return {}
        record["raw"] = raw
        try:
            if response_parser is None:
                decision = parse_hierarchy_decisions(raw, proposals, stage)
                evidence = None
            else:
                decision, evidence = response_parser(raw, proposals, stage)
        except (TypeError, ValueError) as exc:
            record["validator_status"] = type(exc).__name__
            return {}
        record["decision"] = decision
        if evidence is not None:
            record["evidence"] = evidence
        record["validator_status"] = "valid"
        return decision
    finally:
        record["elapsed_seconds"] = time.perf_counter() - start


def run_case(
    case: dict[str, Any],
    arm: str,
    case_block: int,
    completion: Completion,
    *,
    message_builder: MessageBuilder | None = None,
    schema_builder: SchemaBuilder | None = None,
    response_parser: ResponseParser | None = None,
) -> dict[str, Any]:
    """Run one selected arm on the same safely projected proposal set."""
    from experiments.release_schema_constraint.hierarchy_fields import (
        compose_hierarchy_decisions,
        fixed_proposals,
        singleton_proposals,
    )

    if arm not in HIERARCHY_ARMS:
        raise ValueError("Unknown hierarchy arm")
    proposals = fixed_proposals(case)
    if not proposals:
        raise ValueError("HB rows must contain fixed proposals")
    operation = case["scenario"] + "_extraction"
    prior_fields = dict(case["prior"]["fields"])
    state = case["prior"]["conversation_state"]
    user_message = case["user_message"]
    calls: list[dict[str, Any]] = []
    decisions: dict[str, str | None] = dict.fromkeys(sorted(proposals))
    fit_decisions: dict[str, str | None] = dict.fromkeys(sorted(proposals))
    certainty_decisions: dict[str, str | None] = dict.fromkeys(sorted(proposals))

    def stage(name: str, subset: dict[str, Any]) -> dict[str, str]:
        return _call_stage(
            stage=name,
            operation=operation,
            state=state,
            prior_fields=prior_fields,
            user_message=user_message,
            proposals=subset,
            calls=calls,
            completion=completion,
            message_builder=message_builder,
            schema_builder=schema_builder,
            response_parser=response_parser,
        )

    start = time.perf_counter()
    if arm == "flat_batch":
        decisions.update(stage("flat", proposals))
    elif arm == "flat_single":
        # Do not suppress later fields because one model call was invalid.
        for one in singleton_proposals(proposals):
            decisions.update(stage("flat", one))
    else:
        fit = stage("fit", proposals)
        fit_decisions.update(fit)
        independent = arm == "binary_independent"
        # C runs the certainty stage independently of the observed fit result.
        # D makes a real conditional second call, never an offline timing proxy.
        certainty_set = (
            proposals
            if independent
            else {field: proposals[field] for field, value in fit.items() if value == "1"}
        )
        certainty = stage("certainty", certainty_set) if certainty_set else {}
        certainty_decisions.update(certainty)
        if set(fit) == set(proposals) and set(certainty) == set(certainty_set):
            decisions.update(compose_hierarchy_decisions(fit, certainty, independent=independent))
        else:
            # A failed stage is unobserved. A valid fit=0 already determines R
            # without a certainty decision; do not treat absent fit as a reject.
            decisions.update({field: "R" for field, value in fit.items() if value == "0"})
    return {
        "case_id": case["id"],
        "arm": arm,
        "case_block": case_block,
        "scenario": case["scenario"],
        "operation": operation,
        "conversation_state": state,
        "user_message": user_message,
        "prior_fields": prior_fields,
        "proposals": proposals,
        "decisions": decisions,
        "fit_decisions": fit_decisions,
        "certainty_decisions": certainty_decisions,
        "calls": calls,
        "elapsed_seconds": time.perf_counter() - start,
        "complete": all(value is not None for value in decisions.values()),
    }


def _validate_reviewed(reviewed: dict[str, Any], protocol: dict[str, Any]) -> list[dict[str, Any]]:
    from experiments.release_schema_constraint.hierarchy_fields import (
        fixed_proposals,
        hierarchy_messages,
        hierarchy_schema,
    )

    cases = reviewed["cases"]
    if reviewed.get("approval", {}).get("status") != "user_adopted_all_16" or any(
        case.get("approval_status") != "user_adopted" for case in cases
    ):
        raise ValueError("HB16 lacks user adoption")
    fixed_schedule(cases, protocol, 0)
    for case in cases:
        proposals = fixed_proposals(case)
        if not proposals:
            raise ValueError("Fixed proposals are required")
        for stage in ("flat", "fit", "certainty"):
            hierarchy_schema(proposals, stage)
            hierarchy_messages(
                case["scenario"] + "_extraction",
                case["prior"]["conversation_state"],
                case["prior"]["fields"],
                case["user_message"],
                proposals,
                stage,
            )
    return cases


def _model_artifacts(model_dir: Path, protocol: dict[str, Any]) -> dict[str, str]:
    with (model_dir / "model.safetensors").open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != protocol["model_weight_sha256"]:
            raise ValueError("Frozen model weights differ")
    artifacts = {
        filename: digest_bytes((model_dir / filename).read_bytes()) for filename in MODEL_ARTIFACTS
    }
    if artifacts != protocol["model_artifact_sha256"]:
        raise ValueError("Frozen model/tokenizer artifacts differ")
    return artifacts


def _validate_seed(
    journal: dict[str, Any], cases: list[dict[str, Any]], dataset_sha256: str
) -> None:
    """Check the mock-only native seed without using its target labels."""
    if (
        journal["dataset_sha256"] != dataset_sha256
        or tuple(row["case_id"] for row in journal["requests"]) != CHECKPOINTS
    ):
        raise ValueError("Mocked prior journal cohort differs")
    for case, row in zip(cases, journal["requests"], strict=True):
        request = row["request"]
        seed = row["seed"]
        response = seed["response"]
        prior = case["prior"]
        expected = {
            **prior["fields"],
            **prior["availability_fields"],
            "conversation_state": prior["conversation_state"],
            "intent": prior["intent"],
            "user_action": prior["user_action"],
        }
        # Both False and None encode the same unconfirmed invariant in native
        # restaurant/study-room seeds; no confirmation is consumed by the gate.
        confirmation = expected.pop("reservation_confirmed")
        actual = request["scenarioState"]
        if not (
            seed["http_status"] == 200
            and seed["availability_lookup_calls"] == 0
            and seed["completion_calls"] == 1
            and response["simulation"] == {"externalEffect": False, "mode": "simulation"}
            and response["shouldEndCall"] is False
            and row["turn"] == 2
            and seed["request"]["userMessage"] == case["seed_utterance"]
            and request["userMessage"] == case["user_message"]
            and request["history"]
            == [
                {"role": "user", "text": case["seed_utterance"]},
                {"role": "assistant", "text": response["response"]},
            ]
            and request["conversationState"]
            == response["conversationState"]
            == prior["conversation_state"]
            and request["title"] == seed["request"]["title"]
            and request["category"] == seed["request"]["category"]
            and actual == response["scenarioState"]
            and all(key in actual and actual[key] == value for key, value in expected.items())
            and (confirmation is None or confirmation is False)
            and (
                actual["reservation_confirmed"] is None or actual["reservation_confirmed"] is False
            )
        ):
            raise ValueError(f"Mocked seed not equivalent to reviewed gate prior: {case['id']}")


def _completion_factory(model, tokenizer_data, provider, budget: int) -> Completion:
    from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn

    original_generate = model.generate

    def complete(messages, schema, record):
        def generate(*args, **kwargs):
            if kwargs.get("max_new_tokens") != budget:
                raise ValueError("Unexpected generation budget")
            if kwargs.get("do_sample") is not False:
                raise ValueError("Expected deterministic generation")
            start = time.perf_counter()
            kwargs["prefix_allowed_tokens_fn"] = build_hangul_complete_prefix_fn(
                schema, tokenizer_data
            )
            record["constraint_setup_seconds"] = time.perf_counter() - start
            record["input_tokens"] = int(kwargs["input_ids"].shape[-1])
            start = time.perf_counter()
            record["generator_entries"] += 1
            try:
                generated = original_generate(*args, **kwargs)
            finally:
                record["generation_seconds"] = time.perf_counter() - start
            record["output_tokens"] = int(generated.shape[-1]) - record["input_tokens"]
            return generated

        # Pinned provider and LMFE may emit decoded prefixes on failed calls.
        # Keep failure records bounded, rather than printing prompts or exception text.
        old_disable = logging.root.manager.disable
        try:
            logging.disable(logging.CRITICAL)
            with patch.object(model, "generate", generate):
                return provider(messages)
        finally:
            logging.disable(old_disable)

    return complete


def _load_verified_snapshot(hf, model_dir: Path, revision: str):
    """Keep provider's normal completion path bound to the verified local cache.

    Its model-name defaults were captured when the module was imported, so
    merely changing HF_MODEL_NAME would not pin every subsequent loader call.
    Rebind the loader within completion to the exact path and check readiness
    and object identity for each invocation.
    """
    snapshot = str(model_dir.resolve())
    configured_name = hf.HF_MODEL_NAME
    original_load = hf.load_hf_model
    with patch.object(hf, "HF_MODEL_NAME", snapshot):
        tokenizer, model = original_load(model_name=snapshot, revision=revision)
        if not hf.local_model_ready():
            raise RuntimeError("Frozen model and tokenizer are not ready")

    def load_pinned(model_name=configured_name, revision_requested=revision, **kwargs):
        requested = kwargs.pop("revision", revision_requested)
        if kwargs or model_name not in {configured_name, snapshot} or requested != revision:
            raise RuntimeError("Unexpected model requested in frozen snapshot completion")
        current_tokenizer, current_model = original_load(model_name=snapshot, revision=revision)
        if (
            current_tokenizer is not tokenizer
            or current_model is not model
            or not hf.local_model_ready()
        ):
            raise RuntimeError("Frozen model/tokenizer cache changed")
        return tokenizer, model

    def provider(messages):
        with (
            patch.object(hf, "HF_MODEL_NAME", snapshot),
            patch.object(hf, "load_hf_model", load_pinned),
        ):
            return hf.complete_hf_json(messages)

    return tokenizer, model, provider


def _run_frozen_block(
    args: argparse.Namespace,
    protocol: dict[str, Any],
    schedule: list[tuple[str, dict[str, Any]]],
    *,
    checkout: str,
    source_evidence: dict[str, str],
    case_runner: CaseRunner,
) -> None:
    """Run a validated schedule using the shared frozen local runtime and receipts."""
    from huggingface_hub import snapshot_download
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data

    from core import config
    from llm import huggingface_provider as hf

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
        raise RuntimeError("Use frozen local offline model, warmup and generation budget")
    software = {name: version(name) for name in SOFTWARE}
    if software["lm-format-enforcer"] != "0.11.3" or any(
        software.get(name) != expected for name, expected in protocol.get("software", {}).items()
    ):
        raise RuntimeError("Frozen model runtime dependency versions differ")
    model_dir = Path(
        snapshot_download(
            repo_id=config.HF_MODEL_NAME,
            revision=config.HF_MODEL_REVISION,
            local_files_only=True,
        )
    ).resolve()
    artifacts = _model_artifacts(model_dir, protocol)
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new private output directory outside repository")
    manifest = {
        **source_evidence,
        "checkout": checkout,
        "source_provenance_version": 2,
        "source_worktree_clean": True,
        "local_verified_snapshot": True,
        "model_snapshot_path": str(model_dir),
        "platform": platform.platform(),
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "weights_sha256": protocol["model_weight_sha256"],
        "model_artifact_sha256": artifacts,
        "software": software,
        "arms": protocol["arms"],
        "fixed_cases": list(dict.fromkeys(case["id"] for _, case in schedule)),
        "request_schedule": [[arm, case["id"]] for arm, case in schedule],
        "case_block": args.case_block,
        "external_api_calls": 0,
        "scope": protocol["scope"],
    }
    # Checkpoint inputs are validated before loading the model or creating outputs.
    start = time.perf_counter()
    tokenizer, model, provider = _load_verified_snapshot(hf, model_dir, protocol["model_revision"])
    ready_seconds = time.perf_counter() - start
    start = time.perf_counter()
    tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
    setup_seconds = time.perf_counter() - start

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
        "tokenizer_constraint_setup_seconds": setup_seconds,
    }
    if any(runtime.get(key) != value for key, value in protocol.get("runtime", {}).items()):
        raise RuntimeError("Frozen runtime configuration differs")
    if checkout != _clean_checkout():
        raise RuntimeError("Frozen checkout changed after setup")
    output.mkdir(mode=0o700, parents=False)
    private_write(output / "manifest.json", manifest)
    private_write(output / "runtime.json", runtime)
    completion = _completion_factory(model, tokenizer_data, provider, protocol["max_new_tokens"])
    all_rows = []
    with os.fdopen(
        os.open(output / "raw.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        "w",
        encoding="utf-8",
    ) as raw:
        for arm, case in schedule:
            row = case_runner(case, arm, args.case_block, completion)
            raw.write(json.dumps(row, ensure_ascii=False) + "\n")
            raw.flush()
            all_rows.append(row)
            print(arm, case["id"], len(row["calls"]), row["complete"], flush=True)
    if checkout != _clean_checkout():
        raise RuntimeError("Frozen checkout changed during execution; receipt withheld")
    stage_attempts = sum(len(row["calls"]) for row in all_rows)
    private_write(
        output / "result.json",
        {
            "manifest_sha256": digest_bytes((output / "manifest.json").read_bytes()),
            "runtime_sha256": digest_bytes((output / "runtime.json").read_bytes()),
            "raw_sha256": digest_bytes((output / "raw.jsonl").read_bytes()),
            "requests": len(all_rows),
            "calls": stage_attempts,
            "stage_attempts": stage_attempts,
            "generator_entries": sum(
                call["generator_entries"] for row in all_rows for call in row["calls"]
            ),
            "completed": True,
            "external_api_calls": 0,
        },
    )


def run(args: argparse.Namespace) -> None:
    """Run exactly one HB16 block against the pinned local model."""
    checkout = _clean_checkout()
    protocol_path = args.protocol.resolve()
    if protocol_path != PROTOCOL.resolve():
        raise ValueError("Only the frozen HB16 protocol is supported")
    protocol_bytes = protocol_path.read_bytes()
    protocol = json.loads(protocol_bytes)
    reviewed_bytes = REVIEWED.read_bytes()
    if digest_bytes(reviewed_bytes) != protocol["reviewed_dataset_sha256"]:
        raise ValueError("Reviewed HB16 dataset hash mismatch")
    cases = _validate_reviewed(json.loads(reviewed_bytes), protocol)
    seed_bytes = SEED.read_bytes()
    if digest_bytes(seed_bytes) != protocol["source_journal_sha256"]:
        raise ValueError("Frozen mocked seed hash mismatch")
    _validate_seed(json.loads(seed_bytes), cases, protocol["reviewed_dataset_sha256"])
    schedule = fixed_schedule(cases, protocol, args.case_block)
    source_root = Path(__file__).parent
    _run_frozen_block(
        args,
        protocol,
        schedule,
        checkout=checkout,
        source_evidence={
            "protocol_sha256": digest_bytes(protocol_bytes),
            "reviewed_dataset_sha256": digest_bytes(reviewed_bytes),
            "source_journal_sha256": digest_bytes(seed_bytes),
            "runner_source_sha256": digest_bytes(Path(__file__).read_bytes()),
            "hierarchy_fields.py_sha256": digest_bytes(
                (source_root / "hierarchy_fields.py").read_bytes()
            ),
            "alphabet_source_sha256": digest_bytes((source_root / "alphabet.py").read_bytes()),
            "provider_source_sha256": digest_bytes(
                (ROOT / "llm" / "huggingface_provider.py").read_bytes()
            ),
            "config_source_sha256": digest_bytes((ROOT / "core" / "config.py").read_bytes()),
        },
        case_runner=run_case,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-block", type=int, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
