"""Source-only fixed-span negation scope development comparison (not service runtime)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from experiments.as_safety_v2 import negation_scope as scope
from experiments.as_safety_v2 import nonoccurrence_gate as gate
from experiments.as_safety_v2 import semantic_occurrence_ablation as historical
from experiments.as_safety_v2.negation_scope_cohort import PINS, cohort, regression_cohort
from experiments.as_safety_v2.negation_scope_scoring import summarize
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_nonoccurrence_gate as prior_gate
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.audit_as_safety_semantic_occurrence_ablation import validate_ready_warmup

PROTOCOL = base.DATA / "as-safety-negation-scope-development-protocol.v1.json"
ARMS = ("baseline", "gate", "scope")
PLANNED = 78
SOURCES = tuple(
    dict.fromkeys(
        (
            *prior_gate.SOURCES,
            "experiments/as_safety_v2/negation_scope.py",
            "experiments/as_safety_v2/negation_scope_cohort.py",
            "experiments/as_safety_v2/negation_scope_scoring.py",
            "scripts/run_as_safety_negation_scope.py",
            "scripts/audit_as_safety_semantic_occurrence_ablation.py",
            "docs/portfolio/nlu_safety_negation_scope_method.md",
        )
    )
)


def items():
    fresh, regression = cohort(), regression_cohort()
    result = (*fresh, *regression)
    if len(fresh) != 22 or len(regression) != 4 or len({i["id"] for i in result}) != 26:
        raise ValueError("fixed candidate inventory differs")
    return result


def request(arm, item):
    source = item["message"], item["coordinate"]
    if arm == "baseline":
        return historical.build_request("occurrence", "baseline", *source)
    if arm == "gate":
        return gate.build_request(*source)
    if arm == "scope":
        return scope.build_request(*source)
    raise ValueError("unknown arm")


def planned():
    # Rotate all three arms through first/middle/last positions. Pair/source
    # correlations remain and no output can affect a later request.
    for index, item in enumerate(items()):
        offset = index % len(ARMS)
        for arm in ARMS[offset:] + ARMS[:offset]:
            messages, fmt = request(arm, item)
            yield (
                {
                    "item_id": item["id"],
                    "arm": arm,
                    "request_sha256": base.digest([messages, fmt]),
                },
                messages,
                fmt,
            )


def manifest():
    prior = previous.manifest()
    plan = [spec for spec, *_ in planned()]
    if len(plan) != PLANNED:
        raise ValueError("planned call count differs")
    return {
        k: prior[k]
        for k in (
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
        "scope": "human_adopted_ai_authored_fixed_span_development_only",
        "source_pins": {k: digest for k, (_, digest) in PINS.items()},
        "prior_ablation_protocol_sha256": previous.check(False),
        "prior_gate_protocol_sha256": prior_gate.check(False),
        "implementation_pins": {
            name: base.sha((base.ROOT / name).read_bytes()) for name in SOURCES
        },
        "fresh_calls": 66,
        "historical_regression_calls": 12,
        "planned_calls": PLANNED,
        "order_policy": "adopted event order plus historical regression; cyclic arm rotation",
        "arms": {
            "baseline": "historical occurrence classification",
            "gate": "historical factuality head, conservative yes-only composition",
            "scope": "source-only event core, cues and scope edges, conservative typed-link composition",
        },
        "failure_policy": "strict readiness; no retry/repair; fatal incomplete even at last slot; same bytes parsed and hashed",
        "plan": plan,
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != base.bytes_json(manifest()):
        raise ValueError("fixed negation scope protocol differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError("protocol must be committed before model calls")
    return base.sha(raw)


def interpret(spec, record, digest, item):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
        or spec["item_id"] != item["id"]
    ):
        raise ValueError("record request/token differs")
    evidence = record["evidence"]
    status = sparse.evidence_status(evidence)
    if spec["arm"] == "scope":
        outcome = (
            scope.decode(evidence["raw"], item["message"], item["coordinate"])
            if status == "ok"
            else {"status": status, "core": None, "cues": []}
        )
    elif spec["arm"] in ("baseline", "gate"):
        if status != "ok":
            outcome = {"status": status, "decision": None}
        elif spec["arm"] == "baseline":
            outcome = historical.decode("occurrence", "baseline", evidence["raw"])
        else:
            outcome = gate.decode(evidence["raw"])
    else:
        raise ValueError("unknown arm")
    return {
        **spec,
        **outcome,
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
    warmup = {
        "request_sha256": base.digest(base._warmup_request()),
        "evidence": previous.attempt(msg, {"type": "json_object", "schema": schema}),
    }
    private_write(directory, "warmup.json", warmup)
    validate_ready_warmup(warmup)
    indexed = {item["id"]: item for item in items()}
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
        row = interpret(spec, record, digest, indexed[spec["item_id"]])
        print(
            json.dumps(
                {
                    "index": count,
                    "item_id": spec["item_id"],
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


def _read(path):
    return parse_finite_model_json(path.read_bytes().decode("utf-8"))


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
    validate_ready_warmup(_read(directory / "warmup.json"))
    indexed = {item["id"]: item for item in items()}
    rows = []
    for i, (spec, *_) in enumerate(planned(), 1):
        path = directory / f"{i:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        row = interpret(
            spec,
            parse_finite_model_json(raw.decode("utf-8")),
            base.sha(raw),
            indexed[spec["item_id"]],
        )
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    n = len(rows)
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, n + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        previous.validate_finish(_read(directory / "finish.json"), n, start["runtime"], PLANNED)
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
        "summary": summarize(items(), rows) if complete else None,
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
