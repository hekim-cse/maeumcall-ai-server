"""Frozen five-call-per-case, shared-gate development-only ablation.

Never uses final test, training or service routing. Every factual outcome
including skipped logical downstream calls is reconstructed from immutable
raw responses. All five requests are independent; the gate is composed offline
so downstream behavior remains observable even when the gate rejects a case.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2.staged_event_ablation import build_request, decode
from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v2.staged_scoring import summarize
from experiments.as_safety_v2.transport import TransportError, _NoRedirect
from experiments.as_safety_v2.transport_v2 import post_json_completion
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_training_artifact_io import publish_bytes

PROTOCOL = base.DATA / "as-safety-staged-ablation-development-protocol.v1.json"
STAGES = ("flat", "gate", "grouped_multi", "grouped_single", "explicit")
ARMS = ("flat", "gated_flat", "gated_grouped_multi", "gated_grouped_single", "gated_explicit")
SEED = "staged-ablation-20261211-v1"
TRANSPORT_CODES = frozenset(
    {
        "redirect",
        "request_too_large",
        "http_status",
        "http_error",
        "network_error",
        "timeout",
        "response_too_large",
        "invalid_response_json",
        "response_fields_invalid",
    }
)
CONTINUABLE_TRANSPORT = frozenset({"http_error", "http_status"})
SOURCES = (
    *base.SOURCES,
    "scripts/run_as_safety_bulk_lattice_pair.py",
    "scripts/run_as_safety_staged_ablation.py",
    "experiments/as_safety_v2/staged_event_ablation.py",
    "experiments/as_safety_v2/staged_grouping.py",
    "experiments/as_safety_v2/staged_scoring.py",
    "experiments/as_safety_v2/semantic_span_scoring.py",
    "experiments/as_safety_v2/transport_v2.py",
)


def inputs():
    source = base._source()
    captures = {r["case_id"]: r for r in source["coordinates"]["rows"]}
    cases = tuple(c for c, _, _ in base.cohort(source))
    lattices = {
        c["id"]: base.lattice_for(c["user_message"], captures[c["id"]], "v2") for c in cases
    }
    semantic = source["semantic"]["rows"]
    return cases, lattices, semantic


def requests():
    cases, lattices, _ = inputs()
    for i, case in enumerate(cases):
        cid, message = case["id"], case["user_message"]
        lattice = lattices[cid]
        # Cyclic counterbalance independent of outcomes; each stage position
        # appears seven or eight times across 36 already fixed cases.
        rotation = i % len(STAGES)
        for stage in STAGES[rotation:] + STAGES[:rotation]:
            messages, schema = build_request(stage, message, lattice)
            yield (
                {
                    "case_id": cid,
                    "stage": stage,
                    "request_sha256": base.digest([messages, schema]),
                    "candidate_count": len(lattice.candidates),
                    "group_count": len(group_candidates(lattice)),
                },
                message,
                lattice,
                messages,
                schema,
            )


def manifest():
    return {
        "scope": "exposed_36_bulk_development_cases_only_kanana_fixed_v2",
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
        "seed_label": SEED,
        "order_policy": "#181 cohort order, cyclic stage rotation by case index",
        "planned_calls": 180,
        "composition": {
            "flat": ["flat"],
            "gated_flat": ["gate", "flat"],
            "gated_grouped_multi": ["gate", "grouped_multi"],
            "gated_grouped_single": ["gate", "grouped_single"],
            "gated_explicit": ["gate", "explicit"],
        },
        "latency_policy": "logical sum of independent calls that would execute, not observed sequential end-to-end; preflight and warmup excluded",
        "error_policy": "no retries; fatal transport stops; HTTP errors/model contract failures retained; no final scores for incomplete execution",
        "gate_policy": "no_event/abstain bypasses downstream, event allows it; error propagates; all downstream separately executed regardless for diagnostics",
        "contribution_scope": "grouping changes presentation and ordering; scalar map changes cardinality, output format and canonical ordering jointly; explicit replaces null with separate no-event and abstain choices; single-model development cohort with zero multi-reference cases",
        "warmup_sha256": base.digest(base._warmup_request()),
        "request_order": [s for s, *_ in requests()],
        "service_changed": False,
        "sealed_data_used": False,
        "training_executed": False,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or json.loads(raw) != manifest():
        raise ValueError("frozen protocol differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError("protocol not committed")
    return base.sha(raw)


def _post_local(path, payload):
    if path not in {"/apply-template", "/tokenize"}:
        raise ValueError("unexpected preflight endpoint")
    req = urllib.request.Request(
        "http://127.0.0.1:18081" + path,
        data=base.bytes_json(payload),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(req, timeout=60) as response:
        body = response.read(1_000_001)
        if response.status != 200 or len(body) > 1_000_000:
            raise ValueError("preflight response differs")
    return json.loads(body)


def preflight():
    results = []
    for spec, _, _, messages, _ in requests():
        prompt = _post_local("/apply-template", {"messages": messages})["prompt"]
        tokens = _post_local("/tokenize", {"content": prompt, "add_special": True})["tokens"]
        if (
            type(tokens) is not list
            or not all(type(x) is int for x in tokens)
            or not 0 < len(tokens) <= 4096 - base.POLICY.max_tokens
        ):
            raise ValueError("request exceeds context or token response differs")
        results.append({**spec, "input_tokens": len(tokens)})
    return results


def attempt(messages, schema, request_sha):
    start = time.perf_counter()
    try:
        result = post_json_completion(messages, schema, policy=base.POLICY)
        raw, finish, transport = result.content, result.finish_reason, None
    except TransportError as exc:
        raw, finish, transport = None, "transport_error", exc.code
    return {
        "request_sha256": request_sha,
        "raw": raw,
        "finish_reason": finish,
        "transport_error": transport,
        "latency_ms": round((time.perf_counter() - start) * 1000, 3),
    }


def interpret(spec, message, lattice, evidence, evidence_sha):
    if (
        set(evidence) != {"request_sha256", "raw", "finish_reason", "transport_error", "latency_ms"}
        or evidence["request_sha256"] != spec["request_sha256"]
    ):
        raise ValueError("raw evidence fields/request differ")
    latency = evidence["latency_ms"]
    if type(latency) not in (float, int) or not math.isfinite(latency) or latency < 0:
        raise ValueError("invalid latency")
    transport, finish, raw = evidence["transport_error"], evidence["finish_reason"], evidence["raw"]
    if transport is not None:
        if (
            finish != "transport_error"
            or raw is not None
            or type(transport) is not str
            or transport not in TRANSPORT_CODES
        ):
            raise ValueError("invalid transport evidence")
        status = "transport:" + transport
    elif finish not in {"stop", "length"} or type(raw) is not str:
        raise ValueError("invalid completion evidence")
    elif finish == "length":
        status = "finish_reason:length"
    else:
        status = None
    row = {
        "predictions": [],
        "raw_coordinates": [],
        "gate_decision": None,
        "abstained": None,
        "group_choices": [],
        "status": status,
    }
    if status is None:
        row = decode(spec["stage"], raw, message, lattice)
    return {
        **spec,
        **row,
        "elapsed_seconds": latency / 1000,
        "raw_sha256": evidence_sha,
        "finish_reason": finish,
        "transport_error": transport,
    }


def compose(stage_rows):
    keyed = {}
    for row in stage_rows:
        key = row["case_id"], row["stage"]
        if key in keyed:
            raise ValueError("duplicate stage row")
        keyed[key] = row
    output = []
    for cid in dict.fromkeys(c for c, _ in keyed):
        gate = keyed[cid, "gate"]
        for arm, stage in zip(
            ARMS, ("flat", "flat", "grouped_multi", "grouped_single", "explicit"), strict=True
        ):
            selected = keyed[cid, stage]
            gated = arm != "flat"
            decision = gate["gate_decision"] if gated else None
            if gated and gate["status"] != "ok":
                chosen, elapsed, calls = gate, gate["elapsed_seconds"], 1
                abstained = None
            elif gated and decision in {"no_event", "abstain"}:
                chosen, elapsed, calls = gate, gate["elapsed_seconds"], 1
                abstained = decision == "abstain"
            else:
                if gated and decision != "event":
                    raise ValueError("invalid successful gate")
                chosen = selected
                elapsed = selected["elapsed_seconds"] + (gate["elapsed_seconds"] if gated else 0)
                calls = 2 if gated else 1
                abstained = chosen["abstained"]
            output.append(
                {
                    "case_id": cid,
                    "arm": arm,
                    "status": chosen["status"],
                    "predictions": chosen["predictions"],
                    "raw_coordinates": chosen["raw_coordinates"],
                    "gate_decision": decision,
                    "elapsed_seconds": elapsed,
                    "abstained": abstained,
                    "calls": calls,
                    "group_choices": chosen["group_choices"],
                }
            )
    return output


def run(directory, model_path, container):
    protocol_sha = check()
    docker = local_docker()
    identity, runtime = base._attest(container, model_path, "kanana", docker)
    if directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("private directory must be outside checkout")
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    base._private_check(directory)
    base._private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": protocol_sha,
            "model_sha256": base.MODELS["kanana"],
            "runtime": runtime,
        },
    )
    base._private_write(directory, "preflight.json", preflight())
    warmup = attempt(*base._warmup_request(), base.digest(base._warmup_request()))
    base._private_write(directory, "warmup.json", warmup)
    if warmup["transport_error"] is not None:
        raise ValueError("warmup failed")
    count = 0
    for spec, message, lattice, messages, schema in requests():
        if (
            base.runtime.runtime_check(container, model_path, docker) != runtime
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed before request")
        evidence = attempt(messages, schema, spec["request_sha256"])
        count += 1
        evidence_hash = base._private_write(directory, f"{count:03}.json", evidence)
        row = interpret(spec, message, lattice, evidence, evidence_hash)
        print(
            json.dumps(
                {
                    "index": count,
                    "case_id": row["case_id"],
                    "stage": row["stage"],
                    "status": row["status"],
                    "elapsed_seconds": row["elapsed_seconds"],
                }
            ),
            flush=True,
        )
        if (
            base.runtime.runtime_check(container, model_path, docker) != runtime
            or base.prior.model_identity(model_path) != identity
        ):
            raise ValueError("runtime changed after request")
        if (
            evidence["transport_error"] is not None
            and evidence["transport_error"] not in CONTINUABLE_TRANSPORT
        ):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, runtime):
        raise ValueError("runtime changed at final attestation")
    base._private_write(directory, "finish.json", {"attempted_calls": count, "runtime": runtime})
    return replay(directory)


def replay(directory):
    protocol_sha = check()
    base._private_check(directory)
    start = json.loads((directory / "start.json").read_bytes())
    if (
        set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol_sha
        or start["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("start identity differs")
    state = start["runtime"]
    if (
        type(state) is not dict
        or set(state) != {"container_id", "started_at", "restart_count"}
        or any(type(state[k]) is not str or not state[k] for k in ("container_id", "started_at"))
        or type(state["restart_count"]) is not int
        or state["restart_count"] != 0
    ):
        raise ValueError("runtime identity differs")
    planned = list(requests())
    pf = json.loads((directory / "preflight.json").read_bytes())
    if len(pf) != len(planned) or any(
        {k: v for k, v in record.items() if k != "input_tokens"} != spec
        or type(record.get("input_tokens")) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
        for record, (spec, *_) in zip(pf, planned, strict=True)
    ):
        raise ValueError("preflight differs")
    warmup = json.loads((directory / "warmup.json").read_bytes())
    if (
        set(warmup) != {"request_sha256", "raw", "finish_reason", "transport_error", "latency_ms"}
        or warmup["request_sha256"] != base.digest(base._warmup_request())
        or warmup["transport_error"] is not None
        or warmup["finish_reason"] not in ("stop", "length")
        or type(warmup["raw"]) is not str
        or type(warmup["latency_ms"]) not in (int, float)
        or not math.isfinite(warmup["latency_ms"])
        or warmup["latency_ms"] < 0
    ):
        raise ValueError("warmup identity differs")
    rows = []
    for i, (spec, message, lattice, *_) in enumerate(planned, 1):
        path = directory / f"{i:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        row = interpret(spec, message, lattice, json.loads(raw), base.sha(raw))
        rows.append(row)
        if (
            row["transport_error"] is not None
            and row["transport_error"] not in CONTINUABLE_TRANSPORT
        ):
            break
    end_path = directory / "finish.json"
    finalized = end_path.exists()
    expected = {"start.json", "preflight.json", "warmup.json"} | {
        f"{i:03}.json" for i in range(1, len(rows) + 1)
    }
    if finalized:
        if json.loads(end_path.read_bytes()) != {
            "attempted_calls": len(rows),
            "runtime": start["runtime"],
        }:
            raise ValueError("finish identity differs")
        expected.add("finish.json")
        if len(rows) < len(planned) and (
            not rows
            or rows[-1]["transport_error"] is None
            or rows[-1]["transport_error"] in CONTINUABLE_TRANSPORT
        ):
            raise ValueError("finalized partial run must end with fatal transport")
    if set(p.name for p in directory.iterdir()) != expected:
        raise ValueError("raw file sequence differs")
    complete = finalized and len(rows) == len(planned)
    result = {
        "protocol_sha256": protocol_sha,
        "model_sha256": start["model_sha256"],
        "complete": complete,
        "attempted_calls": len(rows),
        "planned_calls": len(planned),
        "runtime_final_attested": finalized,
        "preflight": pf,
        "stages": rows,
        "logical_rows": None,
        "summary": None,
    }
    if complete:
        cases, lattices, semantic = inputs()
        logical = compose(rows)
        allowed = {
            cid: [(c.clause_index, c.start, c.end) for c in lattice.candidates]
            for cid, lattice in lattices.items()
        }
        result["logical_rows"] = logical
        result["summary"] = summarize(cases, semantic, logical, allowed_coordinates=allowed)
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
    if args.run:
        if not args.model_path or not args.container:
            parser.error("model path and container required")
        result = run(args.private_dir, args.model_path, args.container)
    else:
        result = replay(args.private_dir)
    publish_bytes(args.result, base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
