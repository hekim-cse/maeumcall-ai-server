"""Preregistered ES staged inference versus the unchanged filtered null control.

No reviewed labels enter the dynamic requests. The protocol pins source,
initial requests and the transition procedure, and replay reconstructs every
subsequent request from the preceding validated raw response.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import time
from pathlib import Path

from experiments import as_safety_staged_event_selection as staged
from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-staged-event-pair-development-protocol.v1.json"
REFERENCE_SHA = "d9334f1e74a070874bbd094168924881890e0f6e6993ddc72f94f67241e2e54d"
SOURCES = (
    *v2.SOURCES,
    "experiments/as_safety_staged_event_selection.py",
    "scripts/run_as_safety_staged_event_pair.py",
)
ARMS = ("control", "staged")
STAGES = (1, 2, 3, 4)
STAGE_METRICS = (
    "semantic_active_groups",
    "semantic_gold_candidates",
    "semantic_nongold_groups",
    "merged_groups",
    "cluster_count",
    "cluster_gold_candidates",
    "cluster_gold_capacity",
)


def items_for(gate_directory):
    controls = [
        (case, lattice, record, view)
        for case, arm, lattice, record, view in v1.requests(gate_directory)
        if arm == "filtered"
    ]
    items = []
    for index, (case, lattice, record, control) in enumerate(controls):
        first = staged.build_stage_request(1, case["user_message"], lattice, record["labels"], {})
        if first is None or (first["group_ids"], first["candidate_ids"]) != (
            control["group_ids"],
            control["candidate_ids"],
        ):
            raise ValueError("initial stage candidate membership differs")
        for arm in ARMS if index % 2 == 0 else tuple(reversed(ARMS)):
            items.append((case, arm, lattice, record, control))
    return items


def _digest(view):
    return prior.request_digest(view["messages"], view["schema"])


def _initial_view(case, arm, lattice, record, view):
    if arm == "control":
        return view
    return staged.build_stage_request(1, case["user_message"], lattice, record["labels"], {})


def manifest(gate_directory):
    reference = v2.committed_protocol(gate_directory)
    if prior.sha(v2.PROTOCOL) != REFERENCE_SHA:
        raise ValueError("reference protocol differs")
    items = items_for(gate_directory)
    hashes = {
        v1.call_id(case, arm): _digest(_initial_view(case, arm, lattice, record, view))
        for case, arm, lattice, record, view in items
    }
    if tuple(item[0]["id"] for item in items[::2]) != prior.CASE_IDS:
        raise ValueError("case order differs")
    if any(
        hashes[f"{i}-control"] != reference["request_sha256"][f"{i}-filtered"]
        or hashes[f"{i}-staged"] == hashes[f"{i}-control"]
        for i in prior.CASE_IDS
    ):
        raise ValueError("control or treatment requests differ")
    # Dynamic requests cannot be known before preceding stage responses exist.
    # Do not put their eventual hashes into the pre-run manifest.
    return {
        **reference,
        "kind": "exposed_ES_filtered_staged_event_pair",
        "reference_v2_protocol_sha256": REFERENCE_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": [v1.call_id(case, arm) for case, arm, *_ in items],
        "request_sha256": hashes,
        "request_sha256_scope": "control_and_staged_stage1_only",
        "stages": {
            "1": "independent_hazard_semantics_without_occurrence",
            "2": "merge_semantically_identical_active_groups",
            "3": "exact_source_candidate_selection_from_cluster",
            "4": "occurrence_classification",
        },
        "batch_policy": {
            **{k: v for k, v in reference["batch_policy"].items() if k != "calls_per_batch"},
            "pairs_per_batch": 1,
            "maximum_calls_per_batch": 5,
        },
        "skip_policy": "skip_if_builder_returns_none; record_all_skipped_stages",
        "stop_policy": (
            "stop_on_first_contract_transport_or_runtime_failure; "
            "aggregate_complete_valid_pairs_only; no_retry; no_prior_selection_rows"
        ),
    }


def committed_protocol(gate_directory):
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest(gate_directory):
        raise ValueError("staged protocol or frozen input differs")
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != PROTOCOL.read_bytes()
    ):
        raise ValueError("staged protocol must be committed")
    return protocol


def state_digest(state):
    return hashlib.sha256(
        json.dumps(state, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _empty_row(case, arm, lattice, view):
    return {
        "id": case["id"],
        "arm": arm,
        **v1.coverage(case, lattice, view),
        "contract_valid": False,
        "error": None,
        "selected": 0,
        "span_correct": 0,
        "span_occurrence_correct": 0,
        "complete_exact": False,
        "overlap_conflicts": 0,
        "overflow": False,
    }


def score_staged(case, lattice, view, state, outcome):
    gold = prior.gold_items(case, "events")
    gold_spans = {span for span, _ in gold}
    if len(gold_spans) != len(gold):
        raise ValueError("gold span coordinates are not unique")
    groups = {g.id: g for g in group_event_candidates(lattice) if g.id in view["group_ids"]}
    active = {g for g, label in state.get("semantic", {}).items() if label == "hazard"}
    group_gold = {
        key: {prior.candidate_key(c) for c in group.candidates} & gold_spans
        for key, group in groups.items()
    }
    cluster_gold = {}
    for key, representative in state.get("clusters", {}).items():
        cluster_gold.setdefault(representative, set()).update(group_gold[key])
    selected = [(prior.span_key(e["event_span"]), e["occurrence"]) for e in outcome["events"]]
    semantic_gold = set().union(*(group_gold[g] for g in active))
    # Different clusters have disjoint candidate coordinates; count each
    # cluster's capacity for at most one exact event, not only its gold union.
    cluster_union = set().union(*cluster_gold.values())
    if sum(len(s) for s in cluster_gold.values()) != len(cluster_union):
        raise ValueError("gold candidate coordinates shared by clusters")
    row = _empty_row(case, "staged", lattice, view)
    row.update(
        contract_valid=True,
        selected=len(selected),
        span_correct=sum(span in gold_spans for span, _ in selected),
        span_occurrence_correct=sum(item in gold for item in selected),
        complete_exact=selected == gold and not outcome["overlap_conflicts"],
        overlap_conflicts=len(outcome["overlap_conflicts"]),
        overflow=len(selected) > 3,
        semantic_active_groups=len(active),
        semantic_gold_candidates=len(semantic_gold),
        semantic_nongold_groups=sum(not group_gold[g] for g in active),
        merged_groups=len(active) - len(cluster_gold),
        cluster_count=len(cluster_gold),
        cluster_gold_candidates=len(cluster_union),
        cluster_gold_capacity=sum(bool(s) for s in cluster_gold.values()),
    )
    return row


def process_arm(case, arm, lattice, record, view, fetch, protocol):
    """Shared live/replay state machine. fetch receives only request, IDs, hash."""
    row = _empty_row(case, arm, lattice, view)
    state, steps = {}, []
    initial_digest = protocol["request_sha256"][v1.call_id(case, arm)]
    for stage in (0,) if arm == "control" else STAGES:
        request = (
            view
            if stage == 0
            else staged.build_stage_request(
                stage, case["user_message"], lattice, record["labels"], state
            )
        )
        before = state_digest(state)
        if request is None:
            if stage in (0, 1):
                raise ValueError("initial request absent")
            steps.append({"stage": stage, "called": False, "state_sha256": before})
            continue
        digest = _digest(request)
        if stage in (0, 1) and digest != initial_digest:
            raise ValueError("initial request hash differs")
        evidence, sha = fetch(stage, request, before)
        step = {
            "stage": stage,
            "called": True,
            "request_sha256": digest,
            "state_before_sha256": before,
            "raw_sha256": sha,
            "latency_ms": evidence["latency_ms"],
            "error": None,
        }
        steps.append(step)
        raw, finish, error = (
            evidence["raw"],
            evidence["finish_reason"],
            evidence["transport_error"],
        )
        if arm == "control":
            row = v1.score(case, "filtered", lattice, record, view, raw, finish, error)
            row["arm"] = arm
            step["error"] = row["error"]
            break
        if error is not None or finish != "stop":
            step["error"] = f"transport:{error}" if error else "finish_reason"
            row["error"] = step["error"]
            break
        try:
            state = staged.validate_stage_response(
                stage, raw, case["user_message"], lattice, record["labels"], state
            )
        except ValidationError as exc:
            step["error"] = exc.code
            row["error"] = exc.code
            break
        step["state_after_sha256"] = state_digest(state)
    else:
        outcome = staged.final_events(state, case["user_message"], lattice, record["labels"])
        row = score_staged(case, lattice, view, state, outcome)
    row.update(
        request_sha256=initial_digest,
        latency_ms=round(sum(s.get("latency_ms", 0) for s in steps), 3),
        recorded_gate_latency_ms=record["latency_ms"],
        physical_calls=sum(s["called"] for s in steps),
        stages=steps,
    )
    return row


def summarize(coverages, rows):
    aliases = {"control": "all", "staged": "filtered"}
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
    # Keep the inherited arm-attempt count distinct from physical model calls.
    summary["attempted_arm_rows"] = summary.pop("attempted_calls")
    summary["planned_arm_rows"] = summary.pop("planned_calls")
    summary["physical_calls"] = sum(row["physical_calls"] for row in rows)
    summary["max_planned_physical_calls"] = len(coverages) // 2 * 5
    for arm in ARMS:
        valid = [pair[arm] for pair in pairs]
        metrics = summary["arms"][arm]["valid_paired_metrics"]
        metrics.update(
            physical_calls=sum(row["physical_calls"] for row in valid),
            wall_latency_p50_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.5),
            wall_latency_p95_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.95),
            prior_gate_plus_selection_p50_ms=v1.percentile(
                [r["latency_ms"] + r["recorded_gate_latency_ms"] for r in valid], 0.5
            ),
            prior_gate_plus_selection_p95_ms=v1.percentile(
                [r["latency_ms"] + r["recorded_gate_latency_ms"] for r in valid], 0.95
            ),
        )
    treatment_rows = [pair["staged"] for pair in pairs]
    summary["staged_diagnostics"] = {
        **{name: sum(row[name] for row in treatment_rows) for name in STAGE_METRICS},
        "calls_by_stage": {
            str(stage): sum(
                s["called"] for row in treatment_rows for s in row["stages"] if s["stage"] == stage
            )
            for stage in STAGES
        },
    }
    return summary


def result_for(coverages, rows, checkpoints):
    return {
        "scope": "exposed_ES_staged_event_pair_recorded_gate_not_live_end_to_end",
        "protocol_sha256": prior.sha(PROTOCOL),
        "summary": summarize(coverages, rows),
        "coverage": coverages,
        "rows": rows,
        "runtime_checkpoints": checkpoints,
    }


def _coverages(items):
    return [
        dict(id=c["id"], arm=arm, **v1.coverage(c, lattice, view))
        for c, arm, lattice, _, view in items
    ]


def _raw_path(directory, ident, stage):
    return directory / f"{ident}-stage{stage}.json"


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
    coverages, rows, checkpoints = _coverages(items), [], []
    calls = 0
    for offset in range(0, len(items), 2):
        batch = offset // 2 + 1
        if offset:
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", calls, runtime))
        for case, arm, lattice, record, view in items[offset : offset + 2]:
            ident = v1.call_id(case, arm)

            def fetch(stage, request, before, *, runtime=runtime, batch=batch, ident=ident):
                if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
                    identity,
                    runtime,
                ):
                    raise ValueError("runtime changed before call")
                started = time.perf_counter()
                error = None
                try:
                    response = post_json_completion(
                        request["messages"], request["schema"], policy=prior.POLICY
                    )
                    raw, finish = response.content, response.finish_reason
                except TransportError as exc:
                    error = exc.code
                    raw, finish = None, "transport_error"
                evidence = {
                    "raw": raw,
                    "finish_reason": finish,
                    "transport_error": error,
                    "request_sha256": _digest(request),
                    "state_before_sha256": before,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "stage": stage,
                    "batch": batch,
                    "runtime": runtime,
                }
                path = _raw_path(directory, ident, stage)
                prior.save_new(path, evidence)
                if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
                    identity,
                    runtime,
                ):
                    raise ValueError("runtime changed after call")
                return evidence, prior.sha(path)

            started = time.perf_counter()
            row = process_arm(case, arm, lattice, record, view, fetch, protocol)
            row.update(
                batch=batch,
                wall_latency_ms=round((time.perf_counter() - started) * 1000, 3),
            )
            calls += row["physical_calls"]
            prior.save_new(directory / f"{ident}.summary.json", row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if not row["contract_valid"]:
                break
        if v2.attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "end", calls, runtime))
        if not rows[-1]["contract_valid"]:
            break
    result = result_for(coverages, rows, checkpoints)
    prior.save_new(directory / "result.json", result)
    return result


def _checkpoint_for(directory, batch, phase, calls, expected_runtime=None):
    name = f"batch-{batch:02}-{phase}.json"
    path = directory / name
    data = json.loads(path.read_bytes())
    runtime = data.get("runtime")
    if (
        type(runtime) is not dict
        or set(runtime) != {"container_id", "started_at", "restart_count"}
        or any(
            type(runtime[k]) is not str or not runtime[k] for k in ("container_id", "started_at")
        )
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
        or (expected_runtime is not None and runtime != expected_runtime)
    ):
        raise ValueError("invalid runtime checkpoint")
    return {"file": name, "sha256": prior.sha(path)}, runtime


def _finite_latency(value):
    return type(value) in {int, float} and math.isfinite(value) and value >= 0


def replay(directory, gate_directory):
    protocol = committed_protocol(gate_directory)
    items = items_for(gate_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(items):
        raise ValueError("invalid arm attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        not f.is_file() or f.is_symlink() or f.stat().st_mode & 0o777 != 0o600
        for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    coverages, rows, checkpoints = _coverages(items), [], []
    expected = {"result.json"}
    calls, previous = 0, None
    for offset in range(0, count, 2):
        batch = offset // 2 + 1
        checkpoint, runtime = _checkpoint_for(directory, batch, "start", calls)
        if previous and (
            previous["container_id"] != runtime["container_id"]
            or previous["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        previous = runtime
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
        for case, arm, lattice, record, view in items[offset : min(offset + 2, count)]:
            ident = v1.call_id(case, arm)

            def fetch(stage, request, before, *, runtime=runtime, batch=batch, ident=ident):
                path = _raw_path(directory, ident, stage)
                evidence = json.loads(path.read_bytes())
                if (
                    set(evidence)
                    != {
                        "raw",
                        "finish_reason",
                        "transport_error",
                        "request_sha256",
                        "state_before_sha256",
                        "latency_ms",
                        "stage",
                        "batch",
                        "runtime",
                    }
                    or evidence["request_sha256"] != _digest(request)
                    or evidence["state_before_sha256"] != before
                    or evidence["stage"] != stage
                    or evidence["runtime"] != runtime
                    or evidence["batch"] != batch
                    or not _finite_latency(evidence["latency_ms"])
                    or (evidence["transport_error"] is not None)
                    != (evidence["finish_reason"] == "transport_error")
                    or (
                        evidence["transport_error"] is not None
                        and (
                            evidence["raw"] is not None
                            or type(evidence["transport_error"]) is not str
                        )
                    )
                    or (
                        evidence["transport_error"] is None
                        and (
                            type(evidence["raw"]) is not str
                            or evidence["finish_reason"] not in ("stop", "length")
                        )
                    )
                ):
                    raise ValueError("dynamic request or evidence differs")
                expected.add(path.name)
                return evidence, prior.sha(path)

            row = process_arm(case, arm, lattice, record, view, fetch, protocol)
            name = f"{ident}.summary.json"
            recorded = json.loads((directory / name).read_bytes())
            wall = recorded["wall_latency_ms"]
            if not _finite_latency(wall) or wall + 0.01 < row["latency_ms"]:
                raise ValueError("invalid wall latency")
            row.update(batch=batch, wall_latency_ms=wall)
            if row != recorded:
                raise ValueError("case summary differs")
            rows.append(row)
            calls += row["physical_calls"]
            expected.add(name)
        checkpoint, _ = _checkpoint_for(directory, batch, "end", calls, runtime)
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (count < len(items) and rows[-1]["contract_valid"])
        or result != result_for(coverages, rows, checkpoints)
    ):
        raise ValueError("staged replay differs")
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
    parser.add_argument("--container", default="maeumcall-staged-event-pair-dev")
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
