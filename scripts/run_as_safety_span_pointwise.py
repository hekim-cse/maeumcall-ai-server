"""Frozen pointwise semantic candidate diagnostic, not a live safety decision.

All candidates are assessed separately with identical recorded fixed ends.
Each case has one original selection and one independent call per candidate;
only unique exact labels are selected and no call uses another response.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from itertools import groupby
from pathlib import Path

from experiments import as_safety_span_pointwise as contract
from experiments import as_safety_staged_event_selection as staged
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_ranking_boundary as span
from scripts import run_as_safety_span_refinement as refinement
from scripts import run_as_safety_span_syntax_rank as ranking
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-span-pointwise-development-protocol.v1.json"
REFERENCE_PROTOCOL_SHA = "77b08c9a8f2c8a087743abfe702a65d99f4f943a6823ae9be46ea4ea9fad25b1"
REFERENCE_RESULT_SHA = "1d1a1727fee35e1f4a69f6ce9edd094a40f3ec438752f0df33a0492659d23cb9"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-span-syntax-rank-development.v1.json"
)
SOURCES = (
    *ranking.SOURCES,
    "experiments/as_safety_span_pointwise.py",
    "scripts/run_as_safety_span_pointwise.py",
)
ARMS = contract.ARMS
ORDER = (ARMS, ARMS[::-1]) * 10
_digest = reference._digest
_state_digest = reference.state_digest
_save_new = span._save_new


def _args(case, arm, lattice, record, state, fixed_ends):
    return arm, case["user_message"], lattice, record["labels"], state, fixed_ends


def _scope(*item):
    return contract.candidate_scope(*_args(*item))


def _initial_view(*item, candidate_id=None):
    view = contract.build_request(*_args(*item), candidate_id=candidate_id)
    if view is None:
        raise ValueError("fixed-end request absent")
    return view


def _ident(item, pid=None):
    ident = v1.call_id(*item[:2])
    return ident if pid is None else f"{ident}-{pid}"


def _planned(item):
    if item[1] == "original":
        return (None,)
    return tuple(pid for ids in _scope(*item).values() for pid in ids)


def items_for(gate_directory, staged_directory, enum_directory):
    """Reconstruct fixed ends and verify the previous frozen original request."""
    if prior.sha(ranking.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference rank protocol differs")
    historical = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if (
        historical["protocol_sha256"] != REFERENCE_PROTOCOL_SHA
        or not historical["summary"]["complete"]
        or historical["summary"]["valid_quadruplets"] != 20
    ):
        raise ValueError("reference rank run incomplete")
    frozen = json.loads(ranking.PROTOCOL.read_bytes())
    originals = {r["id"]: r for r in historical["rows"] if r["arm"] == "original"}
    controls = [
        item
        for item in ranking.items_for(gate_directory, staged_directory, enum_directory)
        if item[1] == "original"
    ]
    if tuple(item[0]["id"] for item in controls) != prior.CASE_IDS:
        raise ValueError("recorded case order differs")
    items = []
    for index, (case, _, lattice, record, state, fixed_ends) in enumerate(controls):
        cid = case["id"]
        ident = f"{cid}-original"
        item = (case, "original", lattice, record, state, fixed_ends)
        digest = _digest(_initial_view(*item))
        if (
            digest != frozen["request_sha256"][ident]
            or digest != originals[cid]["request_sha256"]
            or _state_digest(_scope(*item)) != frozen["candidate_scope_sha256"][ident]
            or _state_digest(state) != frozen["input_state_sha256"][cid]
            or _state_digest(fixed_ends) != frozen["fixed_ends_sha256"][cid]
        ):
            raise ValueError("reference original inputs differ")
        for arm in ORDER[index]:
            items.append((case, arm, lattice, record, state, fixed_ends))
    return items


def coverage(case, arm, lattice, record, state, fixed_ends):
    return refinement.coverage(case, "original", lattice, record, state, fixed_ends)


def _coverages(items):
    return [dict(id=item[0]["id"], arm=item[1], **coverage(*item)) for item in items]


def manifest(gate_directory, staged_directory, enum_directory):
    items = items_for(gate_directory, staged_directory, enum_directory)
    requests = {}
    scopes = {}
    order = []
    for item in items:
        arm = item[1]
        scope = _scope(*item)
        baseline = _scope(item[0], "original", *item[2:])
        if scope != baseline:
            raise ValueError("pointwise candidate membership or order differs")
        if not scope or not all(scope.values()):
            raise ValueError("recorded candidate scope absent")
        ids = tuple(pid for values in scope.values() for pid in values)
        if len(ids) != len(set(ids)):
            raise ValueError("candidate ids are not unique")
        scopes[_ident(item)] = _state_digest(scope)
        for pid in _planned(item):
            ident = _ident(item, pid)
            view = _initial_view(*item, candidate_id=pid)
            if arm == "pointwise" and tuple(view["candidate_ids"]) != (pid,):
                raise ValueError("pointwise request candidate not isolated")
            if ident in requests:
                raise ValueError("duplicate physical call")
            requests[ident] = _digest(view)
            order.append(ident)
    covers = _coverages(items)
    baseline = [r for r in covers if r["arm"] == "original"]
    if {
        k: sum(r[k] for r in baseline)
        for k in (
            "expected",
            "frozen_included",
            "frozen_candidate_count",
            "cluster_count",
            "fixed_end_included",
            "fixed_end_candidate_count",
        )
    } != {
        "expected": 22,
        "frozen_included": 18,
        "frozen_candidate_count": 293,
        "cluster_count": 26,
        "fixed_end_included": 16,
        "fixed_end_candidate_count": 242,
    }:
        raise ValueError("recorded fixed-end coverage differs")
    if len(requests) != 262 or len(items) != 40:
        raise ValueError("fixed physical call count differs")
    base = json.loads(ranking.PROTOCOL.read_bytes())
    for key in ("ranking_policy", "repeat_policy", "intervention_cases", "intervention_clusters"):
        base.pop(key, None)
    return {
        **base,
        "kind": "exposed_ES_fixed_recorded_end_pointwise_semantic_assessment",
        "reference_rank_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_rank_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": order,
        "request_sha256": requests,
        "request_sha256_scope": "one_frozen_request_per_physical_call",
        "candidate_scope_sha256": scopes,
        "input_state_sha256": {item[0]["id"]: _state_digest(item[-2]) for item in items},
        "fixed_ends_sha256": {item[0]["id"]: _state_digest(item[-1]) for item in items},
        "stages": {"original": ["original_fixed_end_selection"], "pointwise": ["candidate_label"]},
        "scope_diagnostics": {
            arm: {
                key: sum(row[key] for row in covers if row["arm"] == arm)
                for key in ("candidate_count", "included", "pruned_gold_count")
            }
            for arm in ARMS
        },
        "aggregation_policy": "select only unique exact candidate per cluster; abstain on tie or none",
        "pointwise_labels": list(contract.LABELS),
        "batch_policy": {
            "cases_per_batch": 1,
            "restart_between_cases": True,
            "physical_calls": {"original": 20, "pointwise": 242},
            "maximum_calls_per_batch": max(
                1 + len(_planned(item)) for item in items if item[1] == "pointwise"
            ),
        },
        "skip_policy": "no_skips",
        "stop_policy": "stop_on_first_contract_transport_or_runtime_failure; complete_valid_pairs_only; no_retry",
    }


def committed_protocol(gate_directory, staged_directory, enum_directory):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if raw != subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    ):
        raise ValueError("span pointwise protocol must be committed")
    if protocol != manifest(gate_directory, staged_directory, enum_directory):
        raise ValueError("span pointwise protocol or frozen inputs differ")
    return protocol, digest


def process_call(item, pid, fetch, protocol):
    case, arm, _, _, state, fixed_ends = item
    ident = _ident(item, pid)
    if _state_digest(state) != protocol["input_state_sha256"][case["id"]]:
        raise ValueError("initial frozen state differs")
    if _state_digest(fixed_ends) != protocol["fixed_ends_sha256"][case["id"]]:
        raise ValueError("fixed ends differ")
    view = _initial_view(*item, candidate_id=pid)
    digest = _digest(view)
    if (
        digest != protocol["request_sha256"][ident]
        or _state_digest(_scope(*item)) != protocol["candidate_scope_sha256"][_ident(item)]
    ):
        raise ValueError("frozen request or candidate scope differs")
    before = _state_digest({"state": state, "fixed_ends": fixed_ends})
    evidence, sha = fetch(view, before)
    row = {
        "id": case["id"],
        "arm": arm,
        "call_id": ident,
        "candidate_id": pid,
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
        return row, None
    try:
        outcome = contract.validate_response(
            _args(*item)[0],
            evidence["raw"],
            *_args(*item)[1:],
            candidate_id=pid,
        )
    except ValidationError as exc:
        row["error"] = exc.code
        return row, None
    row.update(contract_valid=True, state_after_sha256=_state_digest(outcome))
    if arm == "pointwise":
        row["label"] = outcome["label"]
    return row, outcome


def score(item, outcome, physical_rows, labels=None):
    case, arm, lattice, record, state, _ = item
    metrics = span.score(case, "direct", lattice, record, state, outcome)
    choices = outcome["spans"]
    result = {
        "id": case["id"],
        "arm": arm,
        **coverage(*item),
        **metrics,
        "contract_valid": True,
        "physical_calls": len(physical_rows),
        "latency_ms": round(sum(row["latency_ms"] for row in physical_rows), 3),
        "wall_latency_ms": round(sum(row["wall_latency_ms"] for row in physical_rows), 3),
        "abstained_clusters": sum(pid == staged.ABSTENTION for pid in choices.values()),
        "selections": [
            {
                "cluster": rep,
                "selection_sha256": (
                    None if pid == staged.ABSTENTION else _state_digest([case["id"], rep, pid])
                ),
            }
            for rep, pid in choices.items()
        ],
    }
    if labels is not None:
        label_counts = dict.fromkeys(contract.LABELS, 0)
        for label in labels.values():
            label_counts[label] += 1
        gold = {key for key, _ in prior.gold_items(case, "events")}
        by_id = {c.id: prior.candidate_key(c) for c in lattice.candidates}
        gold_label_counts = dict.fromkeys(contract.LABELS, 0)
        for pid, label in labels.items():
            if by_id[pid] in gold:
                gold_label_counts[label] += 1
        exact_counts = [
            sum(labels[pid] == "exact" for pid in ids) for ids in _scope(*item).values()
        ]
        result.update(
            candidate_label_counts=label_counts,
            gold_candidate_label_counts=gold_label_counts,
            unique_exact_clusters=sum(n == 1 for n in exact_counts),
            tie_exact_clusters=sum(n > 1 for n in exact_counts),
            no_exact_clusters=sum(n == 0 for n in exact_counts),
        )
    return result


def complete_arm(item, physical_rows, outcomes):
    if len(physical_rows) != len(_planned(item)) or not all(
        r["contract_valid"] for r in physical_rows
    ):
        return None
    if item[1] == "original":
        return score(item, outcomes[0], physical_rows)
    labels = {
        row["candidate_id"]: outcome["label"]
        for row, outcome in zip(physical_rows, outcomes, strict=True)
    }
    outcome = contract.aggregate(*_args(*item)[1:], labels)
    return score(item, outcome, physical_rows, labels)


def _pairs(rows):
    by_id = {}
    for row in rows:
        if row["arm"] in by_id.setdefault(row["id"], {}):
            raise ValueError("duplicate arm row")
        by_id[row["id"]][row["arm"]] = row
    return [v for v in by_id.values() if set(v) == set(ARMS)]


def summarize(coverages, rows, case_rows):
    pairs = _pairs(case_rows)
    planned_calls = sum(
        1 if row["arm"] == "original" else row["candidate_count"] for row in coverages
    )
    result = {
        "attempted_physical_calls": len(rows),
        "planned_physical_calls": planned_calls,
        "valid_pairs": len(pairs),
        "failed_contract_calls": sum(not row["contract_valid"] for row in rows),
        "complete": len(pairs) * 2 == len(coverages) and len(rows) == planned_calls,
        "arms": {},
    }
    ratio = span._ratio
    for arm in ARMS:
        valid = [p[arm] for p in pairs]
        totals = {
            key: sum(row[key] for row in valid)
            for key in (
                "expected",
                "included",
                "candidate_count",
                "cluster_count",
                "cluster_gold_capacity",
                "frozen_included",
                "frozen_candidate_count",
                "frozen_cluster_gold_capacity",
                "fixed_end_included",
                "fixed_end_candidate_count",
                "eligible_cluster_count",
                "pruned_gold_count",
                "multi_end_cluster_count",
                "selected",
                "span_correct",
                "overlap_conflicts",
                "complete_exact",
                "overflow",
                "physical_calls",
                "gold_end_correct",
                "abstained_clusters",
                *span.BOUNDARY_ERRORS,
            )
        }
        correct, expected, included, selected = (
            totals[k] for k in ("span_correct", "expected", "included", "selected")
        )
        totals.update(
            span_recall=ratio(correct, expected),
            conditional_span_recall=ratio(correct, included),
            span_precision=ratio(correct, selected),
            span_omission_rate=ratio(expected - correct, expected),
            conditional_span_omission_rate=ratio(included - correct, included),
            wrong_span_selections=selected - correct,
            selection_coverage=ratio(selected, totals["cluster_count"]),
            latency_p50_ms=v1.percentile([row["latency_ms"] for row in valid], 0.5),
            latency_p95_ms=v1.percentile([row["latency_ms"] for row in valid], 0.95),
            wall_latency_p50_ms=v1.percentile([row["wall_latency_ms"] for row in valid], 0.5),
            wall_latency_p95_ms=v1.percentile([row["wall_latency_ms"] for row in valid], 0.95),
        )
        if arm == "pointwise":
            for key in ("candidate_label_counts", "gold_candidate_label_counts"):
                totals[key] = {
                    label: sum(row[key][label] for row in valid) for label in contract.LABELS
                }
            for key in ("unique_exact_clusters", "tie_exact_clusters", "no_exact_clusters"):
                totals[key] = sum(row[key] for row in valid)
        result["arms"][arm] = {
            "valid_pair_metrics": totals,
            "completed_cases": sum(row["arm"] == arm for row in case_rows),
            "planned_cases": sum(row["arm"] == arm for row in coverages),
        }
    changes = []
    for pair in pairs:
        left = {s["cluster"]: s["selection_sha256"] for s in pair["original"]["selections"]}
        right = {s["cluster"]: s["selection_sha256"] for s in pair["pointwise"]["selections"]}
        if left.keys() != right.keys():
            raise ValueError("pair cluster coverage differs")
        changes.append(sum(left[k] != right[k] for k in left))
    result["pair_diagnostics"] = {
        "changed_clusters": sum(changes),
        "changed_cases": sum(n > 0 for n in changes),
        "exact_gain_cases": sum(
            p["pointwise"]["span_correct"] > p["original"]["span_correct"] for p in pairs
        ),
        "exact_loss_cases": sum(
            p["pointwise"]["span_correct"] < p["original"]["span_correct"] for p in pairs
        ),
    }
    return result


def result_for(coverages, rows, case_rows, checkpoints, protocol_sha256):
    return {
        "scope": "exposed_ES_fixed_recorded_S1_S2_and_end_span_pointwise_only_not_live_end_to_end",
        "protocol_sha256": protocol_sha256,
        "summary": summarize(coverages, rows, case_rows),
        "coverage": coverages,
        "rows": rows,
        "case_rows": case_rows,
        "runtime_checkpoints": checkpoints,
    }


def _raw_path(directory, ident):
    return directory / f"{ident}.json"


def run(directory, gate_directory, staged_directory, enum_directory, model, container):
    protocol, protocol_sha256 = committed_protocol(gate_directory, staged_directory, enum_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    items = items_for(gate_directory, staged_directory, enum_directory)
    v2.wait_ready()
    identity, runtime = v2.attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    coverages, rows, case_rows, checkpoints = _coverages(items), [], [], []
    for batch, (_, batch_items) in enumerate(groupby(items, key=lambda item: item[0]["id"]), 1):
        if batch > 1:
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", len(rows), runtime))
        stopped = False
        for item in batch_items:
            arm_rows, outcomes = [], []
            for pid in _planned(item):
                ident = _ident(item, pid)
                if ident != protocol["order"][len(rows)]:
                    raise ValueError("frozen call order differs")

                def fetch(view, before, *, runtime=runtime, batch=batch, ident=ident):
                    if (
                        prior.model_identity(model),
                        v2.runtime_check(container, model, docker),
                    ) != (identity, runtime):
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
                    path = _raw_path(directory, ident)
                    _save_new(path, evidence)
                    if (
                        prior.model_identity(model),
                        v2.runtime_check(container, model, docker),
                    ) != (identity, runtime):
                        raise ValueError("runtime changed after call")
                    return evidence, prior.sha(path)

                started = time.perf_counter()
                row, outcome = process_call(item, pid, fetch, protocol)
                row.update(
                    batch=batch, wall_latency_ms=round((time.perf_counter() - started) * 1000, 3)
                )
                _save_new(directory / f"{ident}.summary.json", row)
                rows.append(row)
                arm_rows.append(row)
                outcomes.append(outcome)
                print(json.dumps(row, ensure_ascii=False), flush=True)
                if not row["contract_valid"]:
                    stopped = True
                    break
            completed = complete_arm(item, arm_rows, outcomes)
            if completed is not None:
                case_rows.append(completed)
            if stopped:
                break
        if v2.attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "end", len(rows), runtime))
        if stopped:
            break
    result = result_for(coverages, rows, case_rows, checkpoints, protocol_sha256)
    _save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory, staged_directory, enum_directory):
    protocol, protocol_sha256 = committed_protocol(gate_directory, staged_directory, enum_directory)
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
    coverages, rows, case_rows, checkpoints = _coverages(items), [], [], []
    expected = {"result.json"}
    previous = None
    for batch, (_, batch_items) in enumerate(groupby(items, key=lambda item: item[0]["id"]), 1):
        if len(rows) == count:
            break
        checkpoint, runtime = reference._checkpoint_for(directory, batch, "start", len(rows))
        if previous and (
            previous["container_id"] != runtime["container_id"]
            or previous["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        previous = runtime
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
        for item in batch_items:
            if len(rows) == count:
                break
            arm_rows, outcomes = [], []
            for pid in _planned(item):
                if len(rows) == count:
                    break
                ident = _ident(item, pid)
                if ident != protocol["order"][len(rows)]:
                    raise ValueError("frozen call order differs")

                def fetch(view, before, *, runtime=runtime, batch=batch, ident=ident):
                    path = _raw_path(directory, ident)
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
                            "batch",
                            "runtime",
                        }
                        or evidence["request_sha256"] != _digest(view)
                        or evidence["state_before_sha256"] != before
                        or evidence["batch"] != batch
                        or evidence["runtime"] != runtime
                        or not reference._finite_latency(evidence["latency_ms"])
                        or (evidence["transport_error"] is not None)
                        != (evidence["finish_reason"] == "transport_error")
                        or (
                            evidence["transport_error"] is not None
                            and (
                                evidence["raw"] is not None
                                or type(evidence["transport_error"]) is not str
                                or not evidence["transport_error"]
                            )
                        )
                        or (
                            evidence["transport_error"] is None
                            and (
                                type(evidence["raw"]) is not str
                                or not evidence["raw"].strip()
                                or evidence["finish_reason"] not in ("stop", "length")
                            )
                        )
                    ):
                        raise ValueError("request or evidence differs")
                    expected.add(path.name)
                    return evidence, prior.sha(path)

                row, outcome = process_call(item, pid, fetch, protocol)
                name = f"{ident}.summary.json"
                recorded = json.loads((directory / name).read_bytes())
                wall = recorded["wall_latency_ms"]
                if not reference._finite_latency(wall) or wall + 0.01 < row["latency_ms"]:
                    raise ValueError("invalid wall latency")
                row.update(batch=batch, wall_latency_ms=wall)
                if row != recorded:
                    raise ValueError("physical summary differs")
                rows.append(row)
                arm_rows.append(row)
                outcomes.append(outcome)
                expected.add(name)
            completed = complete_arm(item, arm_rows, outcomes)
            if completed is not None:
                case_rows.append(completed)
        checkpoint, _ = reference._checkpoint_for(directory, batch, "end", len(rows), runtime)
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not row["contract_valid"] for row in rows[:-1])
        or (count < len(protocol["order"]) and rows[-1]["contract_valid"])
        or result != result_for(coverages, rows, case_rows, checkpoints, protocol_sha256)
    ):
        raise ValueError("span pointwise replay differs")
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
    parser.add_argument("--container", default="maeumcall-span-pointwise-dev")
    args = parser.parse_args()
    if args.prepare:
        prepared = manifest(args.gate_directory, args.staged_directory, args.enum_directory)
        with PROTOCOL.open("x", encoding="utf-8") as stream:
            json.dump(prepared, stream, indent=2)
            stream.write("\n")
        print(prior.sha(PROTOCOL))
    elif args.run:
        print(
            json.dumps(
                run(
                    args.raw_directory,
                    args.gate_directory,
                    args.staged_directory,
                    args.enum_directory,
                    args.model_path,
                    args.container,
                ),
                ensure_ascii=False,
            )
        )
    else:
        print(
            json.dumps(
                replay(
                    args.raw_directory,
                    args.gate_directory,
                    args.staged_directory,
                    args.enum_directory,
                ),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
