"""Post-ablation, preregistered candidate factuality head development diagnostic.

The independent yes/no head sees the same source and fixed coordinate, never
previous decisions. Only explicit yes may modify the prior valid occurrence
prediction during offline scoring. No model or service replacement.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from experiments.as_safety_v2.nonoccurrence_gate import build_request, decode
from experiments.as_safety_v2.nonoccurrence_gate_scoring import summarize
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

PROTOCOL = base.DATA / "as-safety-nonoccurrence-gate-development-protocol.v1.json"
BASELINE_RESULT = base.BASE / "results/as-safety-semantic-occurrence-ablation-development.v1.json"
BASELINE_SHA = "d4ab1309d2458afa2c432f001ed316f1a596f80b241d192ed58f75e218989c06"
PLANNED = 41
SOURCES = tuple(
    dict.fromkeys(
        (
            *previous.SOURCES,
            "scripts/run_as_safety_semantic_occurrence_ablation.py",
            "scripts/run_as_safety_nonoccurrence_gate.py",
            "experiments/as_safety_v2/nonoccurrence_gate.py",
            "experiments/as_safety_v2/nonoccurrence_gate_scoring.py",
        )
    )
)


def inputs():
    if BASELINE_RESULT.is_symlink() or base.sha(BASELINE_RESULT.read_bytes()) != BASELINE_SHA:
        raise ValueError("baseline ablation result differs")
    result = json.loads(BASELINE_RESULT.read_bytes())
    if (
        result["complete"] is not True
        or result["attempted_calls"] != 258
        or result["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("baseline run identity differs")
    items = tuple(i for i in previous.items() if i["occurrence_expected"] is not None)
    baseline_rows = tuple(
        row for row in result["rows"] if row["stage"] == "occurrence" and row["arm"] == "baseline"
    )
    if (
        len(items) != PLANNED
        or len(baseline_rows) != PLANNED
        or {i["id"] for i in items} != {r["item_id"] for r in baseline_rows}
    ):
        raise ValueError("baseline candidate identity differs")
    return items, baseline_rows


def planned():
    items, _ = inputs()
    for item in items:
        messages, fmt = build_request(item["message"], item["coordinate"])
        yield {"item_id": item["id"], "request_sha256": base.digest([messages, fmt])}, messages, fmt


def manifest():
    prior = previous.manifest()
    return {
        k: prior[k]
        for k in (
            "source_pins",
            "model_sha256",
            "image_digest",
            "server_args",
            "runtime",
            "request_policy",
            "endpoint",
            "model_alias",
            "warmup_sha256",
        )
    } | {
        "scope": "post_ablation_development_factuality_head_only",
        "baseline_result_sha256": BASELINE_SHA,
        "baseline_protocol_sha256": previous.check(False),
        "implementation_pins": {
            name: base.sha((base.ROOT / name).read_bytes()) for name in SOURCES
        },
        "planned_calls": PLANNED,
        "primary_calls": 37,
        "stress_calls": 4,
        "prior_baseline_reused": True,
        "composition": "only valid yes may replace prior valid occurrence decision with nonoccurring; no/abstain/error preserve prior result; prior invalid not repaired; independent logical sum not sequential service latency",
        "failure_policy": "no retry/repair; fatal incomplete; all planned attempts and final runtime required",
        "plan": [spec for spec, *_ in planned()],
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != base.bytes_json(manifest()):
        raise ValueError("fixed gate protocol differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError("protocol not committed")
    return base.sha(raw)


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
    decision = decode(evidence["raw"]) if status == "ok" else {"status": status, "decision": None}
    return {
        **spec,
        **decision,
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
    msg, schema = base._warmup_request()
    warm = previous.attempt(msg, {"type": "json_object", "schema": schema})
    private_write(
        directory,
        "warmup.json",
        {"request_sha256": base.digest(base._warmup_request()), "evidence": warm},
    )
    if sparse.evidence_status(warm).startswith("transport:"):
        raise ValueError("warmup transport failed")
    count = 0
    for spec, messages, fmt in planned():
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed before request")
        tokens = sparse.preflight(messages)
        evidence = previous.attempt(messages, fmt)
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
    start = previous.previous._read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
        or not sparse._state_valid(start["runtime"])
    ):
        raise ValueError("start identity differs")
    warmup = previous.previous._read(directory / "warmup.json")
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
        row = interpret(spec, previous.previous._read(path), base.sha(raw))
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    n = len(rows)
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, n + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        previous.validate_finish(
            previous.previous._read(directory / "finish.json"), n, start["runtime"], PLANNED
        )
        if n < PLANNED and (not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    policy.validate_evidence_inventory(directory, expected)
    complete = policy.is_complete(rows, finalized, planned_slots=PLANNED)
    items, baseline = inputs()
    return {
        "protocol_sha256": protocol,
        "baseline_result_sha256": BASELINE_SHA,
        "model_sha256": base.MODELS["kanana"],
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": PLANNED,
        "attempted_calls": n,
        "rows": rows,
        "summary": summarize(items, baseline, rows) if complete else None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    m = p.add_mutually_exclusive_group(required=True)
    for mode in ("freeze", "check", "run", "replay"):
        m.add_argument("--" + mode, action="store_true")
    p.add_argument("--private-dir", type=Path)
    p.add_argument("--model-path", type=Path)
    p.add_argument("--container")
    p.add_argument("--result", type=Path)
    a = p.parse_args()
    if a.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(base.sha(PROTOCOL.read_bytes()))
        return
    if a.check:
        print(check(False))
        return
    if not a.private_dir or not a.result:
        p.error("private directory and result required")
    out = policy.guard_live_result_path(a.private_dir, a.result)
    if a.run:
        if not a.model_path or not a.container:
            p.error("model/container required")
        result = run(a.private_dir, a.model_path, a.container)
    else:
        result = replay(a.private_dir)
    out = policy.guard_live_result_path(a.private_dir, out)
    publish_bytes(out, base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
