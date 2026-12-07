"""Fixed paired event selection: all candidates vs recorded-gate filtered view."""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import subprocess
import time
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_filtered_group_selection import (
    build_filtered_request,
    validate_filtered_events,
)
from experiments.as_safety_grouped_event_selection import (
    group_event_candidates,
    grouped_event_messages,
    grouped_event_schema,
    validate_grouped_events,
)
from experiments.as_safety_hazard_presence_gate import validate_gate
from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_local_docker import local_docker
from scripts.run_as_safety_hazard_presence_gate import attest

PROTOCOL = prior.DATA / "as-safety-filtered-event-pair-development-protocol.v1.json"
GATE_PROTOCOL = prior.DATA / "as-safety-hazard-presence-gate-development-protocol.v1.json"
GATE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-hazard-presence-es-development.v1.json"
)
GATE_PROTOCOL_SHA = "00375edf0421388cbbd0dfbe509c2ae917526dd4f2ae10a74bd3e7af85a58b8c"
GATE_RESULT_SHA = "47069030f3b0d2d9e0d1314d0b4497d53c673789255a2a47e46122c56f0177c3"
GROUP_PROTOCOL = prior.DATA / "as-safety-grouped-event-selection-development-protocol.v1.json"
GROUP_PROTOCOL_SHA = "5f793f1b2aed9cf1aea365594b8b85ce4b2d7ca4a8d9217cdf5e455b031d5dca"
ARMS = ("all", "filtered")
SOURCES = (
    *prior.SOURCES,
    "experiments/as_safety_grouped_event_selection.py",
    "experiments/as_safety_hazard_presence_gate.py",
    "experiments/as_safety_filtered_group_selection.py",
    "scripts/run_as_safety_hazard_presence_gate.py",
    "scripts/run_as_safety_filtered_event_pair.py",
)


def _pinned_json(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"pinned evidence differs: {path.name}")
    return json.loads(raw)


def gate_records(directory):
    result = _pinned_json(GATE_RESULT, GATE_RESULT_SHA)
    protocol = _pinned_json(GATE_PROTOCOL, GATE_PROTOCOL_SHA)
    rows = result["rows"]
    if not result["complete"] or [r["id"] for r in rows] != list(prior.CASE_IDS):
        raise ValueError("recorded gate result is incomplete")
    records = {}
    for case, row in zip(prior.fixture(), rows, strict=True):
        if not row["contract_valid"]:
            raise ValueError("invalid recorded gate")
        evidence = _pinned_json(directory / f"{case['id']}.json", row["raw_sha256"])
        if (
            evidence["finish_reason"] != "stop"
            or evidence["transport_error"] is not None
            or evidence["request_sha256"] != protocol["request_sha256"]["es"][case["id"]]
            or evidence["latency_ms"] != row["latency_ms"]
        ):
            raise ValueError("gate evidence differs")
        records[case["id"]] = {
            "labels": validate_gate(evidence["raw"], case["user_message"]),
            "raw_sha256": row["raw_sha256"],
            "latency_ms": row["latency_ms"],
        }
    return records


def requests(gate_directory):
    kiwi = Kiwi()
    records = gate_records(gate_directory)
    for idx, case in enumerate(prior.fixture()):
        msg = case["user_message"]
        lattice = build_event_lattice(msg, kiwi)
        groups = group_event_candidates(lattice)
        baseline = {
            "messages": grouped_event_messages(msg, lattice),
            "schema": grouped_event_schema(lattice),
            "group_ids": tuple(g.id for g in groups),
            "candidate_ids": tuple(c.id for c in lattice.candidates),
        }
        filtered = build_filtered_request(msg, lattice, records[case["id"]]["labels"])
        if filtered is None:
            # For this fixed pair protocol an empty arm cannot be silently replaced
            # by all candidates or a model call. A new protocol is required.
            raise ValueError(f"{case['id']}: empty filtered view, no model request")
        arms = ARMS if idx % 2 == 0 else tuple(reversed(ARMS))
        for arm in arms:
            yield case, arm, lattice, records[case["id"]], baseline if arm == "all" else filtered


def call_id(case, arm):
    return f"{case['id']}-{arm}"


def coverage(case, lattice, view):
    ids = set(view["candidate_ids"])
    visible = {prior.candidate_key(c) for c in lattice.candidates if c.id in ids}
    gold = prior.gold_items(case, "events")
    return {
        "expected": len(gold),
        "included": sum(span in visible for span, _ in gold),
        "candidate_count": len(ids),
        "group_count": len(view["group_ids"]),
    }


def score(case, arm, lattice, record, view, raw, finish, error=None):
    row = {
        "id": case["id"],
        "arm": arm,
        **coverage(case, lattice, view),
        "contract_valid": False,
        "error": None,
        "selected": 0,
        "span_correct": 0,
        "span_occurrence_correct": 0,
        "complete_exact": False,
        "overlap_conflicts": 0,
        "overflow": False,
    }
    if error is not None or finish != "stop":
        row["error"] = f"transport:{error}" if error else "finish_reason"
        return row
    try:
        outcome = (
            validate_grouped_events(raw, case["user_message"], lattice)
            if arm == "all"
            else validate_filtered_events(raw, case["user_message"], lattice, record["labels"])
        )
    except ValidationError as exc:
        row["error"] = exc.code
        return row
    gold = prior.gold_items(case, "events")
    gold_spans = {span for span, _ in gold}
    selected = [(prior.span_key(e["event_span"]), e["occurrence"]) for e in outcome["events"]]
    row.update(
        contract_valid=True,
        selected=len(selected),
        span_correct=sum(span in gold_spans for span, _ in selected),
        span_occurrence_correct=sum(item in gold for item in selected),
        complete_exact=selected == gold and not outcome["overlap_conflicts"],
        overlap_conflicts=len(outcome["overlap_conflicts"]),
        overflow=len(selected) > 3,
    )
    return row


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    index = int(position)
    return round(
        ordered[index]
        + (position - index) * (ordered[min(index + 1, len(ordered) - 1)] - ordered[index]),
        3,
    )


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def summarize(coverages, rows):
    valid_pairs = []
    by_case = {}
    for row in rows:
        by_case.setdefault(row["id"], {})[row["arm"]] = row
    for case_id in prior.CASE_IDS:
        pair = by_case.get(case_id, {})
        if set(pair) == set(ARMS) and all(r["contract_valid"] for r in pair.values()):
            valid_pairs.append(pair)
    metrics = {}
    for arm in ARMS:
        planned = [r for r in coverages if r["arm"] == arm]
        attempted = [r for r in rows if r["arm"] == arm]
        valid = [p[arm] for p in valid_pairs]
        totals = {
            name: sum(row[name] for row in valid)
            for name in (
                "expected",
                "included",
                "selected",
                "span_correct",
                "span_occurrence_correct",
                "complete_exact",
                "overlap_conflicts",
                "overflow",
            )
        }
        totals.update(
            span_recall=ratio(totals["span_correct"], totals["expected"]),
            span_omission_rate=ratio(
                totals["expected"] - totals["span_correct"], totals["expected"]
            ),
            span_precision=ratio(totals["span_correct"], totals["selected"]),
            strict_recall=ratio(totals["span_occurrence_correct"], totals["expected"]),
            strict_precision=ratio(totals["span_occurrence_correct"], totals["selected"]),
            strict_omission_rate=ratio(
                totals["expected"] - totals["span_occurrence_correct"], totals["expected"]
            ),
            complete_case_rate=ratio(totals["complete_exact"], len(valid_pairs)),
            conditional_span_recall=ratio(totals["span_correct"], totals["included"]),
            wrong_span_selections=totals["selected"] - totals["span_correct"],
            gold_missing_from_candidates=totals["expected"] - totals["included"],
            included_but_not_selected=totals["included"] - totals["span_correct"],
            latency_p50_ms=percentile([r["latency_ms"] for r in valid], 0.5),
            latency_p95_ms=percentile([r["latency_ms"] for r in valid], 0.95),
        )
        metrics[arm] = {
            "planned_cases": len(planned),
            "attempted_cases": len(attempted),
            "valid_contract_cases": sum(r["contract_valid"] for r in attempted),
            "all_planned_candidate_coverage": {
                name: sum(r[name] for r in planned)
                for name in ("expected", "included", "candidate_count", "group_count")
            },
            "valid_paired_metrics": totals,
        }
    metrics["filtered"]["valid_paired_metrics"].update(
        prior_gate_plus_selection_p50_ms=percentile(
            [
                p["filtered"]["latency_ms"] + p["filtered"]["recorded_gate_latency_ms"]
                for p in valid_pairs
            ],
            0.5,
        ),
        prior_gate_plus_selection_p95_ms=percentile(
            [
                p["filtered"]["latency_ms"] + p["filtered"]["recorded_gate_latency_ms"]
                for p in valid_pairs
            ],
            0.95,
        ),
    )
    paired_deltas = [p["filtered"]["latency_ms"] - p["all"]["latency_ms"] for p in valid_pairs]
    return {
        "attempted_calls": len(rows),
        "planned_calls": len(coverages),
        "valid_paired_cases": len(valid_pairs),
        "both_attempted_cases": sum(set(pair) == set(ARMS) for pair in by_case.values()),
        "failed_contract_calls": sum(not row["contract_valid"] for row in rows),
        "complete": len(valid_pairs) == len(prior.CASE_IDS),
        "arms": metrics,
        "span_hits_improved_cases": sum(
            p["filtered"]["span_correct"] > p["all"]["span_correct"] for p in valid_pairs
        ),
        "span_hits_regressed_cases": sum(
            p["filtered"]["span_correct"] < p["all"]["span_correct"] for p in valid_pairs
        ),
        "selection_latency_paired_delta_median_ms": round(statistics.median(paired_deltas), 3)
        if paired_deltas
        else None,
        "identical_request_controls": [
            p["all"]["id"]
            for p in valid_pairs
            if p["all"]["request_sha256"] == p["filtered"]["request_sha256"]
        ],
    }


def manifest(gate_directory):
    items = list(requests(gate_directory))
    baseline_protocol = _pinned_json(GROUP_PROTOCOL, GROUP_PROTOCOL_SHA)
    if any(
        prior.request_digest(view["messages"], view["schema"])
        != baseline_protocol["request_sha256"][case["id"]]
        for case, arm, _, _, view in items
        if arm == "all"
    ):
        raise ValueError("baseline request differs from original grouped selection")
    return {
        "kind": "exposed_ES_paired_selection_fixed_recorded_gate",
        "fixture_sha256": prior.FIXTURE_SHA,
        "reference_group_protocol_sha256": GROUP_PROTOCOL_SHA,
        "kiwi_version": kiwipiepy.__version__,
        "gate_protocol_sha256": GATE_PROTOCOL_SHA,
        "gate_result_sha256": GATE_RESULT_SHA,
        "gate_raw_sha256": {case["id"]: record["raw_sha256"] for case, _, _, record, _ in items},
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "model_sha256": prior.MODEL_SHA,
        "image_digest": prior.IMAGE,
        "server_args": list(prior.SERVER_ARGS),
        "runtime": {
            "cpu": 2,
            "memory_bytes": 4 * 1024**3,
            "context": 4096,
            "threads": 2,
            "parallel": 1,
        },
        "request_policy": {
            "max_tokens": prior.POLICY.max_tokens,
            "temperature": prior.POLICY.temperature,
            "repeat_penalty": prior.POLICY.repeat_penalty,
            "stop": list(prior.POLICY.stop),
            "timeout_seconds": prior.POLICY.timeout_seconds,
            "seed": prior.POLICY.seed,
        },
        "order": [call_id(case, arm) for case, arm, _, _, _ in items],
        "request_sha256": {
            call_id(case, arm): prior.request_digest(view["messages"], view["schema"])
            for case, arm, _, _, view in items
        },
        "stop_policy": "stop_on_first_contract_or_transport_failure; aggregate complete valid pairs only; no_retry",
    }


def committed_protocol(gate_directory):
    protocol = json.loads(PROTOCOL.read_bytes())
    if protocol != manifest(gate_directory):
        raise ValueError("protocol or frozen input differs")
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != PROTOCOL.read_bytes()
    ):
        raise ValueError("protocol must be committed")
    return protocol


def result_for(coverages, rows):
    return {
        "scope": "exposed_ES_paired_event_selection_recorded_gate_not_live_end_to_end",
        "protocol_sha256": prior.sha(PROTOCOL),
        "summary": summarize(coverages, rows),
        "coverage": coverages,
        "rows": rows,
    }


def run(directory, gate_directory, model, container):
    protocol = committed_protocol(gate_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    runtime = attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    items = list(requests(gate_directory))
    coverages = [
        dict(id=c["id"], arm=arm, **coverage(c, lattice, view))
        for c, arm, lattice, _, view in items
    ]
    rows = []
    for case, arm, lattice, record, view in items:
        ident = call_id(case, arm)
        digest = prior.request_digest(view["messages"], view["schema"])
        if digest != protocol["request_sha256"][ident]:
            raise ValueError("request hash differs")
        if (prior.model_identity(model), prior._runtime_check(container, model, docker)) != runtime:
            raise ValueError("runtime changed")
        started = time.perf_counter()
        error = None
        try:
            response = post_json_completion(view["messages"], view["schema"], policy=prior.POLICY)
            raw, finish = response.content, response.finish_reason
        except TransportError as exc:
            error = exc.code
            raw, finish = None, "transport_error"
        latency = round((time.perf_counter() - started) * 1000, 3)
        if (prior.model_identity(model), prior._runtime_check(container, model, docker)) != runtime:
            raise ValueError("runtime changed")
        path = directory / f"{ident}.json"
        prior.save_new(
            path,
            {
                "raw": raw,
                "finish_reason": finish,
                "transport_error": error,
                "request_sha256": digest,
                "latency_ms": latency,
            },
        )
        row = score(case, arm, lattice, record, view, raw, finish, error)
        row.update(
            raw_sha256=prior.sha(path),
            request_sha256=digest,
            latency_ms=latency,
            recorded_gate_latency_ms=record["latency_ms"],
        )
        prior.save_new(directory / f"{ident}.summary.json", row)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        if not row["contract_valid"]:
            break
    if attest(container, model, docker) != runtime:
        raise ValueError("final attestation differs")
    result = result_for(coverages, rows)
    prior.save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory):
    committed_protocol(gate_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= 2 * len(prior.CASE_IDS):
        raise ValueError("invalid attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        f.stat().st_mode & 0o777 != 0o600 for f in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    coverages, rows = [], []
    for case, arm, lattice, record, view in requests(gate_directory):
        coverages.append(dict(id=case["id"], arm=arm, **coverage(case, lattice, view)))
        if len(rows) == count:
            continue
        ident = call_id(case, arm)
        path = directory / f"{ident}.json"
        raw = json.loads(path.read_bytes())
        digest = prior.request_digest(view["messages"], view["schema"])
        if raw["request_sha256"] != digest:
            raise ValueError("request hash differs")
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
        )
        if json.loads((directory / f"{ident}.summary.json").read_bytes()) != row:
            raise ValueError("case summary differs")
        rows.append(row)
    expected = {"result.json"} | {
        name
        for row in rows
        for name in (f"{row['id']}-{row['arm']}.json", f"{row['id']}-{row['arm']}.summary.json")
    }
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (count < len(coverages) and rows[-1]["contract_valid"])
        or result != result_for(coverages, rows)
    ):
        raise ValueError("replay differs")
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
    parser.add_argument("--container", default="maeumcall-filtered-event-pair-dev")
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
