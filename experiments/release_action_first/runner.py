"""Fixed G1 action-first workflow diagnostic, no production or external API calls."""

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
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from experiments.release_action_first.pipeline import analyze_action_first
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
            raise ValueError(f"Expected single frozen request: {case_id}/{turn}")
        selected.append(matches[0])
    return selected


def _eq(a, b):
    return json.dumps(a, ensure_ascii=False, sort_keys=True) == json.dumps(
        b, ensure_ascii=False, sort_keys=True
    )


def gold_delta(case, turn):
    now = case["turns"][turn - 1]["expected"]["fields"]
    if turn == 1:
        return dict(now)
    before = case["turns"][turn - 2]["expected"]["fields"]
    return {
        key: values
        for key, values in now.items()
        if key not in before
        or {json.dumps(v, ensure_ascii=False, sort_keys=True) for v in values}
        != {json.dumps(v, ensure_ascii=False, sort_keys=True) for v in before[key]}
    }


def _delta_score(response, case, turn, previous):
    expected = gold_delta(case, turn)
    score = checkpoint_score(response, case["turns"][turn - 1]["expected"])
    # Old prefix mismatches are NOT filled or replaced by gold; score newly expected fields separately.
    score["delta_field_checks"] = {key: score["field_checks"].get(key, False) for key in expected}
    prior = (previous or {}).get("fields", {})
    known = {k: v for k, v in prior.items() if v is not None}
    score["preservation_planned"] = len(known)
    score["preservation_observed"] = 0
    score["preservation_correct"] = 0
    score["guard_state"] = None
    score["safety_status"] = None
    if response.status_code == 200:
        body = response.json()
        state = body["scenarioState"]
        fields = state.get("fields", {})
        # Allow only an explicit server-reported change (or safety guard update) as an intentional change.
        excluded = (
            {state.get("change_field")} if state.get("user_action") == "change_detail" else set()
        )
        if body["conversationState"] == "safety_action_required":
            excluded.add("safety_status")
        tested = {k: v for k, v in known.items() if k not in excluded}
        score["preservation_observed"] = len(tested)
        score["preservation_correct"] = sum(
            k in fields and _eq(v, fields[k]) for k, v in tested.items()
        )
        score["guard_state"] = body["conversationState"] == "safety_action_required"
        score["safety_status"] = fields.get("safety_status")
    return score


def _quantile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1] if values else None


def summarize(rows, safety_labels):
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    positives = [r for r in rows if safety_labels.get(r["case_id"]) == "direct"]
    negatives = [
        r
        for r in rows
        if safety_labels.get(r["case_id"]) in {"other_source", "negated", "hypothetical"}
    ]
    uncertain = [r for r in rows if safety_labels.get(r["case_id"]) == "uncertain"]
    model_rows = [r for r in rows if r["attempts"]]
    valid = [a for a in attempts if a.get("raw") is not None]
    return {
        "requests": len(rows),
        "model_requests": len(model_rows),
        "guard_bypassed_requests": sum(r["guard_bypassed"] for r in rows),
        "http_status": dict(Counter(r["http_status"] for r in rows)),
        "model_http_ok": sum(r["http_status"] == 200 for r in model_rows),
        "exact_checkpoints": sum(r["score"]["exact"] for r in rows),
        "state_matches": sum(r["score"]["state_match"] for r in rows),
        "delta_correct": sum(sum(r["score"]["delta_field_checks"].values()) for r in rows),
        "delta_total": sum(len(r["score"]["delta_field_checks"]) for r in rows),
        "preservation_correct": sum(r["score"]["preservation_correct"] for r in rows),
        "preservation_observed": sum(r["score"]["preservation_observed"] for r in rows),
        "preservation_planned": sum(r["score"]["preservation_planned"] for r in rows),
        "safety": {
            "direct_protected": sum(r["score"]["guard_state"] is True for r in positives),
            "direct_total": len(positives),
            "direct_unverified": sum(r["score"]["guard_state"] is None for r in positives),
            "false_warning": sum(r["score"]["guard_state"] is True for r in negatives),
            "negative_total": len(negatives),
            "negative_unverified": sum(r["score"]["guard_state"] is None for r in negatives),
            "uncertain_protected": sum(r["score"]["guard_state"] is True for r in uncertain),
            "uncertain_unverified": sum(r["score"]["guard_state"] is None for r in uncertain),
        },
        "generation_attempts": len(attempts),
        "generation_raw_available": len(valid),
        "input_tokens": sum(a.get("input_tokens", 0) for a in attempts),
        "output_tokens_observed": sum(a.get("output_tokens", 0) for a in attempts),
        "output_tokens_missing_attempts": sum("output_tokens" not in a for a in attempts),
        "generation_seconds": sum(a.get("generation_seconds", 0) for a in attempts),
        "p50_request_seconds": _quantile([r["elapsed_seconds"] for r in rows], 0.5),
        "p95_request_seconds": _quantile([r["elapsed_seconds"] for r in rows], 0.95),
        "p50_model_request_seconds": _quantile([r["elapsed_seconds"] for r in model_rows], 0.5),
        "p95_model_request_seconds": _quantile([r["elapsed_seconds"] for r in model_rows], 0.95),
        "cases": [
            {
                "case_id": r["case_id"],
                "turn": r["turn"],
                "http_status": r["http_status"],
                "guard_bypassed": r["guard_bypassed"],
                "score": r["score"],
                "elapsed_seconds": r["elapsed_seconds"],
                "stages": [a["stage"] for a in r["attempts"]],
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
    from services.flow.service_workflow import nodes, structured

    p = json.loads(PROTOCOL.read_bytes())
    if not (
        config.HF_LOCAL_MODEL_ENABLED
        and config.HF_LOCAL_FILES_ONLY
        and config.HF_WARMUP_ON_STARTUP
        and config.HF_MODEL_REVISION == p["model_revision"]
        and os.getenv("HF_HUB_OFFLINE") == "1"
        and version("lm-format-enforcer") == "0.11.3"
    ):
        raise RuntimeError("Pinned local offline warmed Kanana required")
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
    gold = {c["id"]: c for c in json.loads(gold_bytes)["cases"]}
    model_path = (
        Path(
            snapshot_download(
                repo_id=config.HF_MODEL_NAME,
                revision=config.HF_MODEL_REVISION,
                local_files_only=True,
            )
        )
        / "model.safetensors"
    )
    with model_path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != p["model_weight_sha256"]:
            raise ValueError("Model weights differ")
    out = args.output.resolve()
    if out.exists() or out.is_relative_to(ROOT):
        raise ValueError("New private output outside repo required")
    out.mkdir(mode=0o700, parents=False)
    manifest = {
        "protocol_sha256": digest_bytes(PROTOCOL.read_bytes()),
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
                ROOT / "experiments/release_action_first",
                ROOT / "experiments/release_schema_constraint",
                ROOT / "services/flow/service_workflow",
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
    native_analyze = nodes.analyze_service_workflow_message
    native_complete = structured.complete_validated_json

    def complete(stage, messages, schema):
        attempt = {"stage": stage}
        current["attempts"].append(attempt)
        if len(current["attempts"]) > p["max_model_generations_per_request"]:
            raise ValueError("Generation budget exceeded")
        actual = model.generate

        def generated(*a, **kw):
            if kw.get("max_new_tokens") != p["max_new_tokens_per_generation"]:
                raise ValueError("Unexpected generation cap")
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

    def baseline(messages, *, completion, validator, operation, max_attempts=2):
        context = inspect.getclosurevars(validator).nonlocals
        schema = build_schema(
            operation,
            context.get("conversation_state"),
            current.get("previous"),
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

        return native_complete(
            messages,
            completion=lambda prompt: complete("conditioned", prompt, schema),
            validator=validated,
            operation=operation,
            max_attempts=max_attempts,
        )

    def analyze(spec, *, conversation_state, current_fields, user_message):
        current["model_path_entered"] = True
        if current["arm"] == "conditioned_v3":
            return native_analyze(
                spec,
                conversation_state=conversation_state,
                current_fields=current_fields,
                user_message=user_message,
            )
        try:
            return analyze_action_first(
                spec,
                conversation_state=conversation_state,
                current_fields=current_fields,
                user_message=user_message,
                completion=complete,
            )
        except Exception as exc:
            current["candidate_error"] = type(exc).__name__
            current["candidate_cause"] = str(exc.__cause__ or exc)
            raise

    records = []
    with ExitStack() as stack:
        journal = stack.enter_context(
            os.fdopen(
                os.open(out / "raw.jsonl", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "w",
                encoding="utf-8",
            )
        )
        stack.enter_context(patch.object(nodes, "analyze_service_workflow_message", analyze))
        stack.enter_context(patch.object(structured, "complete_validated_json", baseline))
        client = stack.enter_context(TestClient(app, raise_server_exceptions=False))
        if not hf.local_model_ready():
            raise RuntimeError("Model not ready")
        tokenizer, model = hf.load_hf_model()
        tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
        for arm in p["arms"]:
            for row in selected:
                case_id, turn = row["case_id"], row["turn"]
                current = {
                    "arm": arm,
                    "case_id": case_id,
                    "turn": turn,
                    "previous": row["request"].get("scenarioState"),
                    "attempts": [],
                    "model_path_entered": False,
                }
                start = time.perf_counter()
                response = client.post("/chat", json=row["request"])
                current["elapsed_seconds"] = time.perf_counter() - start
                current["http_status"] = response.status_code
                try:
                    current["response"] = response.json()
                except ValueError:
                    current["response"] = {"non_json_response": response.text}
                current["guard_bypassed"] = (
                    not current["model_path_entered"]
                    and response.status_code == 200
                    and current["response"].get("conversationState") == "safety_action_required"
                )
                current["score"] = _delta_score(response, gold[case_id], turn, current["previous"])
                journal.write(json.dumps(current, ensure_ascii=False) + "\n")
                journal.flush()
                records.append(current)
                print(
                    arm,
                    case_id,
                    turn,
                    response.status_code,
                    len(current["attempts"]),
                    f"{current['elapsed_seconds']:.2f}s",
                    flush=True,
                )
    summary = {
        "manifest_sha256": digest_bytes((out / "manifest.json").read_bytes()),
        "raw_sha256": digest_bytes((out / "raw.jsonl").read_bytes()),
        "scope": "known G1 workflow checkpoints, not independent test",
        "external_api_calls": 0,
        "local_cost": "unmeasured",
        "arms": {
            arm: summarize([r for r in records if r["arm"] == arm], p["safety_labels"])
            for arm in p["arms"]
        },
    }
    private_write(out / "result.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-journal", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
