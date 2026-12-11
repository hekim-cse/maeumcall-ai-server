"""Preregistered two-factor development-only sparse selection comparison.

A group gate is called once per case. Only its non-ordinary groups are visible
in the two filtered selections. Unfiltered/filtered × uncapped/capped are
counterbalanced; no test labels, training, model replacement, or service route.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2.sparse_event_scoring import summarize

from experiments.as_safety_v2.sparse_event_selection import (
    build_gate_request,
    build_selection_request,
    decode_gate,
    decode_selection,
)
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path, private_write
from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v2.transport import TransportError
from experiments.as_safety_v2.transport_v2 import post_json_completion
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_staged_ablation as previous
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

PROTOCOL = base.DATA / "as-safety-sparse-ablation-development-protocol.v1.json"
ARMS = ("flat_uncapped", "flat_capped", "filtered_uncapped", "filtered_capped")
SOURCES = (
    *previous.SOURCES,
    "scripts/run_as_safety_staged_ablation.py",
    "scripts/run_as_safety_sparse_ablation.py",
    "experiments/as_safety_v2/staged_evidence_v2.py",
    "experiments/as_safety_v2/staged_event_ablation_v2.py",
    "experiments/as_safety_v2/sparse_event_selection.py",
    "experiments/as_safety_v2/sparse_event_scoring.py",
)
MAX_SECONDS = 86_400


def coordinates(lattice):
    return [[c.clause_index, c.start, c.end] for c in lattice.candidates]


def group_coordinates(lattice):
    return {
        g.id: [[c.clause_index, c.start, c.end] for c in g.candidates]
        for g in group_candidates(lattice)
    }


def plan():
    cases, lattices, _ = previous.inputs()
    for i, case in enumerate(cases):
        cid, message = case["id"], case["user_message"]
        lattice = lattices[cid]
        rotation = i % len(ARMS)
        stages = ("gate", *ARMS[rotation:], *ARMS[:rotation])
        for stage in stages:
            yield (
                {
                    "case_id": cid,
                    "stage": stage,
                    "candidate_count": len(lattice.candidates),
                    "group_count": len(group_candidates(lattice)),
                },
                message,
                lattice,
            )


def request_for(spec, message, lattice, gate):
    stage = spec["stage"]
    if stage == "gate":
        messages, schema = build_gate_request(message, lattice)
        return messages, schema, None, None
    filtered = stage.startswith("filtered_")
    if filtered:
        if not gate or gate["case_id"] != spec["case_id"] or gate["stage"] != "gate":
            raise ValueError("missing gate dependency")
        if gate["status"] != "ok":
            return None, None, [], "gate_error"
        allowed = [g.id for g in group_candidates(lattice) if gate["decisions"][g.id] != "ordinary"]
        # Retain ambiguous groups. Only an explicit ordinary classification removes.
        if not allowed:
            return None, None, [], "all_groups_ordinary"
    else:
        allowed = None
    messages, schema = build_selection_request(
        message, lattice, allowed_groups=allowed, capped=stage.endswith("_capped")
    )
    return messages, schema, allowed, None


def manifest():
    frozen = []
    for spec, message, lattice in plan():
        if spec["stage"].startswith("filtered_"):
            # Derived request is committed by code + fixed upstream gate raw digest;
            # a model outcome does not select a different branch or test cohort.
            frozen.append({**spec, "request_sha256": None, "dependency": "same-case gate"})
        else:
            messages, schema, _, _ = request_for(spec, message, lattice, None)
            frozen.append(
                {**spec, "request_sha256": base.digest([messages, schema]), "dependency": None}
            )
    return {
        "scope": "exposed_36_fixed_v2_development_cases_kanana_only",
        "source_pins": {k: h for k, (_, h) in base.PINS.items()},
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
        "planned_slots": 180,
        "max_completion_calls": 180,
        "order": "same #182 case order; gate first; four arms cyclic counterbalance",
        "factorial": {
            "cap": "schema maxItems=3 (bounded by eligible groups) vs eligible group count, same prompt",
            "filter": "ordinary only removed; event and abstain retained; one shared gate per case",
        },
        "approval": "all arms same final strict <=3 non-overlap/source order; uncapped sparse-valid >3 retained raw but rejected; no truncation",
        "skip": "gate error propagates or all ordinary terminal no_event; no selection request in either case",
        "latency": "observed completion HTTP; logical filtered sum shared gate plus selection, or gate alone; not service end-to-end; preflight/warmup excluded",
        "failure": "no retries; each HTTP/contract failure retained; fatal local transport/runtime/preflight stops; incomplete runs not scored",
        "warmup_sha256": base.digest(base._warmup_request()),
        "plan": frozen,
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
        raise ValueError("protocol must be committed before calls")
    return base.sha(raw)


def preflight(messages):
    prompt = previous._post_local("/apply-template", {"messages": messages})["prompt"]
    tokens = previous._post_local("/tokenize", {"content": prompt, "add_special": True})["tokens"]
    if (
        type(tokens) is not list
        or not all(type(x) is int for x in tokens)
        or not 0 < len(tokens) <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("input exceeds context or tokenizer failed")
    return len(tokens)


def attempt(messages, schema):
    started = time.perf_counter()
    try:
        c = post_json_completion(messages, schema, policy=base.POLICY)
        raw, finish, transport = c.content, c.finish_reason, None
    except TransportError as exc:
        raw, finish, transport = None, "transport_error", exc.code
    return {
        "raw": raw,
        "finish_reason": finish,
        "transport_error": transport,
        "elapsed_seconds": round(time.perf_counter() - started, 6),
    }


def evidence_status(evidence):
    if type(evidence) is not dict or set(evidence) != {
        "raw",
        "finish_reason",
        "transport_error",
        "elapsed_seconds",
    }:
        raise ValueError("evidence fields differ")
    elapsed = evidence["elapsed_seconds"]
    if (
        type(elapsed) not in (int, float)
        or not 0 <= elapsed <= MAX_SECONDS
        or not math.isfinite(elapsed)
    ):
        raise ValueError("evidence latency differs")
    transport, finish, raw = evidence["transport_error"], evidence["finish_reason"], evidence["raw"]
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in previous.TRANSPORT_CODES
            or finish != "transport_error"
            or raw is not None
        ):
            raise ValueError("transport evidence differs")
        return "transport:" + transport
    if finish not in ("stop", "length") or type(raw) is not str:
        raise ValueError("completion evidence differs")
    return "finish_reason:length" if finish == "length" else "ok"


def blank_selection(status):
    return {
        "status": status,
        "predictions": [],
        "raw_coordinates": [],
        "decision": None,
        "abstained": None,
        "selection_valid": False,
    }


def interpret(spec, message, lattice, gate, record, digest):
    messages, schema, allowed, skip = request_for(spec, message, lattice, gate)
    parent_sha = gate["evidence_sha256"] if spec["stage"].startswith("filtered_") else None
    if record.get("dependency_sha256") != parent_sha:
        raise ValueError("gate dependency differs")
    if skip:
        if record != {"kind": "skip", "dependency_sha256": parent_sha, "reason": skip}:
            raise ValueError("skip evidence differs")
        if skip == "all_groups_ordinary":
            output = {
                "status": "ok",
                "predictions": [],
                "raw_coordinates": [],
                "decision": "no_event",
                "abstained": False,
                "selection_valid": True,
            }
        else:
            output = blank_selection("gate:" + gate["status"])
        return {
            **spec,
            "kind": "skip",
            "skip_reason": skip,
            "request_sha256": None,
            "input_tokens": None,
            "dependency_sha256": parent_sha,
            "evidence_sha256": digest,
            "finish_reason": None,
            "transport_error": None,
            "elapsed_seconds": 0.0,
            "allowed_groups": allowed,
            **output,
        }
    if (
        set(record) != {"kind", "dependency_sha256", "request_sha256", "input_tokens", "evidence"}
        or record["kind"] != "call"
        or record["request_sha256"] != base.digest([messages, schema])
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("call evidence/request differs")
    evidence = record["evidence"]
    status = evidence_status(evidence)
    if spec["stage"] == "gate":
        output = (
            decode_gate(evidence["raw"], message, lattice)
            if status == "ok"
            else {"status": status, "decisions": {}}
        )
    else:
        output = (
            decode_selection(
                evidence["raw"],
                message,
                lattice,
                allowed_groups=allowed,
                capped=spec["stage"].endswith("_capped"),
            )
            if status == "ok"
            else blank_selection(status)
        )
    return {
        **spec,
        "kind": "call",
        "skip_reason": None,
        "request_sha256": record["request_sha256"],
        "input_tokens": record["input_tokens"],
        "dependency_sha256": parent_sha,
        "evidence_sha256": digest,
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "allowed_groups": allowed,
        **output,
    }


def compose(stages):
    cases, lattices, _ = previous.inputs()
    keys = {}
    for row in stages:
        key = row["case_id"], row["stage"]
        if key in keys:
            raise ValueError("duplicate stage row")
        keys[key] = row
    rows = []
    for case in cases:
        cid = case["id"]
        lattice = lattices[cid]
        gate = keys[cid, "gate"]
        groups = group_coordinates(lattice)
        for arm in ARMS:
            stage = keys[cid, arm]
            filtered = arm.startswith("filtered_")
            allowed = stage["allowed_groups"]
            retained = (
                coordinates(lattice)
                if allowed is None
                else [c for gid in allowed for c in groups[gid]]
            )
            rows.append(
                {
                    "case_id": cid,
                    "arm": arm,
                    **{
                        k: stage[k]
                        for k in (
                            "status",
                            "predictions",
                            "raw_coordinates",
                            "decision",
                            "abstained",
                            "selection_valid",
                        )
                    },
                    "elapsed_seconds": stage["elapsed_seconds"]
                    + (gate["elapsed_seconds"] if filtered else 0),
                    "gate_elapsed_seconds": gate["elapsed_seconds"] if filtered else None,
                    "selection_elapsed_seconds": stage["elapsed_seconds"]
                    if stage["kind"] == "call"
                    else None,
                    "calls": int(stage["kind"] == "call") + int(filtered),
                    "retained_coordinates": retained,
                    "gate_decisions": gate["decisions"]
                    if filtered and gate["status"] == "ok"
                    else None,
                }
            )
    return rows


def _state_valid(state):
    return (
        type(state) is dict
        and set(state) == {"container_id", "started_at", "restart_count"}
        and all(type(state[k]) is str and state[k] for k in ("container_id", "started_at"))
        and type(state["restart_count"]) is int
        and state["restart_count"] == 0
    )


def run(directory, model_path, container):
    protocol_sha = check()
    docker = local_docker()
    identity, state = base._attest(container, model_path, "kanana", docker)
    if directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("raw directory must be outside checkout")
    directory.mkdir(mode=0o700, exist_ok=False)
    base._private_check(directory)
    private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol_sha, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    warmup = attempt(*base._warmup_request())
    private_write(
        directory,
        "warmup.json",
        {"request_sha256": base.digest(base._warmup_request()), "evidence": warmup},
    )
    if warmup["transport_error"] is not None:
        raise ValueError("warmup transport failed")
    gate = None
    count = 0
    calls = 0
    for spec, message, lattice in plan():
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed before request")
        messages, schema, _, skip = request_for(spec, message, lattice, gate)
        dependency = gate["evidence_sha256"] if spec["stage"].startswith("filtered_") else None
        if skip:
            record = {"kind": "skip", "dependency_sha256": dependency, "reason": skip}
        else:
            tokens = preflight(messages)
            evidence = attempt(messages, schema)
            calls += 1
            record = {
                "kind": "call",
                "dependency_sha256": dependency,
                "request_sha256": base.digest([messages, schema]),
                "input_tokens": tokens,
                "evidence": evidence,
            }
        count += 1
        digest = private_write(directory, f"{count:03}.json", record)
        row = interpret(spec, message, lattice, gate, record, digest)
        if spec["stage"] == "gate":
            gate = row
        print(
            json.dumps(
                {
                    "slot": count,
                    "calls": calls,
                    "case_id": spec["case_id"],
                    "stage": spec["stage"],
                    "status": row["status"],
                    "elapsed_seconds": row["elapsed_seconds"],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        if (
            base.runtime.runtime_check(container, model_path, docker) != state
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed after request")
        if (
            row["transport_error"] is not None
            and row["transport_error"] not in previous.CONTINUABLE_TRANSPORT
        ):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, state):
        raise ValueError("final runtime differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": calls, "runtime": state},
    )
    return replay(directory)


def replay(directory):
    protocol_sha = check()
    base._private_check(directory)
    start = json.loads((directory / "start.json").read_bytes())
    if (
        set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol_sha
        or start["model_sha256"] != base.MODELS["kanana"]
        or not _state_valid(start["runtime"])
    ):
        raise ValueError("start attestation differs")
    warmup = json.loads((directory / "warmup.json").read_bytes())
    if (
        set(warmup) != {"request_sha256", "evidence"}
        or warmup["request_sha256"] != base.digest(base._warmup_request())
        or evidence_status(warmup["evidence"]).startswith("transport:")
    ):
        raise ValueError("warmup evidence differs")
    stages = []
    gate = None
    calls = 0
    for i, (spec, message, lattice) in enumerate(plan(), 1):
        path = directory / f"{i:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        record = json.loads(raw)
        row = interpret(spec, message, lattice, gate, record, base.sha(raw))
        stages.append(row)
        calls += int(row["kind"] == "call")
        if spec["stage"] == "gate":
            gate = row
        if (
            row["transport_error"] is not None
            and row["transport_error"] not in previous.CONTINUABLE_TRANSPORT
        ):
            break
    expected = {"start.json", "warmup.json"} | {f"{i:03}.json" for i in range(1, len(stages) + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        finish = json.loads((directory / "finish.json").read_bytes())
        if finish != {
            "attempted_slots": len(stages),
            "completion_calls": calls,
            "runtime": start["runtime"],
        }:
            raise ValueError("finish attestation differs")
        if len(stages) < 180 and (
            not stages
            or stages[-1]["transport_error"] is None
            or stages[-1]["transport_error"] in previous.CONTINUABLE_TRANSPORT
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    if set(p.name for p in directory.iterdir()) != expected:
        raise ValueError("evidence sequence differs")
    complete = len(stages) == 180 and finalized
    result = {
        "protocol_sha256": protocol_sha,
        "model_sha256": base.MODELS["kanana"],
        "runtime_final_attested": finalized,
        "complete": complete,
        "attempted_slots": len(stages),
        "completion_calls": calls,
        "planned_slots": 180,
        "stages": stages,
        "rows": None,
        "summary": None,
    }
    if complete:
        cases, lattices, semantic = previous.inputs()
        rows = compose(stages)
        result["rows"] = rows
        result["summary"] = summarize(
            cases,
            semantic,
            rows,
            allowed_coordinates={cid: coordinates(lat) for cid, lat in lattices.items()},
            group_coordinates={cid: group_coordinates(lat) for cid, lat in lattices.items()},
        )
    return result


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
    result_path = guard_result_path(args.private_dir, args.result)
    if result_path.exists() or result_path.is_symlink():
        raise FileExistsError(result_path)
    if args.run:
        if not args.model_path or not args.container:
            parser.error("model path and container required")
        result = run(args.private_dir, args.model_path, args.container)
    else:
        result = replay(args.private_dir)
    result_path = guard_result_path(args.private_dir, result_path)
    publish_bytes(result_path, base.bytes_json(result))
    print(
        f"complete={result['complete']} slots={result['attempted_slots']} calls={result['completion_calls']}"
    )


if __name__ == "__main__":
    main()
