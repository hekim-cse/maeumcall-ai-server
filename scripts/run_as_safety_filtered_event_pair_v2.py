"""Paired selection v2: fixed larger local memory and pair-boundary restarts.

This is a distinct, preregistered development run. No v1 output is carried
forward and no failed request is retried. Restarts are fixed across both arms,
only after complete pairs, and readiness checks are excluded from latency.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from experiments.as_safety_v2.transport import TransportError, _NoRedirect, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-filtered-event-pair-development-protocol.v2.json"
MEMORY_BYTES = 10 * 1024**3
BATCH_CALLS = 8
RESTART_TIMEOUT_SECONDS = 10
READINESS_DEADLINE_SECONDS = 120
HEALTH_ENDPOINT = "http://127.0.0.1:18081/health"
SOURCES = (*v1.SOURCES, "scripts/run_as_safety_filtered_event_pair_v2.py")


def manifest(gate_directory):
    base = v1.committed_protocol(gate_directory)
    return {
        **base,
        "kind": "exposed_ES_paired_selection_fixed_recorded_gate_v2_batched_runtime",
        "reference_v1_protocol_sha256": prior.sha(v1.PROTOCOL),
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "runtime": {**base["runtime"], "memory_bytes": MEMORY_BYTES},
        "batch_policy": {
            "calls_per_batch": BATCH_CALLS,
            "restart_between_batches": True,
            "restart_timeout_seconds": RESTART_TIMEOUT_SECONDS,
            "readiness_deadline_seconds": READINESS_DEADLINE_SECONDS,
            "readiness_endpoint": HEALTH_ENDPOINT,
            "require_same_container_id": True,
            "require_changed_started_at": True,
            "restart_count": 0,
        },
        "stop_policy": (
            "stop_on_first_contract_transport_or_runtime_failure; "
            "aggregate complete valid pairs only; no_retry; no_v1_rows"
        ),
    }


def committed_protocol(gate_directory):
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest(gate_directory):
        raise ValueError("v2 protocol or frozen input differs")
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != PROTOCOL.read_bytes()
    ):
        raise ValueError("v2 protocol must be committed")
    return protocol


def runtime_check(container, model, docker):
    inspected = json.loads(docker.output("inspect", container))
    if not isinstance(inspected, list) or len(inspected) != 1:
        raise ValueError("runtime inspect differs")
    data = inspected[0]
    config = data["HostConfig"]
    state = data["State"]
    if (
        data["Image"] != prior.IMAGE
        or config["Memory"] != MEMORY_BYTES
        or config["NanoCpus"] != 2_000_000_000
        or config["PortBindings"] != {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}]}
        or tuple(data["Args"]) != prior.SERVER_ARGS
    ):
        raise ValueError("v2 runtime differs")
    if not state["Running"] or state["OOMKilled"] or data["RestartCount"] != 0:
        raise ValueError("runtime stopped, OOM killed, or automatically restarted")
    if not any(
        m["Source"] == str(model.resolve())
        and m["Destination"] == "/models/kanana.gguf"
        and m["RW"] is False
        for m in data["Mounts"]
    ):
        raise ValueError("model mount differs")
    if not data["Id"] or not state["StartedAt"]:
        raise ValueError("runtime identity absent")
    return {"container_id": data["Id"], "started_at": state["StartedAt"], "restart_count": 0}


def attest(container, model, docker):
    identity = prior.model_identity(model)
    runtime = runtime_check(container, model, docker)
    if prior.model_digest(model) != prior.MODEL_SHA or docker.output(
        "exec", container, "sha256sum", "/models/kanana.gguf"
    ).split() != [prior.MODEL_SHA, "/models/kanana.gguf"]:
        raise ValueError("host or mounted model differs")
    if (
        prior.model_identity(model) != identity
        or runtime_check(container, model, docker) != runtime
    ):
        raise ValueError("runtime or model changed during attestation")
    return identity, runtime


def wait_ready():
    """Poll health only, explicitly bound to localhost; no completion retries."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    deadline = time.monotonic() + READINESS_DEADLINE_SECONDS
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            with opener.open(HEALTH_ENDPOINT, timeout=min(2, remaining)) as response:
                raw = response.read(4097)
                if response.status != 200 or len(raw) > 4096:
                    raise ValueError("invalid health response")
                if json.loads(raw).get("status") == "ok":
                    return
                raise ValueError("unexpected health status")
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise ValueError("unexpected local health response") from exc
        except (urllib.error.URLError, TimeoutError):
            pass
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(1, remaining))
    raise TimeoutError("local health readiness deadline exceeded")


def restart(container, model, docker, old_runtime):
    if runtime_check(container, model, docker) != old_runtime:
        raise ValueError("runtime changed before scheduled restart")
    docker.output("restart", "--timeout", str(RESTART_TIMEOUT_SECONDS), container)
    new_runtime = runtime_check(container, model, docker)
    if (
        new_runtime["container_id"] != old_runtime["container_id"]
        or new_runtime["started_at"] == old_runtime["started_at"]
        or new_runtime["restart_count"] != 0
    ):
        raise ValueError("scheduled restart identity differs")
    wait_ready()
    if runtime_check(container, model, docker) != new_runtime:
        raise ValueError("runtime changed while waiting for health")
    return new_runtime


def _checkpoint(directory, batch, phase, calls, runtime):
    name = f"batch-{batch:02}-{phase}.json"
    path = directory / name
    data = {
        "batch": batch,
        "phase": phase,
        "after_calls": calls,
        "runtime": runtime,
        "model_sha256": prior.MODEL_SHA,
    }
    prior.save_new(path, data)
    return {"file": name, "sha256": prior.sha(path)}


def result_for(coverages, rows, checkpoints):
    return {
        "scope": "exposed_ES_paired_event_selection_recorded_gate_not_live_end_to_end_v2",
        "protocol_sha256": prior.sha(PROTOCOL),
        "summary": v1.summarize(coverages, rows),
        "coverage": coverages,
        "rows": rows,
        "runtime_checkpoints": checkpoints,
    }


def _items(gate_directory):
    items = list(v1.requests(gate_directory))
    if (
        not items
        or len(items) % 2
        or any(
            a[0]["id"] != b[0]["id"] or {a[1], b[1]} != set(v1.ARMS)
            for a, b in zip(items[::2], items[1::2], strict=True)
        )
    ):
        raise ValueError("pair order is incomplete")
    return items


def run(directory, gate_directory, model, container):
    protocol = committed_protocol(gate_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    items = _items(gate_directory)
    wait_ready()
    identity, runtime = attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    coverages = [
        dict(id=c["id"], arm=arm, **v1.coverage(c, lattice, view))
        for c, arm, lattice, _, view in items
    ]
    rows, checkpoints = [], []
    for offset in range(0, len(items), BATCH_CALLS):
        batch = offset // BATCH_CALLS + 1
        if offset:
            runtime = restart(container, model, docker, runtime)
            if attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(_checkpoint(directory, batch, "start", len(rows), runtime))
        for case, arm, lattice, record, view in items[offset : offset + BATCH_CALLS]:
            ident = v1.call_id(case, arm)
            digest = prior.request_digest(view["messages"], view["schema"])
            if digest != protocol["request_sha256"][ident]:
                raise ValueError("request hash differs")
            if (prior.model_identity(model), runtime_check(container, model, docker)) != (
                identity,
                runtime,
            ):
                raise ValueError("runtime changed before call")
            started = time.perf_counter()
            error = None
            try:
                response = post_json_completion(
                    view["messages"], view["schema"], policy=prior.POLICY
                )
                raw, finish = response.content, response.finish_reason
            except TransportError as exc:
                error = exc.code
                raw, finish = None, "transport_error"
            latency = round((time.perf_counter() - started) * 1000, 3)
            path = directory / f"{ident}.json"
            # Save the raw attempt even if subsequent runtime attestation fails.
            # It will not receive a scored summary or finalized result then.
            prior.save_new(
                path,
                {
                    "raw": raw,
                    "finish_reason": finish,
                    "transport_error": error,
                    "request_sha256": digest,
                    "latency_ms": latency,
                    "batch": batch,
                    "runtime": runtime,
                },
            )
            if (prior.model_identity(model), runtime_check(container, model, docker)) != (
                identity,
                runtime,
            ):
                raise ValueError("runtime changed after call")
            row = v1.score(case, arm, lattice, record, view, raw, finish, error)
            row.update(
                raw_sha256=prior.sha(path),
                request_sha256=digest,
                latency_ms=latency,
                recorded_gate_latency_ms=record["latency_ms"],
                batch=batch,
            )
            prior.save_new(directory / f"{ident}.summary.json", row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if not row["contract_valid"]:
                break
        if attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(_checkpoint(directory, batch, "end", len(rows), runtime))
        if not rows[-1]["contract_valid"]:
            break
    result = result_for(coverages, rows, checkpoints)
    prior.save_new(directory / "result.json", result)
    return result


def _replay_checkpoints(directory, result, count):
    expected, runtimes, previous = [], {}, None
    for offset in range(0, count, BATCH_CALLS):
        batch = offset // BATCH_CALLS + 1
        for phase, calls in (("start", offset), ("end", min(offset + BATCH_CALLS, count))):
            name = f"batch-{batch:02}-{phase}.json"
            path = directory / name
            data = json.loads(path.read_bytes())
            runtime = data.get("runtime")
            if (
                type(runtime) is not dict
                or set(runtime) != {"container_id", "started_at", "restart_count"}
                or type(runtime["container_id"]) is not str
                or not runtime["container_id"]
                or type(runtime["started_at"]) is not str
                or not runtime["started_at"]
                or type(runtime["restart_count"]) is not int
                or runtime["restart_count"] != 0
                or data
                != {
                    "batch": batch,
                    "phase": phase,
                    "after_calls": calls,
                    "runtime": runtime,
                    "model_sha256": prior.MODEL_SHA,
                }
            ):
                raise ValueError("invalid runtime checkpoint")
            if phase == "start":
                if previous and (
                    runtime["container_id"] != previous["container_id"]
                    or runtime["started_at"] == previous["started_at"]
                ):
                    raise ValueError("restart checkpoint differs")
                runtimes[batch] = runtime
            elif runtime != runtimes[batch]:
                raise ValueError("runtime changed within batch")
            previous = runtime
            expected.append({"file": name, "sha256": prior.sha(path)})
    if expected != result["runtime_checkpoints"]:
        raise ValueError("runtime checkpoint hashes differ")
    return expected, runtimes


def replay(directory, gate_directory):
    committed_protocol(gate_directory)
    items = _items(gate_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(items):
        raise ValueError("invalid attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        f.stat().st_mode & 0o777 != 0o600 for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    checkpoints, runtimes = _replay_checkpoints(directory, result, count)
    coverages, rows = [], []
    for idx, (case, arm, lattice, record, view) in enumerate(items):
        coverages.append(dict(id=case["id"], arm=arm, **v1.coverage(case, lattice, view)))
        if idx >= count:
            continue
        ident = v1.call_id(case, arm)
        path = directory / f"{ident}.json"
        raw = json.loads(path.read_bytes())
        digest = prior.request_digest(view["messages"], view["schema"])
        batch = idx // BATCH_CALLS + 1
        if (
            raw["request_sha256"] != digest
            or raw["batch"] != batch
            or raw["runtime"] != runtimes[batch]
        ):
            raise ValueError("request or batch evidence differs")
        if (raw["transport_error"] is not None) != (raw["finish_reason"] == "transport_error") or (
            raw["transport_error"] is not None and raw["raw"] is not None
        ):
            raise ValueError("transport evidence differs")
        row = v1.score(
            case,
            arm,
            lattice,
            record,
            view,
            raw["raw"],
            raw["finish_reason"],
            raw["transport_error"],
        )
        row.update(
            raw_sha256=prior.sha(path),
            request_sha256=digest,
            latency_ms=raw["latency_ms"],
            recorded_gate_latency_ms=record["latency_ms"],
            batch=batch,
        )
        if json.loads((directory / f"{ident}.summary.json").read_bytes()) != row:
            raise ValueError("case summary differs")
        rows.append(row)
    expected = {"result.json", *(r["file"] for r in checkpoints)} | {
        name
        for row in rows
        for name in (f"{row['id']}-{row['arm']}.json", f"{row['id']}-{row['arm']}.summary.json")
    }
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (count < len(coverages) and rows[-1]["contract_valid"])
        or result != result_for(coverages, rows, checkpoints)
    ):
        raise ValueError("v2 replay differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--replay", action="store_true")
    parser.add_argument("--gate-directory", type=Path, required=True)
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-filtered-event-pair-dev-v2")
    args = parser.parse_args()
    if args.prepare:
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(manifest(args.gate_directory), stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
    elif args.run:
        print(
            json.dumps(
                run(args.raw_directory, args.gate_directory, args.model_path, args.container),
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps(replay(args.raw_directory, args.gate_directory), ensure_ascii=False))


if __name__ == "__main__":
    main()
