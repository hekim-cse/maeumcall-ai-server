"""Frozen ES binary controls: model-native templates and decoding ablation.

Only the response_format field differs between the two generation arms. Model
identity is checked on the host and in the local container. Malformed model
outputs and HTTP errors are diagnostic outcomes, not retries or abstentions.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import subprocess
import time
import urllib.error
import urllib.request
from itertools import groupby
from pathlib import Path

from experiments import as_safety_inference_runtime as contract
from experiments.as_safety_v2.transport import (
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    _NoRedirect,
)
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_pointwise_collapse as collapse
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-inference-runtime-development-protocol.v1.json"
REFERENCE_PROTOCOL_SHA = "1f1717ad9d83d4ce7a9da07bee56a419851c337e72930be73f048d72e1a992e9"
REFERENCE_RESULT_SHA = "c2a02f3e47716f791b2dfce8724443c7fb56d2eb095281f1d258014b23abb2e2"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-pointwise-collapse-development.v1.json"
)
MODEL_SHA = {
    "kanana": prior.MODEL_SHA,
    "qwen": "b46661073c18e5b56a41fa320975f866a00def1ff08feef4718e013258896f8c",
}
MODEL_ALIAS = "/models/kanana.gguf"
ENDPOINT = "http://127.0.0.1:18081"
ARMS = ("constrained", "unconstrained")
SOURCES = (
    *collapse.SOURCES,
    "experiments/as_safety_inference_runtime.py",
    "scripts/run_as_safety_inference_runtime.py",
)
_save_new = collapse._save_new
_digest = collapse._state_digest


def _http(route, payload=None):
    """One explicitly local, bounded HTTP call; capture HTTP failures as evidence."""
    if route not in ("/v1/chat/completions", "/apply-template", "/props"):
        raise ValueError("unexpected runtime diagnostic endpoint")
    if route == "/props" and payload is not None:
        raise ValueError("properties endpoint is read-only")
    encoded = (
        None
        if payload is None
        else json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    )
    if encoded is not None and len(encoded) > MAX_REQUEST_BYTES:
        raise ValueError("diagnostic request too large")
    req = urllib.request.Request(
        ENDPOINT + route,
        data=encoded,
        method="GET" if encoded is None else "POST",
        headers={"Content-Type": "application/json"} if encoded is not None else {},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    started = time.perf_counter()
    status, raw, error = None, None, None
    try:
        try:
            with opener.open(req, timeout=prior.POLICY.timeout_seconds) as response:
                status = response.status
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raw, error = None, "response_too_large"
        else:
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                raw, error = None, "response_encoding"
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError):
        raw, error = None, "network_failure"
    except v2.TransportError:
        raw, error = None, "redirect"
    return {
        "status": status,
        "body": raw,
        "transport_error": error,
        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
    }


def _body(response):
    if response["transport_error"] is not None or response["status"] != 200:
        return None
    try:
        return json.loads(response["body"])
    except (ValueError, TypeError):
        return None


def _properties_summary(response):
    props = _body(response)
    template = props.get("chat_template") if isinstance(props, dict) else None
    path = props.get("model_path") if isinstance(props, dict) else None
    if path is not None and path != MODEL_ALIAS:
        raise ValueError("server reported a different mounted model")
    return {
        "http_status": response["status"],
        "model_path_matches": path == MODEL_ALIAS,
        "template_sha256": hashlib.sha256(template.encode()).hexdigest()
        if isinstance(template, str) and template
        else None,
        "template_bytes": len(template.encode()) if isinstance(template, str) else None,
    }


def _template_summary(probe, response):
    rendered = _body(response)
    prompt = rendered.get("prompt") if isinstance(rendered, dict) else None
    if not isinstance(prompt, str):
        return {"http_status": response["status"], "audit": None}
    return {
        "http_status": response["status"],
        "audit": contract.audit_template(prompt, collapse._view(probe)["messages"]),
    }


def _payload(probe, arm):
    view = collapse._view(probe)
    return contract.build_payload(arm, view["messages"], view["schema"], policy=prior.POLICY)


def _ident(probe, arm):
    return f"{probe.case['id']}-{probe.candidate_ids[0]}-{arm}"


def _template_ident(probe):
    return f"{probe.case['id']}-{probe.candidate_ids[0]}-template"


def items_for(gate_directory, staged_directory, enum_directory):
    if prior.sha(collapse.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference collapse protocol differs")
    historic = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if (
        historic["protocol_sha256"] != REFERENCE_PROTOCOL_SHA
        or not historic["summary"]["complete"]
        or historic["summary"]["valid_control_cases"] != 8
    ):
        raise ValueError("reference collapse run incomplete")
    old = {row["call_id"]: row for row in historic["rows"]}
    frozen = json.loads(collapse.PROTOCOL.read_bytes())
    probes = [
        probe
        for probe in collapse.items_for(gate_directory, staged_directory, enum_directory)
        if probe.arm == "binary"
    ]
    if len(probes) != 16:
        raise ValueError("binary control count differs")
    for probe in probes:
        view = collapse._view(probe)
        digest = collapse._digest(view)
        if (
            digest != old[probe.ident]["request_sha256"]
            or digest != frozen["request_sha256"][probe.ident]
            or old[probe.ident]["label"] != "exact"
            or not old[probe.ident]["contract_valid"]
        ):
            raise ValueError("reference binary request/result differs")
    return probes


def _calls(probes, model_name):
    # Each complete case sees both arms twice. Switch arm order within each
    # consecutive case and between models to reduce within-case cache bias.
    invert = int(model_name == "qwen")
    for index, probe in enumerate(probes):
        arms = ARMS if (index + invert) % 2 == 0 else ARMS[::-1]
        for arm in arms:
            yield probe, arm


def manifest(gate_directory, staged_directory, enum_directory):
    probes = items_for(gate_directory, staged_directory, enum_directory)
    template_requests = {
        _template_ident(probe): _digest({"messages": collapse._view(probe)["messages"]})
        for probe in probes
    }
    requests = {
        _ident(probe, arm): _digest(_payload(probe, arm)) for probe, arm in _calls(probes, "kanana")
    }
    if len(template_requests) != 16 or len(requests) != 32:
        raise ValueError("request manifest differs")
    for probe in probes:
        constrained = _payload(probe, "constrained")
        free = _payload(probe, "unconstrained")
        if {k: v for k, v in constrained.items() if k != "response_format"} != free:
            raise ValueError("decoding arm changed another field")
    return {
        "kind": "exposed_ES_binary_decoding_model_2x2_diagnostic",
        "reference_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "model_sha256": MODEL_SHA,
        "model_order": list(MODEL_SHA),
        "image": prior.IMAGE,
        "server_args": list(prior.SERVER_ARGS),
        "runtime": {"memory_bytes": v2.MEMORY_BYTES, "cpus": 2, "port": 18081},
        "controls": [list(row) for row in collapse.CONTROLS],
        "order": {name: [_ident(p, arm) for p, arm in _calls(probes, name)] for name in MODEL_SHA},
        "requests_sha256": requests,
        "template_requests_sha256": template_requests,
        "planned_generation_calls": 64,
        "planned_template_calls": 32,
        "planned_properties_calls": 2,
        "batch_policy": "restart between cases; four generation calls per case/model",
        "stop_policy": "stop on network/runtime fatal; invalid output and HTTP status are outcomes; no retry",
        "scoring_policy": "complete matched cases; invalid outputs counted wrong; no repair",
    }


def committed_protocol(gate_directory, staged_directory, enum_directory):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    if raw != subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    ):
        raise ValueError("runtime protocol must be committed")
    if protocol != manifest(gate_directory, staged_directory, enum_directory):
        raise ValueError("runtime protocol or frozen input differs")
    return protocol, hashlib.sha256(raw).hexdigest()


def _attest(container, model, docker, model_name):
    identity = prior.model_identity(model)
    runtime = v2.runtime_check(container, model, docker)
    digest = MODEL_SHA[model_name]
    if prior.model_digest(model) != digest or docker.output(
        "exec", container, "sha256sum", MODEL_ALIAS
    ).split() != [digest, MODEL_ALIAS]:
        raise ValueError("host or mounted model digest differs")
    if (
        prior.model_identity(model) != identity
        or v2.runtime_check(container, model, docker) != runtime
    ):
        raise ValueError("model/runtime changed during attestation")
    return identity, runtime


def _evidence(directory, name, route, payload, runtime, fetch):
    path = directory / f"{name}.json"
    outcome = fetch(route, payload)
    _save_new(
        path,
        {
            "route": route,
            "request_sha256": _digest(payload),
            "runtime": runtime,
            **outcome,
        },
    )
    return outcome, prior.sha(path)


def _row(probe, arm, response, evidence_hash):
    body = _body(response)
    parsed = contract.parse_completion(body)
    if response["transport_error"] is not None or response["status"] != 200:
        parsed.update(
            label=None,
            contract_valid=False,
            error=response["transport_error"] or f"http_{response['status']}",
        )
    is_positive = probe.candidate_ids == (probe.positive,)
    expected = "exact" if is_positive else "not_exact"
    return {
        "id": probe.case["id"],
        "call_id": _ident(probe, arm),
        "candidate_id": probe.candidate_ids[0],
        "arm": arm,
        "is_positive": is_positive,
        "negative_kind": probe.negative_kind,
        "request_sha256": _digest(_payload(probe, arm)),
        "evidence_sha256": evidence_hash,
        "http_status": response["status"],
        "transport_error": response["transport_error"],
        "latency_ms": response["latency_ms"],
        **parsed,
        "correct": parsed["contract_valid"] and parsed["label"] == expected,
    }


def _complete_cases(rows):
    groups = {}
    for row in rows:
        groups.setdefault(row["id"], []).append(row)
    return [group for group in groups.values() if len(group) == 4]


def _metrics(rows):
    pos = [r for r in rows if r["is_positive"]]
    neg = [r for r in rows if not r["is_positive"]]
    labels = {}
    for row in rows:
        label = row["label"] or "INVALID"
        labels[label] = labels.get(label, 0) + 1
    pairs = {}
    for r in rows:
        pairs.setdefault(r["id"], []).append(r)
    return {
        "attempted": len(rows),
        "contract_valid": sum(r["contract_valid"] for r in rows),
        "positive_accepted": sum(r["correct"] for r in pos),
        "positive_total": len(pos),
        "negative_rejected": sum(r["correct"] for r in neg),
        "negative_total": len(neg),
        "balanced_candidate_accuracy": sum(r["correct"] for r in rows) / len(rows)
        if rows
        else None,
        "complete_control_correct": sum(
            len(p) == 2 and all(r["correct"] for r in p) for p in pairs.values()
        ),
        "complete_control_total": len(pairs),
        "label_counts": labels,
        "per_pair_http_p50_ms": v1.percentile(
            [sum(r["latency_ms"] for r in p) for p in pairs.values()], 0.5
        ),
        "per_pair_http_p95_ms": v1.percentile(
            [sum(r["latency_ms"] for r in p) for p in pairs.values()], 0.95
        ),
        "per_call_http_p50_ms": v1.percentile([r["latency_ms"] for r in rows], 0.5),
    }


def result_for(model_name, digest, rows, templates, properties, checkpoints):
    cases = _complete_cases(rows)
    return {
        "scope": "exposed_ES_binary_decoding_model_diagnostic_not_live_end_to_end",
        "model": model_name,
        "model_sha256": MODEL_SHA[model_name],
        "protocol_sha256": digest,
        "summary": {
            "planned_generation_calls": 32,
            "attempted_generation_calls": len(rows),
            "complete_cases": len(cases),
            "complete": len(rows) == 32 and len(cases) == 8,
            "arms": {
                arm: _metrics([r for group in cases for r in group if r["arm"] == arm])
                for arm in ARMS
            },
        },
        "rows": rows,
        "template_audits": templates,
        "properties": properties,
        "runtime_checkpoints": checkpoints,
    }


def _checkpoint(directory, batch, phase, runtime, count, model_name):
    name = f"batch-{batch:02}-{phase}.json"
    path = directory / name
    _save_new(
        path,
        {
            "batch": batch,
            "phase": phase,
            "runtime": runtime,
            "after_calls": count,
            "model_sha256": MODEL_SHA[model_name],
        },
    )
    return {"file": name, "sha256": prior.sha(path)}


def run(directory, gate_directory, staged_directory, enum_directory, model_name, model, container):
    protocol, digest = committed_protocol(gate_directory, staged_directory, enum_directory)
    probes = items_for(gate_directory, staged_directory, enum_directory)
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence directory must be outside repository")
    docker = local_docker()
    v2.wait_ready()
    identity, runtime = _attest(container, model, docker, model_name)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    rows, templates, checkpoints = [], [], []

    def fetch(route, payload):
        if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
            identity,
            runtime,
        ):
            raise ValueError("model/runtime changed before call")
        return _http(route, payload)

    def verify_runtime():
        if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
            identity,
            runtime,
        ):
            raise ValueError("model/runtime changed after call")

    response, sha = _evidence(directory, "props", "/props", None, runtime, fetch)
    verify_runtime()
    properties = {**_properties_summary(response), "evidence_sha256": sha}
    if response["transport_error"] is not None:
        return _finish(directory, model_name, digest, rows, templates, properties, checkpoints)
    stopped = False
    for batch, (_, group) in enumerate(
        groupby(_calls(probes, model_name), key=lambda p: p[0].case["id"]), 1
    ):
        if batch > 1:
            runtime = v2.restart(container, model, docker, runtime)
            if _attest(container, model, docker, model_name) != (identity, runtime):
                raise ValueError("model/runtime changed at restart")
        checkpoints.append(_checkpoint(directory, batch, "start", runtime, len(rows), model_name))
        seen_templates = set()
        for probe, arm in group:
            template_id = _template_ident(probe)
            if template_id not in seen_templates:
                payload = {"messages": collapse._view(probe)["messages"]}
                if protocol["template_requests_sha256"][template_id] != _digest(payload):
                    raise ValueError("frozen template request differs")
                response, sha = _evidence(
                    directory, template_id, "/apply-template", payload, runtime, fetch
                )
                verify_runtime()
                templates.append(
                    {
                        "call_id": template_id,
                        **_template_summary(probe, response),
                        "evidence_sha256": sha,
                        "transport_error": response["transport_error"],
                    }
                )
                seen_templates.add(template_id)
                if response["transport_error"] is not None:
                    stopped = True
                    break
            ident = _ident(probe, arm)
            payload = _payload(probe, arm)
            if ident != protocol["order"][model_name][len(rows)] or protocol["requests_sha256"][
                ident
            ] != _digest(payload):
                raise ValueError("frozen generation request differs")
            response, sha = _evidence(
                directory, ident, "/v1/chat/completions", payload, runtime, fetch
            )
            verify_runtime()
            row = _row(probe, arm, response, sha)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if response["transport_error"] is not None:
                stopped = True
                break
        if _attest(container, model, docker, model_name) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(_checkpoint(directory, batch, "end", runtime, len(rows), model_name))
        if stopped:
            break
    return _finish(directory, model_name, digest, rows, templates, properties, checkpoints)


def _finish(directory, model_name, digest, rows, templates, properties, checkpoints):
    result = result_for(model_name, digest, rows, templates, properties, checkpoints)
    _save_new(directory / "result.json", result)
    return result


def _read_private(directory, name, expected):
    path = directory / name
    expected.add(name)
    return json.loads(path.read_bytes()), prior.sha(path)


def _checked_response(directory, name, route, payload, runtime, expected):
    record, sha = _read_private(directory, f"{name}.json", expected)
    if (
        set(record)
        != {"route", "request_sha256", "runtime", "status", "body", "transport_error", "latency_ms"}
        or record["route"] != route
        or record["request_sha256"] != _digest(payload)
        or record["runtime"] != runtime
        or not reference._finite_latency(record["latency_ms"])
    ):
        raise ValueError("evidence metadata differs")
    if record["transport_error"] is not None and record["transport_error"] not in (
        "network_failure",
        "redirect",
        "response_too_large",
        "response_encoding",
    ):
        raise ValueError("unexpected transport failure")
    status = record["status"]
    if status is not None and (type(status) is not int or not 100 <= status <= 599):
        raise ValueError("invalid HTTP status")
    body = record["body"]
    if record["transport_error"] is not None:
        if body is not None:
            raise ValueError("transport failure contains a body")
    elif status is None or type(body) is not str or len(body.encode()) > MAX_RESPONSE_BYTES:
        raise ValueError("invalid response evidence")
    return {k: record[k] for k in ("status", "body", "transport_error", "latency_ms")}, sha


def _read_checkpoint(directory, batch, phase, count, runtime, model_name, expected):
    name = f"batch-{batch:02}-{phase}.json"
    record, sha = _read_private(directory, name, expected)
    if (
        set(record) != {"batch", "phase", "runtime", "after_calls", "model_sha256"}
        or record["batch"] != batch
        or record["phase"] != phase
        or record["after_calls"] != count
        or record["model_sha256"] != MODEL_SHA[model_name]
    ):
        raise ValueError("checkpoint metadata differs")
    snapshot = record["runtime"]
    if (
        type(snapshot) is not dict
        or set(snapshot) != {"container_id", "started_at", "restart_count"}
        or type(snapshot["container_id"]) is not str
        or not snapshot["container_id"]
        or type(snapshot["started_at"]) is not str
        or not snapshot["started_at"]
        or snapshot["restart_count"] != 0
        or (runtime is not None and snapshot != runtime)
    ):
        raise ValueError("invalid runtime checkpoint")
    return {"file": name, "sha256": sha}, snapshot


def replay(directory, gate_directory, staged_directory, enum_directory, model_name):
    protocol, digest = committed_protocol(gate_directory, staged_directory, enum_directory)
    probes = items_for(gate_directory, staged_directory, enum_directory)
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence directory must be outside repository")
    if (
        directory.is_symlink()
        or directory.stat().st_mode & 0o777 != 0o700
        or any(
            not p.is_file() or p.is_symlink() or p.stat().st_mode & 0o777 != 0o600
            for p in directory.iterdir()
        )
    ):
        raise ValueError("private evidence mode differs")
    expected = {"result.json"}
    stored = json.loads((directory / "result.json").read_bytes())
    props_record = json.loads((directory / "props.json").read_bytes())
    runtime = props_record["runtime"]
    response, sha = _checked_response(directory, "props", "/props", None, runtime, expected)
    properties = {**_properties_summary(response), "evidence_sha256": sha}
    rows, templates, checkpoints = [], [], []
    stopped = response["transport_error"] is not None
    for batch, (_, group) in enumerate(
        groupby(_calls(probes, model_name), key=lambda p: p[0].case["id"]), 1
    ):
        if stopped:
            break
        checkpoint, snapshot = _read_checkpoint(
            directory,
            batch,
            "start",
            len(rows),
            runtime if batch == 1 else None,
            model_name,
            expected,
        )
        if batch > 1 and (
            snapshot["container_id"] != runtime["container_id"]
            or snapshot["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        runtime = snapshot
        checkpoints.append(checkpoint)
        seen_templates = set()
        for probe, arm in group:
            template_id = _template_ident(probe)
            if template_id not in seen_templates:
                payload = {"messages": collapse._view(probe)["messages"]}
                if protocol["template_requests_sha256"][template_id] != _digest(payload):
                    raise ValueError("frozen template request differs")
                response, sha = _checked_response(
                    directory, template_id, "/apply-template", payload, runtime, expected
                )
                templates.append(
                    {
                        "call_id": template_id,
                        **_template_summary(probe, response),
                        "evidence_sha256": sha,
                        "transport_error": response["transport_error"],
                    }
                )
                seen_templates.add(template_id)
                if response["transport_error"] is not None:
                    stopped = True
                    break
            ident = _ident(probe, arm)
            payload = _payload(probe, arm)
            if ident != protocol["order"][model_name][len(rows)] or protocol["requests_sha256"][
                ident
            ] != _digest(payload):
                raise ValueError("frozen generation request differs")
            response, sha = _checked_response(
                directory, ident, "/v1/chat/completions", payload, runtime, expected
            )
            rows.append(_row(probe, arm, response, sha))
            if response["transport_error"] is not None:
                stopped = True
                break
        checkpoint, _ = _read_checkpoint(
            directory, batch, "end", len(rows), runtime, model_name, expected
        )
        checkpoints.append(checkpoint)
    rebuilt = result_for(model_name, digest, rows, templates, properties, checkpoints)
    if {p.name for p in directory.iterdir()} != expected or rebuilt != stored:
        raise ValueError("inference runtime replay differs")
    return rebuilt


def aggregate(kanana_directory, qwen_directory, gate_directory, staged_directory, enum_directory):
    if kanana_directory.resolve() == qwen_directory.resolve():
        raise ValueError("model evidence directories must differ")
    common = (gate_directory, staged_directory, enum_directory)
    results = {
        name: replay(directory, *common, name)
        for name, directory in (("kanana", kanana_directory), ("qwen", qwen_directory))
    }
    case_sets = [
        {group[0]["id"] for group in _complete_cases(result["rows"])} for result in results.values()
    ]
    shared = set.intersection(*case_sets)
    return {
        "scope": "exposed_ES_binary_decoding_cross_model_development_diagnostic_not_live_end_to_end",
        "protocol_sha256": results["kanana"]["protocol_sha256"],
        "planned_generation_calls": 64,
        "attempted_generation_calls": sum(len(result["rows"]) for result in results.values()),
        "matched_complete_cases": len(shared),
        "complete": all(r["summary"]["complete"] for r in results.values()),
        "matched_arms": {
            name: {
                arm: _metrics([r for r in result["rows"] if r["id"] in shared and r["arm"] == arm])
                for arm in ARMS
            }
            for name, result in results.items()
        },
        "models": results,
    }


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("prepare", "run", "replay", "aggregate"):
        modes.add_argument(f"--{mode}", action="store_true")
    parser.add_argument("--gate-directory", type=Path, required=True)
    parser.add_argument("--staged-directory", type=Path, required=True)
    parser.add_argument("--enum-directory", type=Path, required=True)
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--kanana-directory", type=Path)
    parser.add_argument("--qwen-directory", type=Path)
    parser.add_argument("--model-name", choices=tuple(MODEL_SHA))
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-inference-runtime-dev")
    args = parser.parse_args()
    common = (args.gate_directory, args.staged_directory, args.enum_directory)
    if args.prepare:
        protocol = manifest(*common)
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(protocol, stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
        return
    if args.aggregate:
        if args.kanana_directory is None or args.qwen_directory is None:
            parser.error("aggregate requires both model evidence directories")
        result = aggregate(args.kanana_directory, args.qwen_directory, *common)
    elif args.run:
        if args.raw_directory is None or args.model_name is None or args.model_path is None:
            parser.error("run requires raw directory, model name, and model path")
        result = run(args.raw_directory, *common, args.model_name, args.model_path, args.container)
    else:
        if args.raw_directory is None or args.model_name is None:
            parser.error("replay requires raw directory and model name")
        result = replay(args.raw_directory, *common, args.model_name)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
