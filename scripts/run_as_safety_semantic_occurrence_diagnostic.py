"""Frozen candidate-conditioned development diagnostic; no service or training calls.

Each request sees exactly one source-grounded span and its utterance. Reference
labels and actual-selection provenance are used only for planning/evaluation.
Semantic decisions never gate the independent occurrence oracle diagnostic.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2.semantic_occurrence_cohort import PINS, cohort
from experiments.as_safety_v2.semantic_occurrence_diagnostic import build_request, decode
from experiments.as_safety_v2.semantic_occurrence_diagnostic_scoring import summarize
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

PROTOCOL = base.DATA / "as-safety-semantic-occurrence-development-protocol.v1.json"
PLANNED = 113
SOURCES = tuple(
    dict.fromkeys(
        (
            *sparse.SOURCES,
            "scripts/run_as_safety_sparse_ablation.py",
            "scripts/as_safety_sparse_replay_v2.py",
            "scripts/run_as_safety_semantic_occurrence_diagnostic.py",
            "experiments/as_safety_v2/semantic_occurrence_cohort.py",
            "experiments/as_safety_v2/semantic_occurrence_diagnostic.py",
            "experiments/as_safety_v2/semantic_occurrence_diagnostic_scoring.py",
        )
    )
)


def planned():
    # Stable cohort order ignores output labels; eligible occurrence truth is
    # known before execution. Interleave stage order on candidate index parity.
    for i, item in enumerate(cohort()):
        stages = (
            ("semantic",)
            if item["occurrence_expected"] is None
            else (("semantic", "occurrence") if i % 2 == 0 else ("occurrence", "semantic"))
        )
        for stage in stages:
            messages, schema = build_request(stage, item["message"], item["coordinate"])
            yield (
                {
                    "item_id": item["id"],
                    "stage": stage,
                    "request_sha256": base.digest([messages, schema]),
                },
                messages,
                schema,
            )


def manifest():
    plan = [spec for spec, *_ in planned()]
    if len(plan) != PLANNED:
        raise ValueError("unexpected planned request count")
    return {
        "scope": "exposed_candidate_conditioned_development_diagnostic_only",
        "source_pins": {k: h for k, (_, h) in PINS.items()},
        "implementation_pins": {
            name: base.sha((base.ROOT / name).read_bytes()) for name in SOURCES
        },
        "model_sha256": base.MODELS["kanana"],
        "image_digest": base.prior.IMAGE,
        "server_args": list(base.prior.SERVER_ARGS),
        "runtime": {
            "memory_bytes": base.runtime.MEMORY_BYTES,
            "cpu": 2,
            "context": 4096,
            "threads": 2,
            "parallel": 1,
        },
        "request_policy": {**asdict(base.POLICY), "stop": list(base.POLICY.stop)},
        "endpoint": base.ENDPOINT,
        "model_alias": base.MODEL_ID,
        "planning": "76 source-grounded coordinates: known exact/alternative/insufficient/unresolved 47 plus unreviewed actual-selected 29; semantic 76, occurrence 37 exact/sufficient; union of two historic capped arms preserves baseline provenance for scoring only",
        "planned_calls": PLANNED,
        "order_policy": "opaque fixed cohort order, alternate two stage ordering by item index; independent stage requests",
        "latency_policy": "separate actual HTTP duration per call; warmup, startup and token preflight excluded, not end-to-end service latency",
        "failure_policy": "no retry or output repair; all planned attempts and final attestation and no fatal required for complete; HTTP errors and contract failures count",
        "plan": plan,
        "warmup_sha256": base.digest(base._warmup_request()),
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != base.bytes_json(manifest()):
        raise ValueError("fixed protocol differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError("protocol must be committed before model calls")
    return base.sha(raw)


def interpret(spec, record, digest):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("record request identity or token limit differs")
    evidence = record["evidence"]
    status = sparse.evidence_status(evidence)
    result = (
        decode(spec["stage"], evidence["raw"])
        if status == "ok"
        else {"status": status, "decision": None}
    )
    return {
        **spec,
        **result,
        "input_tokens": record["input_tokens"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "evidence_sha256": digest,
    }


def run(directory, model_path, container):
    protocol = check()
    docker = local_docker()
    identity, state = base._attest(container, model_path, "kanana", docker)
    if directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("raw directory must be outside checkout")
    directory.mkdir(mode=0o700, exist_ok=False)
    base._private_check(directory)
    private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    warmup = sparse.attempt(*base._warmup_request())
    private_write(
        directory,
        "warmup.json",
        {"request_sha256": base.digest(base._warmup_request()), "evidence": warmup},
    )
    if sparse.evidence_status(warmup).startswith("transport:"):
        raise ValueError("warmup transport failed")
    count = 0
    for spec, messages, schema in planned():
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed before request")
        tokens = sparse.preflight(messages)
        evidence = sparse.attempt(messages, schema)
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
                    "item_id": spec["item_id"],
                    "stage": spec["stage"],
                    "status": row["status"],
                    "elapsed_seconds": row["elapsed_seconds"],
                }
            ),
            flush=True,
        )
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed after request")
        if policy.is_fatal_transport(row["transport_error"]):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, state):
        raise ValueError("final runtime differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": count, "runtime": state},
    )
    return replay(directory)


def _read(path):
    return parse_finite_model_json(path.read_text(encoding="utf-8"))


def replay(directory):
    protocol = check()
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
    warmup = _read(directory / "warmup.json")
    if (
        type(warmup) is not dict
        or set(warmup) != {"request_sha256", "evidence"}
        or warmup["request_sha256"] != base.digest(base._warmup_request())
        or sparse.evidence_status(warmup["evidence"]).startswith("transport:")
    ):
        raise ValueError("warmup identity differs")
    rows = []
    for i, (spec, *_) in enumerate(planned(), 1):
        path = directory / f"{i:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        row = interpret(spec, parse_finite_model_json(raw.decode("utf-8")), base.sha(raw))
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    n = len(rows)
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, n + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        policy.validate_finish(
            _read(directory / "finish.json"),
            attempted_slots=n,
            completion_calls=n,
            runtime=start["runtime"],
        )
        if n < PLANNED and (not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    policy.validate_evidence_inventory(directory, expected)
    complete = policy.is_complete(rows, finalized, planned_slots=PLANNED)
    return {
        "protocol_sha256": protocol,
        "model_sha256": base.MODELS["kanana"],
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": PLANNED,
        "attempted_calls": n,
        "rows": rows,
        "summary": summarize(cohort(), rows) if complete else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("freeze", "check", "run", "replay"):
        modes.add_argument("--" + mode, action="store_true")
    parser.add_argument("--private-dir", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container")
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if args.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(base.sha(PROTOCOL.read_bytes()))
        return
    if args.check:
        print(check(False))
        return
    if not args.private_dir or not args.result:
        parser.error("private directory and result required")
    out = policy.guard_live_result_path(args.private_dir, args.result)
    if args.run:
        if not args.model_path or not args.container:
            parser.error("model/container required")
        result = run(args.private_dir, args.model_path, args.container)
    else:
        result = replay(args.private_dir)
    out = policy.guard_live_result_path(args.private_dir, out)
    publish_bytes(out, base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
