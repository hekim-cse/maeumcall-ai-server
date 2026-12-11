"""Frozen single-factor label/format and occurrence-contrast development run.

Static source-only requests, no correction or retries. Independent scoring
uses only existing reviewed labels; any stress cases are a separate cohort.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2.semantic_occurrence_ablation import build_request, decode
from experiments.as_safety_v2.semantic_occurrence_ablation_scoring import summarize
from experiments.as_safety_v2.semantic_occurrence_cohort import PINS, cohort
from experiments.as_safety_v2.semantic_occurrence_stress_cohort import STRESS_PINS, stress_cohort
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from experiments.as_safety_v2.transport import TransportError
from experiments.as_safety_v2.transport_format import post_json_completion
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_diagnostic as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

PROTOCOL = base.DATA / "as-safety-semantic-occurrence-ablation-development-protocol.v1.json"
PREVIOUS_RESULT = base.BASE / "results/as-safety-semantic-occurrence-development.v1.json"
PREVIOUS_RESULT_SHA = "34869ed78a3e6eabd613faa92a2f3edceac6818156577cbc27d23e13ad92b46a"
SEMANTIC_ARMS = ("baseline", "wording", "enum_reverse", "json_only")
OCCURRENCE_ARMS = ("baseline", "contrast")
PRIMARY_CALLS = 250
SOURCES = tuple(
    dict.fromkeys(
        (
            *previous.SOURCES,
            "scripts/run_as_safety_semantic_occurrence_diagnostic.py",
            "scripts/run_as_safety_semantic_occurrence_ablation.py",
            "experiments/as_safety_v2/semantic_occurrence_ablation.py",
            "experiments/as_safety_v2/semantic_occurrence_ablation_scoring.py",
            "experiments/as_safety_v2/semantic_occurrence_stress_cohort.py",
            "experiments/as_safety_v2/transport_format.py",
        )
    )
)


def items():
    if base.sha(PREVIOUS_RESULT.read_bytes()) != PREVIOUS_RESULT_SHA:
        raise ValueError("prior diagnostic result differs")
    return (*cohort(), *stress_cohort())


def planned():
    index = {"semantic": 0, "occurrence": 0}
    for i, item in enumerate(items()):
        for stage in ("semantic", "occurrence") if i % 2 == 0 else ("occurrence", "semantic"):
            if stage == "semantic" and item["semantic_expected"] == "unresolved":
                continue
            if stage == "occurrence" and item["occurrence_expected"] is None:
                continue
            arms = SEMANTIC_ARMS if stage == "semantic" else OCCURRENCE_ARMS
            rotation = index[stage] % len(arms)
            index[stage] += 1
            for arm in arms[rotation:] + arms[:rotation]:
                messages, fmt = build_request(stage, arm, item["message"], item["coordinate"])
                yield (
                    {
                        "item_id": item["id"],
                        "stage": stage,
                        "arm": arm,
                        "request_sha256": base.digest([messages, fmt]),
                    },
                    messages,
                    fmt,
                )


def planned_count():
    return PRIMARY_CALLS + 2 * len(stress_cohort())


def manifest():
    plan = [spec for spec, *_ in planned()]
    if len(plan) != planned_count():
        raise ValueError("planned cardinality differs")
    return {
        "scope": "prior_reviewed_development_only_label_format_and_hypothetical_stress",
        "source_pins": {k: h for k, (_, h) in {**PINS, **STRESS_PINS}.items()},
        "previous_diagnostic_result_sha256": PREVIOUS_RESULT_SHA,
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
        "primary_calls": PRIMARY_CALLS,
        "stress_calls": 2 * len(stress_cohort()),
        "planned_calls": len(plan),
        "order_policy": "opaque prior order, stage reverse by item parity, arm cyclic by stage index",
        "semantic_arms": {
            "baseline": "same historical prompt/schema",
            "wording": "label literals in instructions and enum only",
            "enum_reverse": "same prompt, reverse schema enum",
            "json_only": "same prompt, JSON-object format without explicit schema",
        },
        "occurrence_arms": {
            "baseline": "historical prompt/schema",
            "contrast": "generic factuality distinction appended, same schema",
        },
        "latency_policy": "actual completion HTTP times, warmup/startup/preflight excluded; not service end to end",
        "failure_policy": "no retry or repair; fatal at any slot incomplete and no score; HTTP status and contract failure retained",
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


def attempt(messages, fmt):
    start = time.perf_counter()
    try:
        c = post_json_completion(messages, fmt, policy=base.POLICY)
        raw, finish, transport = c.content, c.finish_reason, None
    except TransportError as exc:
        raw, finish, transport = None, "transport_error", exc.code
    return {
        "raw": raw,
        "finish_reason": finish,
        "transport_error": transport,
        "elapsed_seconds": round(time.perf_counter() - start, 6),
    }


def interpret(spec, record, digest):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("record request/token differs")
    evidence = record["evidence"]
    status = sparse.evidence_status(evidence)
    result = (
        decode(spec["stage"], spec["arm"], evidence["raw"])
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


def validate_finish(finish, n, state, total):
    if (
        type(n) is not int
        or not 0 <= n <= total
        or type(finish) is not dict
        or set(finish) != {"attempted_slots", "completion_calls", "runtime"}
        or any(
            type(finish[k]) is not int or finish[k] != n
            for k in ("attempted_slots", "completion_calls")
        )
        or not sparse._state_valid(finish["runtime"])
        or finish["runtime"] != state
    ):
        raise ValueError("finish attestation differs")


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
    messages, schema = base._warmup_request()
    warmup = attempt(messages, {"type": "json_object", "schema": schema})
    private_write(
        directory,
        "warmup.json",
        {"request_sha256": base.digest(base._warmup_request()), "evidence": warmup},
    )
    if sparse.evidence_status(warmup).startswith("transport:"):
        raise ValueError("warmup transport failed")
    count = 0
    for spec, messages, fmt in planned():
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed before request")
        tokens = sparse.preflight(messages)
        evidence = attempt(messages, fmt)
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
                    "arm": spec["arm"],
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


def replay(directory):
    protocol = check()
    base._private_check(directory)
    start = previous._read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
        or not sparse._state_valid(start["runtime"])
    ):
        raise ValueError("start identity differs")
    warmup = previous._read(directory / "warmup.json")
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
        row = interpret(spec, previous._read(path), base.sha(raw))
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    n = len(rows)
    total = planned_count()
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, n + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        validate_finish(previous._read(directory / "finish.json"), n, start["runtime"], total)
        if n < total and (not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    policy.validate_evidence_inventory(directory, expected)
    complete = policy.is_complete(rows, finalized, planned_slots=total)
    return {
        "protocol_sha256": protocol,
        "model_sha256": base.MODELS["kanana"],
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": total,
        "attempted_calls": n,
        "rows": rows,
        "summary": summarize(items(), rows) if complete else None,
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
            parser.error("model path/container required")
        result = run(args.private_dir, args.model_path, args.container)
    else:
        result = replay(args.private_dir)
    out = policy.guard_live_result_path(args.private_dir, out)
    publish_bytes(out, base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
