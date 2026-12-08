"""Isolate within-end-group candidate presentation order at frozen Stage3.

The schema, source text, candidate IDs, frozen S1/S2 state and model settings
are unchanged. Only successful complete triplets enter performance metrics.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import subprocess
import time
from pathlib import Path

from experiments import as_safety_span_order as contract
from experiments import as_safety_staged_event_selection as staged
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_ranking_boundary as span
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-span-order-development-protocol.v1.json"
REFERENCE_RESULT_SHA = "355b732a7e9e153a66d120e3ff4d573c2bf89db936df6ad97ccb86623c87ca30"
REFERENCE_PROTOCOL_SHA = "e145927fa7777c872324f2dc64e1abe3d0f83d3d0427613e9f082c9fbca58e1a"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-span-ranking-boundary-development.v1.json"
)
SOURCES = (
    *span.SOURCES,
    "experiments/as_safety_span_order.py",
    "scripts/run_as_safety_span_order.py",
)
ARMS = ("original", "reverse", "shuffle")
ORDER = tuple(itertools.permutations(ARMS)) * 3 + (ARMS, (ARMS[1], ARMS[2], ARMS[0]))
_digest = reference._digest
_state_digest = reference.state_digest
_save_new = span._save_new
coverage = span.coverage


def items_for(gate_directory, staged_directory):
    """Reuse the verified historical Stage1/Stage2 states; never prior selections."""
    old = span.items_for(gate_directory, staged_directory)
    controls = [item for item in old if item[1] == "direct"]
    if tuple(item[0]["id"] for item in controls) != prior.CASE_IDS:
        raise ValueError("recorded case order differs")
    return [
        (case, arm, lattice, record, state)
        for index, (case, _, lattice, record, state) in enumerate(controls)
        for arm in ORDER[index]
    ]


def _initial_view(case, arm, lattice, record, state):
    args = (arm, case["user_message"], lattice, record["labels"], state)
    view = contract.build_request(*args)
    if view is None:
        raise ValueError("recorded Stage3 request absent")
    return {**view, "group_candidate_ids": contract.ordered_candidate_ids(*args)}


def manifest(gate_directory, staged_directory):
    items = items_for(gate_directory, staged_directory)
    if prior.sha(span.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference span protocol differs")
    old = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if not old["summary"]["complete"] or old["summary"]["valid_triplets"] != 20:
        raise ValueError("reference span run incomplete")
    original_rows = {r["id"]: r for r in old["rows"] if r["arm"] == "direct"}
    views = {v1.call_id(*item[:2]): _initial_view(*item) for item in items}
    order_diagnostics = {
        arm: dict(groups=0, reordered_groups=0, changed_first_groups=0, gold_group_first=0)
        for arm in ARMS
    }
    for cid in prior.CASE_IDS:
        baseline = views[f"{cid}-original"]
        if _digest(baseline) != original_rows[cid]["request_sha256"]:
            raise ValueError("original request not identical to prior Stage3")
        for arm in ARMS:
            view = views[f"{cid}-{arm}"]
            if (
                view["schema"] != baseline["schema"]
                or view["group_ids"] != baseline["group_ids"]
                or view["candidate_ids"] != baseline["candidate_ids"]
                or set(view["group_candidate_ids"]) != set(baseline["group_candidate_ids"])
                or any(
                    sorted(ids) != sorted(baseline["group_candidate_ids"][gid])
                    for gid, ids in view["group_candidate_ids"].items()
                )
            ):
                raise ValueError("schema or candidate membership differs")
    for case, arm, lattice, _, _ in items:
        cid = case["id"]
        reference_ids = views[f"{cid}-original"]["group_candidate_ids"]
        current_ids = views[f"{cid}-{arm}"]["group_candidate_ids"]
        gold = {key for key, _ in prior.gold_items(case, "events")}
        by_id = {c.id: prior.candidate_key(c) for c in lattice.candidates}
        counts = order_diagnostics[arm]
        for gid, ids in current_ids.items():
            counts["groups"] += 1
            counts["reordered_groups"] += int(tuple(ids) != tuple(reference_ids[gid]))
            counts["changed_first_groups"] += int(ids[0] != reference_ids[gid][0])
            counts["gold_group_first"] += int(by_id[ids[0]] in gold)
    if any(len({_digest(views[f"{cid}-{arm}"]) for arm in ARMS}) != 3 for cid in prior.CASE_IDS):
        raise ValueError("expected three distinct presentation requests per case")
    covers = [coverage(c, lattice, record, state) for c, _, lattice, record, state in items[::3]]
    if {key: sum(row[key] for row in covers) for key in covers[0]} != {
        "expected": 22,
        "included": 18,
        "cluster_gold_capacity": 18,
        "candidate_count": 293,
        "cluster_count": 26,
        "multi_end_cluster_count": 5,
    }:
        raise ValueError("recorded cluster inventory differs")
    base = json.loads(span.PROTOCOL.read_bytes())
    return {
        **base,
        "kind": "exposed_ES_frozen_recorded_S1_S2_within_end_group_span_order",
        "reference_span_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_span_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": [v1.call_id(*item[:2]) for item in items],
        "request_sha256": {key: _digest(view) for key, view in views.items()},
        "request_sha256_scope": "single_frozen_request_per_arm",
        "presentation_order_sha256": {
            key: _state_digest(view["group_candidate_ids"]) for key, view in views.items()
        },
        "input_state_sha256": {item[0]["id"]: _state_digest(item[-1]) for item in items[::3]},
        "stages": {arm: ["unchanged_stage3_schema_candidate_presentation_" + arm] for arm in ARMS},
        "order_policy": "within_end_group_only; original/reverse/fixed_seed_shuffle; schema_unchanged",
        "shuffle_seed": contract.SHUFFLE_SEED,
        "presentation_order_diagnostics": order_diagnostics,
        "batch_policy": {**base["batch_policy"], "maximum_calls_per_batch": 3},
        "skip_policy": "no_skips",
        "stop_policy": "stop_on_first_contract_transport_or_runtime_failure; complete_valid_triplets_only; no_retry",
    }


def committed_protocol(gate_directory, staged_directory):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if raw != subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    ):
        raise ValueError("span order protocol must be committed")
    if protocol != manifest(gate_directory, staged_directory):
        raise ValueError("span order protocol or frozen inputs differ")
    return protocol, digest


POSITION_COUNTS = (
    "selected_group_first",
    "selected_cluster_first",
    "selected_original_group_first",
    "selected_original_cluster_first",
    "selected_group_position_sum",
    "selected_cluster_position_sum",
    "selected_group_multi",
    "selected_group_multi_first",
    "selected_cluster_multi",
    "selected_cluster_multi_first",
)


def score(case, arm, lattice, record, state, outcome, view):
    """Report span scores and position independently of the gold labels."""
    metrics = span.score(case, "direct", lattice, record, state, outcome)
    groups, active, clusters = staged._groups_and_state(
        case["user_message"], lattice, record["labels"], state
    )
    presented = view["group_candidate_ids"]
    original = {gid: tuple(c.id for c in groups[gid].candidates) for gid in active}
    positions = dict.fromkeys(POSITION_COUNTS, 0)
    selections = []
    for rep in clusters:
        pid = outcome["spans"][rep]
        if pid == staged.ABSTENTION:
            selections.append({"cluster": rep, "selection_sha256": None})
            continue
        group_ids = [gid for gid in active if state["clusters"][gid] == rep]
        gid = next(g for g in group_ids if pid in presented[g])
        cluster_ids = tuple(c for g in group_ids for c in presented[g])
        original_cluster = tuple(c for g in group_ids for c in original[g])
        gp, cp = presented[gid].index(pid) + 1, cluster_ids.index(pid) + 1
        ogp, ocp = original[gid].index(pid) + 1, original_cluster.index(pid) + 1
        positions["selected_group_first"] += int(gp == 1)
        positions["selected_cluster_first"] += int(cp == 1)
        positions["selected_original_group_first"] += int(ogp == 1)
        positions["selected_original_cluster_first"] += int(ocp == 1)
        positions["selected_group_position_sum"] += gp
        positions["selected_cluster_position_sum"] += cp
        positions["selected_group_multi"] += int(len(presented[gid]) > 1)
        positions["selected_group_multi_first"] += int(len(presented[gid]) > 1 and gp == 1)
        positions["selected_cluster_multi"] += int(len(cluster_ids) > 1)
        positions["selected_cluster_multi_first"] += int(len(cluster_ids) > 1 and cp == 1)
        selections.append(
            {
                "cluster": rep,
                "selection_sha256": _state_digest([case["id"], rep, pid]),
                "group_position": gp,
                "group_candidate_count": len(presented[gid]),
                "cluster_position": cp,
                "cluster_candidate_count": len(cluster_ids),
                "original_group_position": ogp,
                "original_cluster_position": ocp,
            }
        )
    return {**metrics, **positions, "selections": selections}


def process_arm(case, arm, lattice, record, state, fetch, protocol):
    ident = v1.call_id(case, arm)
    if _state_digest(state) != protocol["input_state_sha256"][case["id"]]:
        raise ValueError("initial frozen state differs")
    view = _initial_view(case, arm, lattice, record, state)
    digest = _digest(view)
    if (
        digest != protocol["request_sha256"][ident]
        or _state_digest(view["group_candidate_ids"])
        != protocol["presentation_order_sha256"][ident]
    ):
        raise ValueError("frozen request or presentation order differs")
    before = _state_digest(state)
    evidence, sha = fetch(view, before)
    attempt = {
        "called": True,
        "request_sha256": digest,
        "state_before_sha256": before,
        "raw_sha256": sha,
        "latency_ms": evidence["latency_ms"],
        "error": None,
    }
    row = {
        "id": case["id"],
        "arm": arm,
        **coverage(case, lattice, record, state),
        "contract_valid": False,
        "error": None,
        "selected": 0,
        "span_correct": 0,
        "overlap_conflicts": 0,
        "complete_exact": False,
        "overflow": False,
        "request_sha256": digest,
        "latency_ms": evidence["latency_ms"],
        "physical_calls": 1,
        "stages": [attempt],
    }
    if evidence["transport_error"] is not None or evidence["finish_reason"] != "stop":
        error = evidence["transport_error"]
        row["error"] = attempt["error"] = (
            f"transport:{error}" if error is not None else "finish_reason"
        )
        return row
    try:
        outcome = contract.validate_response(
            arm, evidence["raw"], case["user_message"], lattice, record["labels"], state
        )
    except ValidationError as exc:
        row["error"] = attempt["error"] = exc.code
        return row
    attempt["state_after_sha256"] = _state_digest(outcome)
    row.update(contract_valid=True, **score(case, arm, lattice, record, state, outcome, view))
    return row


def summarize(coverages, rows):
    by_id = {}
    for row in rows:
        by_id.setdefault(row["id"], {})[row["arm"]] = row
    triplets = [
        v
        for v in by_id.values()
        if set(v) == set(ARMS) and all(r["contract_valid"] for r in v.values())
    ]
    result = {
        "attempted_arm_rows": len(rows),
        "planned_arm_rows": len(coverages),
        "valid_triplets": len(triplets),
        "physical_calls": sum(r["physical_calls"] for r in rows),
        "max_planned_physical_calls": len(coverages),
        "failed_contract_calls": sum(not r["contract_valid"] for r in rows),
        "complete": len(triplets) * 3 == len(coverages),
        "arms": {},
    }
    ratio = span._ratio
    for arm in ARMS:
        valid = [v[arm] for v in triplets]
        totals = {
            key: sum(r[key] for r in valid)
            for key in (
                "expected",
                "included",
                "candidate_count",
                "cluster_count",
                "cluster_gold_capacity",
                "multi_end_cluster_count",
                "selected",
                "span_correct",
                "overlap_conflicts",
                "complete_exact",
                "overflow",
                "physical_calls",
                "gold_end_correct",
                *span.BOUNDARY_ERRORS,
                *POSITION_COUNTS,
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
            latency_p50_ms=v1.percentile([r["latency_ms"] for r in valid], 0.5),
            latency_p95_ms=v1.percentile([r["latency_ms"] for r in valid], 0.95),
            wall_latency_p50_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.5),
            wall_latency_p95_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.95),
            selected_group_first_rate=ratio(totals["selected_group_first"], selected),
            selected_cluster_first_rate=ratio(totals["selected_cluster_first"], selected),
            selected_original_group_first_rate=ratio(
                totals["selected_original_group_first"], selected
            ),
            selected_original_cluster_first_rate=ratio(
                totals["selected_original_cluster_first"], selected
            ),
            selected_group_multi_first_rate=ratio(
                totals["selected_group_multi_first"], totals["selected_group_multi"]
            ),
            selected_cluster_multi_first_rate=ratio(
                totals["selected_cluster_multi_first"], totals["selected_cluster_multi"]
            ),
            selected_group_mean_position=ratio(totals["selected_group_position_sum"], selected),
            selected_cluster_mean_position=ratio(totals["selected_cluster_position_sum"], selected),
        )
        changes = []
        for triplet in triplets:
            original = {
                s["cluster"]: s["selection_sha256"] for s in triplet["original"]["selections"]
            }
            current = {s["cluster"]: s["selection_sha256"] for s in triplet[arm]["selections"]}
            if set(original) != set(current):
                raise ValueError("selection cluster coverage differs")
            changes.append(sum(original[k] != current[k] for k in original))
        totals.update(
            changed_clusters_vs_original=sum(changes),
            changed_cases_vs_original=sum(n > 0 for n in changes),
        )
        result["arms"][arm] = {
            "valid_triplet_metrics": totals,
            "attempted_cases": sum(r["arm"] == arm for r in rows),
            "planned_cases": sum(r["arm"] == arm for r in coverages),
        }
    return result


def result_for(coverages, rows, checkpoints, protocol_sha256):
    return {
        "scope": "exposed_ES_frozen_recorded_S1_S2_span_order_only_not_live_end_to_end",
        "protocol_sha256": protocol_sha256,
        "summary": summarize(coverages, rows),
        "coverage": coverages,
        "rows": rows,
        "runtime_checkpoints": checkpoints,
    }


def _coverages(items):
    return [
        dict(id=case["id"], arm=arm, **coverage(case, lattice, record, state))
        for case, arm, lattice, record, state in items
    ]


def _raw_path(directory, ident):
    return directory / f"{ident}.json"


def run(directory, gate_directory, staged_directory, model, container):
    protocol, protocol_sha256 = committed_protocol(gate_directory, staged_directory)
    docker = local_docker()
    if directory.resolve().is_relative_to(prior.ROOT):
        raise ValueError("private evidence must be outside repository")
    items = items_for(gate_directory, staged_directory)
    v2.wait_ready()
    identity, runtime = v2.attest(container, model, docker)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    if directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("private directory mode differs")
    coverages, rows, checkpoints = _coverages(items), [], []
    calls = 0
    for offset in range(0, len(items), 3):
        batch = offset // 3 + 1
        if offset:
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", calls, runtime))
        for case, arm, lattice, record, state in items[offset : offset + 3]:
            ident = v1.call_id(case, arm)

            def fetch(view, before, *, runtime=runtime, batch=batch, ident=ident):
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
                path = _raw_path(directory, ident)
                _save_new(path, evidence)
                if (prior.model_identity(model), v2.runtime_check(container, model, docker)) != (
                    identity,
                    runtime,
                ):
                    raise ValueError("runtime changed after call")
                return evidence, prior.sha(path)

            started = time.perf_counter()
            row = process_arm(case, arm, lattice, record, state, fetch, protocol)
            row.update(
                batch=batch, wall_latency_ms=round((time.perf_counter() - started) * 1000, 3)
            )
            calls += 1
            _save_new(directory / f"{ident}.summary.json", row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            if not row["contract_valid"]:
                break
        if v2.attest(container, model, docker) != (identity, runtime):
            raise ValueError("batch-end attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "end", calls, runtime))
        if not rows[-1]["contract_valid"]:
            break
    result = result_for(coverages, rows, checkpoints, protocol_sha256)
    _save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory, staged_directory):
    protocol, protocol_sha256 = committed_protocol(gate_directory, staged_directory)
    items = items_for(gate_directory, staged_directory)
    result = json.loads((directory / "result.json").read_bytes())
    count = len(result["rows"])
    if not 1 <= count <= len(items):
        raise ValueError("invalid arm attempt count")
    if directory.stat().st_mode & 0o777 != 0o700 or any(
        not p.is_file() or p.is_symlink() or p.stat().st_mode & 0o777 != 0o600
        for p in directory.iterdir()
    ):
        raise ValueError("private evidence mode differs")
    coverages, rows, checkpoints = _coverages(items), [], []
    expected = {"result.json"}
    calls, previous = 0, None
    for offset in range(0, count, 3):
        batch = offset // 3 + 1
        checkpoint, runtime = reference._checkpoint_for(directory, batch, "start", calls)
        if previous and (
            previous["container_id"] != runtime["container_id"]
            or previous["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        previous = runtime
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
        for case, arm, lattice, record, state in items[offset : min(offset + 3, count)]:
            ident = v1.call_id(case, arm)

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

            row = process_arm(case, arm, lattice, record, state, fetch, protocol)
            name = f"{ident}.summary.json"
            recorded = json.loads((directory / name).read_bytes())
            wall = recorded["wall_latency_ms"]
            if not reference._finite_latency(wall) or wall + 0.01 < row["latency_ms"]:
                raise ValueError("invalid wall latency")
            row.update(batch=batch, wall_latency_ms=wall)
            if row != recorded:
                raise ValueError("case summary differs")
            rows.append(row)
            calls += 1
            expected.add(name)
        checkpoint, _ = reference._checkpoint_for(directory, batch, "end", calls, runtime)
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
    if (
        {p.name for p in directory.iterdir()} != expected
        or any(not r["contract_valid"] for r in rows[:-1])
        or (count < len(items) and rows[-1]["contract_valid"])
        or result != result_for(coverages, rows, checkpoints, protocol_sha256)
    ):
        raise ValueError("span order replay differs")
    return result


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--replay", action="store_true")
    parser.add_argument("--gate-directory", type=Path, required=True)
    parser.add_argument("--staged-directory", type=Path, required=True)
    parser.add_argument("--raw-directory", type=Path)
    parser.add_argument("--model-path", type=Path)
    parser.add_argument("--container", default="maeumcall-span-order-dev")
    args = parser.parse_args()
    if args.prepare:
        prepared = manifest(args.gate_directory, args.staged_directory)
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
                    args.model_path,
                    args.container,
                ),
                ensure_ascii=False,
            )
        )
    else:
        print(
            json.dumps(
                replay(args.raw_directory, args.gate_directory, args.staged_directory),
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
