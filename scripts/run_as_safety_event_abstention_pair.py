"""Preregistered explicit NONE vs nullable filtered selection on exposed ES only.

The ablation changes abstention representation, not candidate membership or
occurrence labels. Both arms use the fixed historical gate and fresh equal
runtime calls; no historical selection rows enter the paired metrics.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from experiments import as_safety_explicit_abstention as explicit
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-event-abstention-pair-development-protocol.v1.json"
REFERENCE_SHA = "d9334f1e74a070874bbd094168924881890e0f6e6993ddc72f94f67241e2e54d"
SOURCES = (
    *v2.SOURCES,
    "experiments/as_safety_explicit_abstention.py",
    "scripts/run_as_safety_event_abstention_pair.py",
)
ARMS = ("null", "none")
BATCH_CALLS = v2.BATCH_CALLS


def items_for(gate_directory):
    filtered = [
        (case, lattice, record, view)
        for case, arm, lattice, record, view in v1.requests(gate_directory)
        if arm == "filtered"
    ]
    if not filtered:
        raise ValueError("missing filtered control requests")
    items = []
    for index, (case, lattice, record, control) in enumerate(filtered):
        treatment = explicit.build_explicit_abstention_request(
            case["user_message"], lattice, record["labels"]
        )
        if treatment is None or (treatment["candidate_ids"], treatment["group_ids"]) != (
            control["candidate_ids"],
            control["group_ids"],
        ):
            raise ValueError("candidate membership changed")
        order = ARMS if index % 2 == 0 else tuple(reversed(ARMS))
        for arm in order:
            items.append((case, arm, lattice, record, control if arm == "null" else treatment))
    return items


def manifest(gate_directory):
    reference = v2.committed_protocol(gate_directory)
    if prior.sha(v2.PROTOCOL) != REFERENCE_SHA:
        raise ValueError("reference v2 protocol differs")
    items = items_for(gate_directory)
    order = [v1.call_id(case, arm) for case, arm, _, _, _ in items]
    hashes = {
        v1.call_id(case, arm): prior.request_digest(view["messages"], view["schema"])
        for case, arm, _, _, view in items
    }
    if tuple(case["id"] for case, _, _, _, _ in items[::2]) != prior.CASE_IDS:
        raise ValueError("unexpected ES development order")
    if any(
        hashes[f"{case_id}-null"] != reference["request_sha256"][f"{case_id}-filtered"]
        or hashes[f"{case_id}-none"] == hashes[f"{case_id}-null"]
        for case_id in prior.CASE_IDS
    ):
        raise ValueError("ablation or reference request differs")
    return {
        **reference,
        "kind": "exposed_ES_paired_filtered_event_selection_explicit_NONE_abstention",
        "reference_v2_protocol_sha256": REFERENCE_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": order,
        "request_sha256": hashes,
        "arms": {
            "null": "original filtered request, nullable group value",
            "none": "same candidate view, explicit string NONE instead of null",
        },
        "stop_policy": (
            "stop_on_first_contract_transport_or_runtime_failure; "
            "aggregate complete valid pairs only; no_retry; no_prior_selection_rows"
        ),
    }


def committed_protocol(gate_directory):
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest(gate_directory):
        raise ValueError("abstention protocol or frozen input differs")
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != PROTOCOL.read_bytes()
    ):
        raise ValueError("abstention protocol must be committed")
    return protocol


def score(case, arm, lattice, record, view, raw, finish, error=None):
    # The new arm first validates the explicit wire contract, then reuses the
    # identical source-coordinate selection semantics of the nullable arm.
    violation = None
    if arm == "none" and finish == "stop" and error is None:
        try:
            explicit.validate_explicit_abstention_events(
                raw, case["user_message"], lattice, record["labels"]
            )
            raw = json.dumps(
                {
                    key: None if value == explicit.ABSTENTION else value
                    for key, value in json.loads(raw).items()
                },
                ensure_ascii=False,
            )
        except ValidationError as exc:
            violation = exc.code
            raw = "{}"
    row = v1.score(case, "filtered", lattice, record, view, raw, finish, error)
    if violation is not None:
        if row["contract_valid"]:
            raise ValueError("invalid explicit response escaped contract")
        row["error"] = violation
    row["arm"] = arm
    row["abstained_groups"] = (
        row["group_count"] - row["selected"] if row["contract_valid"] else None
    )
    return row


def summarize(coverages, rows):
    # v1's proven paired aggregation is shared without changing its frozen
    # implementation. Rename arm keys back to their actual experiment labels.
    aliases = {"null": "all", "none": "filtered"}
    summary = v1.summarize(
        [dict(row, arm=aliases[row["arm"]]) for row in coverages],
        [dict(row, arm=aliases[row["arm"]]) for row in rows],
    )
    summary["arms"] = {arm: summary["arms"][alias] for arm, alias in aliases.items()}
    by_id = {}
    for row in rows:
        by_id.setdefault(row["id"], {})[row["arm"]] = row
    pairs = [
        pair
        for pair in by_id.values()
        if set(pair) == set(ARMS) and all(row["contract_valid"] for row in pair.values())
    ]
    for arm in ARMS:
        metrics = summary["arms"][arm]["valid_paired_metrics"]
        # Historical gate overhead is common to both arms, not a treatment-only
        # cost; report the same cross-run estimate for each.
        metrics.update(
            prior_gate_plus_selection_p50_ms=v1.percentile(
                [pair[arm]["latency_ms"] + pair[arm]["recorded_gate_latency_ms"] for pair in pairs],
                0.5,
            ),
            prior_gate_plus_selection_p95_ms=v1.percentile(
                [pair[arm]["latency_ms"] + pair[arm]["recorded_gate_latency_ms"] for pair in pairs],
                0.95,
            ),
            abstained_groups=sum(pair[arm]["abstained_groups"] for pair in pairs),
            evaluated_groups=sum(pair[arm]["group_count"] for pair in pairs),
        )
    return summary


def result_for(coverages, rows, checkpoints):
    return {
        "scope": "exposed_ES_paired_explicit_abstention_recorded_gate_not_live_end_to_end",
        "protocol_sha256": prior.sha(PROTOCOL),
        "summary": summarize(coverages, rows),
        "coverage": coverages,
        "rows": rows,
        "runtime_checkpoints": checkpoints,
    }


def run(directory, gate_directory, model, container):
    protocol = committed_protocol(gate_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    items = items_for(gate_directory)
    v2.wait_ready()
    identity, runtime = v2.attest(container, model, docker)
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
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", len(rows), runtime))
        for case, arm, lattice, record, view in items[offset : offset + BATCH_CALLS]:
            ident = v1.call_id(case, arm)
            digest = prior.request_digest(view["messages"], view["schema"])
            if digest != protocol["request_sha256"][ident]:
                raise ValueError("request hash differs")
            if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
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
            if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
                identity,
                runtime,
            ):
                raise ValueError("runtime changed after call")
            row = score(case, arm, lattice, record, view, raw, finish, error)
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
        if v2.attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "end", len(rows), runtime))
        if not rows[-1]["contract_valid"]:
            break
    result = result_for(coverages, rows, checkpoints)
    prior.save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory):
    committed_protocol(gate_directory)
    items = items_for(gate_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(items):
        raise ValueError("invalid attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        f.stat().st_mode & 0o777 != 0o600 for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    checkpoints, runtimes = v2._replay_checkpoints(directory, result, count)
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
        row = score(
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
        raise ValueError("abstention replay differs")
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
    parser.add_argument("--container", default="maeumcall-event-abstention-pair-dev")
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
