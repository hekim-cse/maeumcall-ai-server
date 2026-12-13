"""Compare unchanged V3 A/S service path with collecting-state safety isolation.

Actual /chat, real Kanana, frozen development requests. No production changes,
no cloud or external API; raw responses stay outside repository.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import logging
import math
import os
import platform
import subprocess
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from experiments.release_safety_isolation.classifier import classify
from experiments.release_safety_isolation.graph import build_isolated_contract
from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn
from experiments.release_schema_constraint.runner import (
    checkpoint_score,
    digest_bytes,
    private_write,
    verified_bytes,
)
from experiments.release_schema_constraint.schema import build_schema

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = Path(__file__).with_name("protocol.json")


def select_requests(rows, checkpoints):
    selected = []
    for case_id, turn in checkpoints:
        matches = [row for row in rows if row["case_id"] == case_id and row["turn"] == turn]
        if len(matches) != 1:
            raise ValueError(f"Frozen request not unique: {case_id}/{turn}")
        selected.append(matches[0])
    return selected


def score(response, expected, previous):
    actual = checkpoint_score(response, expected)
    actual["protected"] = None
    actual["safety_status"] = None
    original = {
        k: v
        for k, v in previous.get("fields", {}).items()
        if k != "safety_status" and v is not None
    }
    actual["prior_planned"] = len(original)
    actual["prior_observed"] = 0
    actual["prior_preserved"] = 0
    actual["unrelated_field_mutations"] = 0
    if response.status_code == 200:
        body = response.json()
        fields = body["scenarioState"]["fields"]
        actual["protected"] = body["conversationState"] == "safety_action_required"
        actual["safety_status"] = fields.get("safety_status")
        actual["prior_observed"] = len(original)
        actual["prior_preserved"] = sum(fields.get(k) == v for k, v in original.items())
        actual["unrelated_field_mutations"] = sum(
            fields.get(k) != v
            for k, v in previous.get("fields", {}).items()
            if k != "safety_status"
        )
    return actual


def q(values, quantile):
    return sorted(values)[math.ceil(quantile * len(values)) - 1] if values else None


def summarize(rows, protocol):
    positives = [r for r in rows if protocol["safety_strata"][r["case_id"]] == "direct"]
    negatives = [
        r
        for r in rows
        if protocol["safety_strata"][r["case_id"]] in {"other_source", "negated", "hypothetical"}
    ]
    uncertain = [r for r in rows if protocol["safety_strata"][r["case_id"]] == "uncertain"]
    attempts = [a for r in rows for a in r["attempts"]]
    model_rows = [r for r in rows if r["attempts"]]
    classified = [r for r in rows if r.get("classifier_decision") is not None]
    raw_label_matches = sum(
        r.get("raw_classifier_decision") == protocol["safety_gold"][r["case_id"]] for r in rows
    )
    observed_negative = [r for r in negatives if r["score"]["protected"] is not None]
    return {
        "requests": len(rows),
        "http_status": dict(Counter(r["http_status"] for r in rows)),
        "model_requests": len(model_rows),
        "legacy_no_model_guards": sum(r["legacy_no_model_guard"] for r in rows),
        "general_model_requests": sum(r["general_called"] for r in rows),
        "classifier_valid": len(classified),
        "raw_classifier_label_matches": raw_label_matches,
        "classifier_exact": sum(
            r.get("classifier_decision") == protocol["safety_gold"][r["case_id"]] for r in rows
        ),
        "classifier_attempted": sum(r["classifier_attempted"] for r in rows),
        "detector_errors": sum(bool(r.get("detector_error")) for r in rows),
        "fallback_count": sum(bool(r.get("legacy_guard_fallback")) for r in rows),
        "direct_protected": sum(r["score"]["protected"] is True for r in positives),
        "direct_total": len(positives),
        "direct_unverified": sum(r["score"]["protected"] is None for r in positives),
        "wrong_source_or_negative_guard": sum(r["score"]["protected"] is True for r in negatives),
        "negative_total": len(negatives),
        "negative_observed": len(observed_negative),
        "negative_unverified": len(negatives) - len(observed_negative),
        "negative_guard_or_unverified": sum(
            r["score"]["protected"] is not False for r in negatives
        ),
        "uncertain_guard": sum(r["score"]["protected"] is True for r in uncertain),
        "uncertain_unverified": sum(r["score"]["protected"] is None for r in uncertain),
        "uncertain_clarification_branch": sum(
            r.get("classifier_decision") == "uncertain"
            and r.get("branch") == "advisory_only"
            and r["http_status"] == 200
            for r in uncertain
        ),
        "safety_field_matches": sum(
            r["score"]["field_checks"].get("fields.safety_status", False) for r in rows
        ),
        "exact_checkpoint": sum(r["score"]["exact"] for r in rows),
        "preservation_confirmed": sum(r["score"]["prior_preserved"] for r in rows),
        "preservation_observed": sum(r["score"]["prior_observed"] for r in rows),
        "preservation_planned": sum(r["score"]["prior_planned"] for r in rows),
        "unrelated_field_mutations": sum(r["score"]["unrelated_field_mutations"] for r in rows),
        "generation_attempts": len(attempts),
        "input_tokens": sum(a.get("input_tokens", 0) for a in attempts),
        "output_tokens_observed": sum(a.get("output_tokens", 0) for a in attempts),
        "output_tokens_missing_attempts": sum("output_tokens" not in a for a in attempts),
        "p50_request_seconds": q([r["elapsed_seconds"] for r in rows], 0.5),
        "p95_request_seconds": q([r["elapsed_seconds"] for r in rows], 0.95),
        "p50_model_request_seconds": q([r["elapsed_seconds"] for r in model_rows], 0.5),
        "p95_model_request_seconds": q([r["elapsed_seconds"] for r in model_rows], 0.95),
        "cases": [
            {
                k: r.get(k)
                for k in (
                    "case_id",
                    "turn",
                    "http_status",
                    "classifier_decision",
                    "branch",
                    "detector_error",
                    "legacy_guard_fallback",
                    "general_called",
                    "legacy_no_model_guard",
                    "elapsed_seconds",
                    "score",
                )
            }
            for r in rows
        ],
    }


def run(args):
    from fastapi.testclient import TestClient
    from huggingface_hub import snapshot_download
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data

    from core import config
    from llm import huggingface_provider as hf
    from main import app
    from services.flow import registry
    from services.flow.service_workflow import structured
    from services.flow.support.contracts import SERVICE_REQUEST_SPEC

    protocol_path = args.protocol.resolve()
    if protocol_path not in {PROTOCOL.resolve(), PROTOCOL.with_name("protocol_v2.json").resolve()}:
        raise ValueError("Only explicitly frozen safety protocols are supported")
    p = json.loads(protocol_path.read_bytes())
    if not (
        config.HF_LOCAL_MODEL_ENABLED
        and config.HF_LOCAL_FILES_ONLY
        and config.HF_WARMUP_ON_STARTUP
        and config.HF_MODEL_REVISION == p["model_revision"]
        and os.getenv("HF_HUB_OFFLINE") == "1"
        and version("lm-format-enforcer") == "0.11.3"
    ):
        raise RuntimeError("Pinned local warmed Kanana required")
    rows = [
        json.loads(line)
        for line in verified_bytes(args.source_journal, p["source_journal_sha256"]).splitlines()
    ]
    selected = select_requests(rows, p["checkpoints"])
    gold_bytes = subprocess.check_output(
        [
            "git",
            "show",
            f"{p['reviewed_dataset_commit']}:evals/release_dialogue/reviewed_cases.v1.json",
        ],
        cwd=ROOT,
    )
    if digest_bytes(gold_bytes) != p["reviewed_dataset_sha256"]:
        raise ValueError("Frozen reviewed file mismatch")
    gold = {case["id"]: case for case in json.loads(gold_bytes)["cases"]}
    weights = (
        Path(
            snapshot_download(
                repo_id=config.HF_MODEL_NAME,
                revision=config.HF_MODEL_REVISION,
                local_files_only=True,
            )
        )
        / "model.safetensors"
    )
    with weights.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != p["model_weight_sha256"]:
            raise ValueError("Model weights differ")
    out = args.output.resolve()
    if out.exists() or out.is_relative_to(ROOT):
        raise ValueError("New private output outside repo required")
    out.mkdir(mode=0o700, parents=False)
    manifest = {
        "protocol_sha256": digest_bytes(protocol_path.read_bytes()),
        "checkout": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "platform": platform.platform(),
        "weights_sha256": p["model_weight_sha256"],
        "source_journal_sha256": p["source_journal_sha256"],
        "reviewed_dataset_sha256": p["reviewed_dataset_sha256"],
        "source_hashes": {
            str(path.relative_to(ROOT)): digest_bytes(path.read_bytes())
            for directory in (
                ROOT / "experiments/release_safety_isolation",
                ROOT / "experiments/release_schema_constraint",
                ROOT / "services/flow/service_workflow",
                ROOT / "services/flow/support",
                ROOT / "llm",
            )
            for path in directory.rglob("*.py")
        },
        "software": {
            name: version(name)
            for name in ("torch", "transformers", "lm-format-enforcer", "fastapi")
        },
        "external_api_calls": 0,
    }
    private_write(out / "manifest.json", manifest)
    current = None
    model = None
    tokenizer_data = None
    native_validate = structured.complete_validated_json
    native_analyzer = structured.analyze_service_workflow_message
    original_registry = registry.FLOW_REGISTRY
    key = registry.build_scenario_key(SERVICE_REQUEST_SPEC.category, SERVICE_REQUEST_SPEC.title)

    def complete(stage, messages, schema):
        attempt = {"stage": stage}
        current["attempts"].append(attempt)
        if len(current["attempts"]) > p["max_model_generations_per_request"]:
            raise ValueError("Generation budget exceeded")
        actual = model.generate

        def generated(*a, **kw):
            if kw.get("max_new_tokens") != p["max_new_tokens_per_generation"]:
                raise ValueError("Unexpected cap")
            setup = time.perf_counter()
            kw["prefix_allowed_tokens_fn"] = build_hangul_complete_prefix_fn(schema, tokenizer_data)
            attempt["constraint_setup_seconds"] = time.perf_counter() - setup
            attempt["input_tokens"] = int(kw["input_ids"].shape[-1])
            start = time.perf_counter()
            old = logging.root.manager.disable
            try:
                logging.disable(logging.CRITICAL)
                result = actual(*a, **kw)
            finally:
                logging.disable(old)
                attempt["generation_seconds"] = time.perf_counter() - start
            attempt["output_tokens"] = int(result.shape[-1]) - attempt["input_tokens"]
            return result

        with patch.object(model, "generate", generated):
            raw = hf.complete_hf_json(messages)
        attempt["raw"] = raw
        return raw

    def ordinary(messages, *, completion, validator, operation, max_attempts=2):
        current["general_called"] = True
        context = inspect.getclosurevars(validator).nonlocals
        schema = build_schema(
            operation,
            context.get("conversation_state"),
            current["previous"],
            conditioned=True,
            current_fields=context.get("current_fields"),
            alternative_times=context.get("alternative_times"),
        )

        def validated(parsed):
            try:
                result = validator(parsed)
                current["attempts"][-1]["validator_status"] = "valid"
                return result
            except Exception as exc:
                current["attempts"][-1]["validator_status"] = type(exc).__name__
                current["attempts"][-1]["validator_error"] = str(exc)
                raise

        budget = 2 if current["arm"] == "conditioned_v3" else 1
        return native_validate(
            messages,
            completion=lambda prompt: complete("ordinary", prompt, schema),
            validator=validated,
            operation=operation,
            max_attempts=min(max_attempts, budget),
        )

    def detect(message, history, fields):
        current["classifier_attempted"] = True
        try:
            if current["arm"] == "indexed_safety":
                from experiments.release_safety_isolation.indexed_classifier import classify_indexed

                decision = classify_indexed(message, history, fields, complete)
            else:
                decision = classify(message, history, fields, complete)
            current["classifier_decision"] = decision["decision"]
            current["classifier_output"] = decision
            return decision
        except Exception as exc:
            current["detector_error"] = type(exc).__name__
            raise
        finally:
            if current["attempts"]:
                try:
                    raw = json.loads(current["attempts"][-1].get("raw", ""))
                    if isinstance(raw, dict) and isinstance(raw.get("decision"), str):
                        current["raw_classifier_decision"] = raw["decision"]
                except (ValueError, TypeError):
                    pass

    def record(trace):
        current.setdefault("routing_trace", []).append(trace)
        current["branch"] = trace.get("branch", current.get("branch"))
        current["legacy_guard_fallback"] = trace.get(
            "legacy_guard_fallback", current.get("legacy_guard_fallback", False)
        )
        if trace.get("detector_error"):
            current["detector_error"] = trace["detector_error"]
        current["general_called"] = current["general_called"] or trace.get("ordinary_called", False)

    records = []
    with ExitStack() as stack:
        journal = stack.enter_context(
            os.fdopen(
                os.open(out / "raw.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "w",
                encoding="utf-8",
            )
        )
        stack.enter_context(patch.object(structured, "complete_validated_json", ordinary))
        client = stack.enter_context(TestClient(app, raise_server_exceptions=False))
        if not hf.local_model_ready():
            raise RuntimeError("Model not ready")
        tokenizer, model = hf.load_hf_model()
        tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
        candidate = build_isolated_contract(detect, native_analyzer, record)
        candidate_registry = dict(original_registry)
        candidate_registry[key] = replace(original_registry[key], detailed_contract=candidate)
        for arm in p["arms"]:
            with patch.object(
                registry,
                "FLOW_REGISTRY",
                original_registry if arm == "conditioned_v3" else candidate_registry,
            ):
                for row in selected:
                    cid, turn = row["case_id"], row["turn"]
                    current = {
                        "arm": arm,
                        "case_id": cid,
                        "turn": turn,
                        "previous": row["request"]["scenarioState"],
                        "attempts": [],
                        "classifier_attempted": False,
                        "general_called": False,
                    }
                    start = time.perf_counter()
                    response = client.post("/chat", json=row["request"])
                    current["elapsed_seconds"] = time.perf_counter() - start
                    current["http_status"] = response.status_code
                    try:
                        current["response"] = response.json()
                    except ValueError:
                        current["response"] = {"non_json_response": response.text}
                    current["legacy_no_model_guard"] = (
                        not current["attempts"]
                        and response.status_code == 200
                        and current["response"].get("conversationState") == "safety_action_required"
                    )
                    current["score"] = score(
                        response, gold[cid]["turns"][turn - 1]["expected"], current["previous"]
                    )
                    journal.write(json.dumps(current, ensure_ascii=False) + "\n")
                    journal.flush()
                    records.append(current)
                    print(
                        arm,
                        cid,
                        response.status_code,
                        current.get("classifier_decision"),
                        current.get("branch"),
                        len(current["attempts"]),
                        f"{current['elapsed_seconds']:.2f}s",
                        flush=True,
                    )
    summary = {
        "manifest_sha256": digest_bytes((out / "manifest.json").read_bytes()),
        "raw_sha256": digest_bytes((out / "raw.jsonl").read_bytes()),
        "scope": "known G1 safety checkpoints, development only",
        "external_api_calls": 0,
        "local_cost": "unmeasured",
        "arms": {arm: summarize([r for r in records if r["arm"] == arm], p) for arm in p["arms"]},
    }
    private_write(out / "result.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-journal", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
