"""Shared source-only local fixed-plan execution/replay for new A/S development runs.

Historical runners are byte-pinned and remain untouched. New callers provide a
committed protocol hash, static request plan and a row interpreter. This module
handles only runtime, call accounting and private evidence, not task scoring.
"""

from __future__ import annotations

import json
from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_negation_scope_runtime_v2 import preflight_and_attempt
from scripts.audit_as_safety_semantic_occurrence_ablation import validate_ready_warmup


def execute(directory, model_path, container, protocol, plan, interpret):
    """Execute the given committed plan once, retain evidence and finalize truthfully."""
    directory = Path(directory)
    if not plan or directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("private evidence directory or plan differs")
    docker = local_docker()
    identity, state = base._attest(container, model_path, "kanana", docker)
    directory.mkdir(mode=0o700, exist_ok=False)
    base._private_check(directory)
    private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    msg, schema = base._warmup_request()
    warmup = {
        "request_sha256": base.digest(base._warmup_request()),
        "evidence": previous.attempt(msg, {"type": "json_object", "schema": schema}),
    }
    private_write(directory, "warmup.json", warmup)
    validate_ready_warmup(warmup)
    count = 0
    for spec, messages, fmt in plan:
        tokens, evidence = preflight_and_attempt(
            messages,
            fmt,
            container=container,
            model_path=model_path,
            docker=docker,
            identity=identity,
            state=state,
        )
        count += 1
        record = {
            "request_sha256": spec["request_sha256"],
            "input_tokens": tokens,
            "evidence": evidence,
        }
        digest = private_write(directory, f"{count:03}.json", record)
        row = interpret(spec, record, digest)
        print(
            json.dumps(
                {
                    "index": count,
                    "item_id": row["item_id"],
                    "arm": row.get("arm"),
                    "status": row["status"],
                    "elapsed_seconds": row["elapsed_seconds"],
                }
            ),
            flush=True,
        )
        if policy.is_fatal_transport(row["transport_error"]):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, state):
        raise ValueError("final runtime differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": count, "runtime": state},
    )


def _read(path):
    return parse_finite_model_json(path.read_bytes().decode("utf-8"))


def replay(directory, protocol, plan, interpret):
    """Replay same raw bytes and fail closed for incomplete/fatal executions."""
    directory = Path(directory)
    base._private_check(directory)
    start = _read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
        or not sparse._state_valid(start["runtime"])
    ):
        raise ValueError("start identity differs")
    validate_ready_warmup(_read(directory / "warmup.json"))
    rows = []
    for n, (spec, *_) in enumerate(plan, 1):
        path = directory / f"{n:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        row = interpret(spec, parse_finite_model_json(raw.decode("utf-8")), base.sha(raw))
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    count = len(rows)
    expected = {"start.json", "warmup.json"} | {f"{n:03}.json" for n in range(1, count + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        previous.validate_finish(
            _read(directory / "finish.json"), count, start["runtime"], len(plan)
        )
        if count < len(plan) and (
            not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    policy.validate_evidence_inventory(directory, expected)
    complete = policy.is_complete(rows, finalized, planned_slots=len(plan))
    return {
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": len(plan),
        "attempted_calls": count,
        "rows": rows,
    }
