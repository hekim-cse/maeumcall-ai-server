"""Frozen, small development diagnosis of pointwise single-label collapse."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from experiments import as_safety_pointwise_collapse as contract
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_pointwise as previous
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-pointwise-collapse-development-protocol.v1.json"
REFERENCE_PROTOCOL_SHA = "8a957b66773ed808f505a84156b87995350bb59d1254bbbc4d016cf6695acfa0"
REFERENCE_RESULT_SHA = "603478d7654c813f11e06fdbcdf2ab511d09a0a8608c80b01dcb625a537c172d"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-span-pointwise-development.v1.json"
)
SOURCES = (
    *previous.SOURCES,
    "experiments/as_safety_pointwise_collapse.py",
    "scripts/run_as_safety_pointwise_collapse.py",
)
CONTROLS = (
    ("ES01", "P015", "P008", "truncated"),
    ("ES02", "P010", "P005", "truncated"),
    ("ES05", "P011", "P019", "extended"),
    ("ES06", "P035", "P056", "extended"),
    ("ES11", "P010", "P005", "truncated"),
    ("ES15", "P020", "P031", "extended"),
    ("ES19", "P030", "P025", "truncated"),
    ("ES20", "P052", "P058", "extended"),
)
ARMS = ("baseline", "enum_reverse", "binary", "contrastive")
ORDER = (
    tuple(
        tuple(ARMS[i] for i in row)
        for row in ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
    )
    * 2
)
_digest = reference._digest
_state_digest = reference.state_digest
_save_new = previous._save_new


@dataclass(frozen=True)
class Probe:
    case: dict
    lattice: object
    record: dict
    state: dict
    fixed_ends: dict
    positive: str
    negative: str
    negative_kind: str
    arm: str
    candidate_ids: tuple[str, ...]

    @property
    def ident(self):
        return f"{self.case['id']}-{self.arm}-{'-'.join(self.candidate_ids)}"

    @property
    def args(self):
        return (
            self.arm,
            self.case["user_message"],
            self.lattice,
            self.record["labels"],
            self.state,
            self.fixed_ends,
        )


def _view(probe):
    view = contract.build_request(*probe.args, candidate_ids=probe.candidate_ids)
    if view is None:
        raise ValueError("frozen request absent")
    return view


def _scope(probe):
    return contract.candidate_scope(*probe.args)


def _probes(control, positive, negative, kind, ordering, reverse_first):
    case, _, lattice, record, state, fixed_ends = control
    choices = (negative, positive) if reverse_first else (positive, negative)
    result = []
    for arm in ordering:
        candidates = (
            (choices, choices[::-1]) if arm == "contrastive" else tuple((pid,) for pid in choices)
        )
        for ids in candidates:
            result.append(
                Probe(case, lattice, record, state, fixed_ends, positive, negative, kind, arm, ids)
            )
    return result


def items_for(gate_directory, staged_directory, enum_directory):
    """Use old frozen inputs; no sealed examples and no past model outputs as new labels."""
    if prior.sha(previous.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference pointwise protocol differs")
    old = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if (
        old["protocol_sha256"] != REFERENCE_PROTOCOL_SHA
        or not old["summary"]["complete"]
        or old["summary"]["valid_pairs"] != 20
    ):
        raise ValueError("reference pointwise run incomplete")
    frozen = json.loads(previous.PROTOCOL.read_bytes())
    historical = {r["call_id"]: r for r in old["rows"]}
    controls = {
        item[0]["id"]: item
        for item in previous.items_for(gate_directory, staged_directory, enum_directory)
        if item[1] == "pointwise"
    }
    result = []
    for index, (cid, pos, neg, kind) in enumerate(CONTROLS):
        item = controls[cid]
        case, _, lattice, _, state, fixed_ends = item
        by_id = {c.id: c for c in lattice.candidates}
        gold = {key for key, _ in prior.gold_items(case, "events")}
        scope = previous._scope(*item)
        if (
            pos == neg
            or sum(pos in ids and neg in ids for ids in scope.values()) != 1
            or prior.candidate_key(by_id[pos]) not in gold
            or prior.candidate_key(by_id[neg]) in gold
            or by_id[pos].end != by_id[neg].end
            or by_id[pos].clause_index != by_id[neg].clause_index
            or (kind == "truncated" and by_id[neg].start <= by_id[pos].start)
            or (kind == "extended" and by_id[neg].start >= by_id[pos].start)
        ):
            raise ValueError("reviewed control relation differs")
        if (
            _state_digest(state) != frozen["input_state_sha256"][cid]
            or _state_digest(fixed_ends) != frozen["fixed_ends_sha256"][cid]
            or _state_digest(scope) != frozen["candidate_scope_sha256"][f"{cid}-pointwise"]
        ):
            raise ValueError("reference frozen input differs")
        probes = _probes(item, pos, neg, kind, ORDER[index], index % 2 == 1)
        for probe in probes:
            if _scope(probe) != scope:
                raise ValueError("frozen candidate scope differs")
            if probe.arm == "baseline":
                pid = probe.candidate_ids[0]
                ident = f"{cid}-pointwise-{pid}"
                digest = _digest(_view(probe))
                if (
                    digest != frozen["request_sha256"][ident]
                    or digest != historical[ident]["request_sha256"]
                    or not historical[ident]["contract_valid"]
                    or historical[ident]["label"] != "exact"
                ):
                    raise ValueError("reference candidate request or result differs")
        result.extend(probes)
    return result


def manifest(gate_directory, staged_directory, enum_directory):
    items = items_for(gate_directory, staged_directory, enum_directory)
    requests = {p.ident: _digest(_view(p)) for p in items}
    if len(items) != 64 or len(requests) != len(items):
        raise ValueError("physical request count differs")
    base = json.loads(previous.PROTOCOL.read_bytes())
    for key in ("scope_diagnostics", "aggregation_policy", "pointwise_labels"):
        base.pop(key, None)
    return {
        **base,
        "kind": "exposed_ES_pointwise_collapse_diagnostic",
        "reference_pointwise_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_pointwise_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": [p.ident for p in items],
        "request_sha256": requests,
        "request_sha256_scope": "one_frozen_request_per_physical_call",
        "candidate_scope_sha256": {p.case["id"]: _state_digest(_scope(p)) for p in items},
        "input_state_sha256": {p.case["id"]: _state_digest(p.state) for p in items},
        "fixed_ends_sha256": {p.case["id"]: _state_digest(p.fixed_ends) for p in items},
        "controls": [list(row) for row in CONTROLS],
        "stages": {arm: [arm] for arm in ARMS},
        "batch_policy": {
            "cases_per_batch": 1,
            "restart_between_cases": True,
            "maximum_calls_per_batch": 8,
        },
        "skip_policy": "no_skips",
        "stop_policy": "stop_on_first_contract_transport_or_runtime_failure; complete_valid_control_cases_only; no_retry",
    }


def committed_protocol(gate_directory, staged_directory, enum_directory):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if raw != subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    ):
        raise ValueError("collapse protocol must be committed")
    if protocol != manifest(gate_directory, staged_directory, enum_directory):
        raise ValueError("collapse protocol or frozen inputs differ")
    return protocol, digest


def process_call(probe, fetch, protocol):
    cid = probe.case["id"]
    if (
        _state_digest(probe.state) != protocol["input_state_sha256"][cid]
        or _state_digest(probe.fixed_ends) != protocol["fixed_ends_sha256"][cid]
        or _state_digest(_scope(probe)) != protocol["candidate_scope_sha256"][cid]
    ):
        raise ValueError("frozen state or scope differs")
    view = _view(probe)
    digest = _digest(view)
    if digest != protocol["request_sha256"][probe.ident]:
        raise ValueError("frozen request differs")
    before = _state_digest({"state": probe.state, "fixed_ends": probe.fixed_ends})
    evidence, sha = fetch(view, before)
    row = {
        "id": cid,
        "arm": probe.arm,
        "call_id": probe.ident,
        "candidate_ids": list(probe.candidate_ids),
        "negative_kind": probe.negative_kind,
        "request_sha256": digest,
        "state_before_sha256": before,
        "raw_sha256": sha,
        "latency_ms": evidence["latency_ms"],
        "contract_valid": False,
        "error": None,
    }
    if evidence["transport_error"] is not None or evidence["finish_reason"] != "stop":
        error = evidence["transport_error"]
        row["error"] = f"transport:{error}" if error is not None else "finish_reason"
        return row
    try:
        outcome = contract.validate_response(
            probe.arm, evidence["raw"], *probe.args[1:], candidate_ids=probe.candidate_ids
        )
    except ValidationError as exc:
        row["error"] = exc.code
        return row
    label = outcome["label"]
    if probe.arm == "contrastive":
        picked = {
            "A": probe.candidate_ids[:1],
            "B": probe.candidate_ids[1:],
            "both": probe.candidate_ids,
            "neither": (),
        }[label]
        # Position is explicitly recorded for counterbalanced comparisons.
        row["positive_position"] = "A" if probe.candidate_ids[0] == probe.positive else "B"
        row["positive_accepted"] = probe.positive in picked
        row["negative_rejected"] = probe.negative not in picked
    elif probe.candidate_ids == (probe.positive,):
        row["positive_position"] = "single_positive"
        row["positive_accepted"] = label == "exact"
    else:
        row["positive_position"] = "single_negative"
        row["negative_rejected"] = label != "exact"
    row.update(contract_valid=True, label=label, state_after_sha256=_state_digest(outcome))
    return row


def _complete_cases(rows):
    cases = {}
    for row in rows:
        cases.setdefault(row["id"], []).append(row)
    out = []
    for case in cases.values():
        if (
            len(case) == 8
            and all(r["contract_valid"] for r in case)
            and all(sum(r["arm"] == arm for r in case) == 2 for arm in ARMS)
        ):
            out.append(case)
    return out


def _metrics(cases, arm):
    rows = [row for case in cases for row in case if row["arm"] == arm]
    pos = [r["positive_accepted"] for r in rows if "positive_accepted" in r]
    neg = [r["negative_rejected"] for r in rows if "negative_rejected" in r]
    counts = {}
    for row in rows:
        counts[row["label"]] = counts.get(row["label"], 0) + 1
    pair_outcomes = []
    for case in cases:
        pair = [r for r in case if r["arm"] == arm]
        pair_outcomes.append(
            all(r.get("positive_accepted", True) and r.get("negative_rejected", True) for r in pair)
        )
    latencies = [sum(r["latency_ms"] for r in case if r["arm"] == arm) for case in cases]
    result = {
        "physical_calls": len(rows),
        "positive_accepted": sum(pos),
        "positive_total": len(pos),
        "negative_rejected": sum(neg),
        "negative_total": len(neg),
        "balanced_candidate_accuracy": (sum(pos) + sum(neg)) / (len(pos) + len(neg))
        if pos or neg
        else None,
        "complete_control_correct": sum(pair_outcomes),
        "complete_control_total": len(cases),
        "label_counts": counts,
        "per_pair_http_p50_ms": v1.percentile(latencies, 0.5),
        "per_pair_http_p95_ms": v1.percentile(latencies, 0.95),
        "per_call_http_p50_ms": v1.percentile([r["latency_ms"] for r in rows], 0.5),
    }
    if arm == "contrastive":
        result["orientation"] = {
            orient: {
                "correct": sum(
                    r["positive_accepted"] and r["negative_rejected"]
                    for r in rows
                    if r["positive_position"] == orient
                ),
                "total": sum(r["positive_position"] == orient for r in rows),
            }
            for orient in ("A", "B")
        }
    return result


def summarize(items, rows):
    cases = _complete_cases(rows)
    return {
        "attempted_physical_calls": len(rows),
        "planned_physical_calls": len(items),
        "failed_contract_calls": sum(not row["contract_valid"] for row in rows),
        "valid_control_cases": len(cases),
        "complete": len(rows) == len(items) and len(cases) * 8 == len(items),
        "arms": {arm: _metrics(cases, arm) for arm in ARMS},
        "negative_kind": {
            kind: {
                arm: _metrics([case for case in cases if case[0]["negative_kind"] == kind], arm)
                for arm in ARMS
            }
            for kind in ("truncated", "extended")
        },
    }


def result_for(items, rows, checkpoints, digest):
    return {
        "scope": "exposed_ES_small_balanced_pointwise_collapse_diagnostic_not_live_end_to_end",
        "protocol_sha256": digest,
        "summary": summarize(items, rows),
        "rows": rows,
        "runtime_checkpoints": checkpoints,
    }


def run(directory, gate_directory, staged_directory, enum_directory, model, container):
    protocol, digest = committed_protocol(gate_directory, staged_directory, enum_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    items = items_for(gate_directory, staged_directory, enum_directory)
    v2.wait_ready()
    identity, runtime = v2.attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    rows, checkpoints = [], []
    for batch, (_, batch_items) in enumerate(groupby(items, key=lambda p: p.case["id"]), 1):
        if batch > 1:
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", len(rows), runtime))
        for probe in batch_items:
            if probe.ident != protocol["order"][len(rows)]:
                raise ValueError("frozen call order differs")

            def fetch(view, before, *, runtime=runtime, batch=batch, ident=probe.ident):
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
                    error, raw, finish = exc.code, None, "transport_error"
                evidence = {
                    "raw": raw,
                    "finish_reason": finish,
                    "transport_error": error,
                    "request_sha256": _digest(view),
                    "state_before_sha256": before,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "batch": batch,
                    "runtime": runtime,
                }
                path = directory / f"{ident}.json"
                _save_new(path, evidence)
                if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
                    identity,
                    runtime,
                ):
                    raise ValueError("runtime changed after call")
                return evidence, prior.sha(path)

            started = time.perf_counter()
            row = process_call(probe, fetch, protocol)
            row.update(
                batch=batch, wall_latency_ms=round((time.perf_counter() - started) * 1000, 3)
            )
            _save_new(directory / f"{probe.ident}.summary.json", row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if not row["contract_valid"]:
                break
        if v2.attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "end", len(rows), runtime))
        if not rows[-1]["contract_valid"]:
            break
    result = result_for(items, rows, checkpoints, digest)
    _save_new(directory / "result.json", result)
    return result


def _check_evidence(evidence, view, before, batch, runtime):
    if (
        set(evidence)
        != {
            "raw",
            "finish_reason",
            "transport_error",
            "request_sha256",
            "state_before_sha256",
            "latency_ms",
            "batch",
            "runtime",
        }
        or evidence["request_sha256"] != _digest(view)
        or evidence["state_before_sha256"] != before
        or evidence["batch"] != batch
        or evidence["runtime"] != runtime
        or not reference._finite_latency(evidence["latency_ms"])
    ):
        raise ValueError("request or evidence differs")
    error, raw, finish = evidence["transport_error"], evidence["raw"], evidence["finish_reason"]
    if error is not None:
        if type(error) is not str or not error or raw is not None or finish != "transport_error":
            raise ValueError("request or evidence differs")
    elif type(raw) is not str or not raw.strip() or finish not in ("stop", "length"):
        raise ValueError("request or evidence differs")


def replay(directory, gate_directory, staged_directory, enum_directory):
    protocol, digest = committed_protocol(gate_directory, staged_directory, enum_directory)
    items = items_for(gate_directory, staged_directory, enum_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(protocol["order"]):
        raise ValueError("invalid physical attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        not p.is_file() or p.is_symlink() or p.stat().st_mode & 0o777 != 0o600
        for p in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    rows, checkpoints, expected = [], [], {"result.json"}
    previous_runtime = None
    for batch, (_, batch_items) in enumerate(groupby(items, key=lambda p: p.case["id"]), 1):
        if len(rows) == count:
            break
        checkpoint, runtime = reference._checkpoint_for(directory, batch, "start", len(rows))
        if previous_runtime and (
            previous_runtime["container_id"] != runtime["container_id"]
            or previous_runtime["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        previous_runtime = runtime
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
        for probe in batch_items:
            if len(rows) == count:
                break
            if probe.ident != protocol["order"][len(rows)]:
                raise ValueError("frozen call order differs")

            def fetch(view, before, *, runtime=runtime, batch=batch, ident=probe.ident):
                path = directory / f"{ident}.json"
                evidence = json.loads(path.read_bytes())
                _check_evidence(evidence, view, before, batch, runtime)
                expected.add(path.name)
                return evidence, prior.sha(path)

            row = process_call(probe, fetch, protocol)
            name = f"{probe.ident}.summary.json"
            recorded = json.loads((directory / name).read_bytes())
            wall = recorded["wall_latency_ms"]
            if not reference._finite_latency(wall) or wall + 0.01 < row["latency_ms"]:
                raise ValueError("invalid wall latency")
            row.update(batch=batch, wall_latency_ms=wall)
            if row != recorded:
                raise ValueError("physical summary differs")
            rows.append(row)
            expected.add(name)
        checkpoint, _ = reference._checkpoint_for(directory, batch, "end", len(rows), runtime)
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not row["contract_valid"] for row in rows[:-1])
        or (count < len(items) and rows[-1]["contract_valid"])
        or result != result_for(items, rows, checkpoints, digest)
    ):
        raise ValueError("pointwise collapse replay differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--replay", action="store_true")
    parser.add_argument("--gate-directory", type=Path, required=True)
    parser.add_argument("--staged-directory", type=Path, required=True)
    parser.add_argument("--enum-directory", type=Path, required=True)
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-pointwise-collapse-dev")
    args = parser.parse_args()
    common = (args.gate_directory, args.staged_directory, args.enum_directory)
    if args.prepare:
        protocol = manifest(*common)
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(protocol, stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
    elif args.run:
        print(
            json.dumps(
                run(args.raw_directory, *common, args.model_path, args.container),
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps(replay(args.raw_directory, *common), ensure_ascii=False))


if __name__ == "__main__":
    main()
