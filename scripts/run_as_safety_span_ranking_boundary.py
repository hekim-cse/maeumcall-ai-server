"""Compare Stage3 direct/rank/boundary span selection with frozen recorded S1/S2.

Every attempted request is recorded privately. Only complete validated
triplets contribute to comparative metrics. Occurrence classification is
deliberately outside this development ablation.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import subprocess
import time
from pathlib import Path

from experiments import as_safety_span_ranking_boundary as contract
from experiments import as_safety_staged_event_selection as staged
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-span-ranking-boundary-development-protocol.v1.json"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-staged-event-pair-development.v1.json"
)
REFERENCE_PROTOCOL_SHA = "f1f6a0b566473c3b65da6fac9fe67373c6deb4894c4bb2981b83040bb8be7f17"
REFERENCE_RESULT_SHA = "2bad2c811dedb1b7c3fa8147600d589e4cc43c23eb29ae458dcc461f6de5b358"
FROZEN_PROTOCOL_SHA = "e145927fa7777c872324f2dc64e1abe3d0f83d3d0427613e9f082c9fbca58e1a"
FROZEN_RUNNER_COMMIT = "4a33978f545a62d1dd72039f27cfc286b9bc90c0"
RUNNER_SOURCE = "scripts/run_as_safety_span_ranking_boundary.py"
FROZEN_RUNNER_SHA = "607af6090b61bd6e30c4a53743bdcd8ec22645fb3e352e6fc608414618dbbe9c"
SOURCES = (
    *reference.SOURCES,
    "experiments/as_safety_span_ranking_boundary.py",
    RUNNER_SOURCE,
)
ARMS = ("direct", "rank", "boundary")
ORDER = tuple(itertools.permutations(ARMS)) * 3 + (ARMS, (ARMS[1], ARMS[2], ARMS[0]))
_digest = reference._digest
_state_digest = reference.state_digest


def items_for(gate_directory, staged_directory):
    """Validate the prior entire run, then replay only S1/S2 as inputs."""
    if prior.sha(reference.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference staged protocol differs")
    historic = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if reference.replay(staged_directory, gate_directory) != historic:
        raise ValueError("reference staged replay differs")
    if not historic["summary"]["complete"] or historic["summary"]["valid_paired_cases"] != 20:
        raise ValueError("reference staged run incomplete")
    old_rows = {r["id"]: r for r in historic["rows"] if r["arm"] == "staged"}
    controls = [
        (case, lattice, record)
        for case, arm, lattice, record, _ in v1.requests(gate_directory)
        if arm == "filtered"
    ]
    if tuple(row[0]["id"] for row in controls) != prior.CASE_IDS:
        raise ValueError("case order differs")
    items = []
    for index, (case, lattice, record) in enumerate(controls):
        state = {}
        old = old_rows[case["id"]]
        for stage in (1, 2):
            step = old["stages"][stage - 1]
            evidence = v1._pinned_json(
                staged_directory / f"{case['id']}-staged-stage{stage}.json", step["raw_sha256"]
            )
            view = staged.build_stage_request(
                stage, case["user_message"], lattice, record["labels"], state
            )
            if (
                not step["called"]
                or _digest(view) != evidence["request_sha256"]
                or _state_digest(state) != evidence["state_before_sha256"]
                or evidence["finish_reason"] != "stop"
                or evidence["transport_error"] is not None
            ):
                raise ValueError("recorded input stage differs")
            state = staged.validate_stage_response(
                stage, evidence["raw"], case["user_message"], lattice, record["labels"], state
            )
            if _state_digest(state) != step["state_after_sha256"]:
                raise ValueError("recorded input state differs")
        direct = staged.build_stage_request(
            3, case["user_message"], lattice, record["labels"], state
        )
        step3 = old["stages"][2]
        if (
            _digest(direct) != step3["request_sha256"]
            or _state_digest(state) != step3["state_before_sha256"]
        ):
            raise ValueError("reference Stage3 request differs")
        for arm in ORDER[index]:
            items.append((case, arm, lattice, record, state))
    return items


def _initial_view(case, arm, lattice, record, state):
    return contract.build_request(arm, 1, case["user_message"], lattice, record["labels"], state)


def coverage(case, lattice, record, state):
    groups, active, clusters = staged._groups_and_state(
        case["user_message"], lattice, record["labels"], state
    )
    gold = {span for span, _ in prior.gold_items(case, "events")}
    cluster_gold = [{prior.candidate_key(c) for c in cs} & gold for cs in clusters.values()]
    union = set().union(*cluster_gold)
    if len(union) != sum(map(len, cluster_gold)):
        raise ValueError("gold shared by clusters")
    return {
        "expected": len(gold),
        "included": len(union),
        "cluster_gold_capacity": sum(bool(g) for g in cluster_gold),
        "candidate_count": sum(len(cs) for cs in clusters.values()),
        "cluster_count": len(clusters),
        "multi_end_cluster_count": sum(
            sum(state["clusters"][g] == rep for g in active) > 1 for rep in clusters
        ),
    }


def manifest(gate_directory, staged_directory):
    items = items_for(gate_directory, staged_directory)
    views = {v1.call_id(*item[:2]): _initial_view(*item) for item in items}
    for cid in prior.CASE_IDS:
        baseline = views[f"{cid}-direct"]
        for arm in ARMS:
            view = views[f"{cid}-{arm}"]
            if (view["group_ids"], view["candidate_ids"]) != (
                baseline["group_ids"],
                baseline["candidate_ids"],
            ):
                raise ValueError("initial arm candidate membership differs")
    initial = {key: _digest(view) for key, view in views.items()}
    historic = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    source_rows = {r["id"]: r for r in historic["rows"] if r["arm"] == "staged"}
    if any(
        initial[f"{cid}-direct"] != source_rows[cid]["stages"][2]["request_sha256"]
        for cid in prior.CASE_IDS
    ):
        raise ValueError("direct request not identical")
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
    base = json.loads(reference.PROTOCOL.read_bytes())
    return {
        **base,
        "kind": "exposed_ES_frozen_recorded_S1_S2_span_ranking_boundary",
        "reference_staged_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_staged_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": [v1.call_id(*item[:2]) for item in items],
        "request_sha256": initial,
        "request_sha256_scope": "initial_request_per_arm; dynamic_boundary_start_replayed",
        "input_state_sha256": {item[0]["id"]: _state_digest(item[-1]) for item in items[::3]},
        "recorded_input_raw_sha256": {
            cid: [s["raw_sha256"] for s in row["stages"][:2]] for cid, row in source_rows.items()
        },
        "stages": {
            "direct": ["unchanged_stage3"],
            "rank": ["top3_ordered_candidates_top1_output"],
            "boundary": ["end_group", "start_candidate"],
        },
        "occurrence_policy": "excluded_no_stage4",
        "batch_policy": {
            **{
                k: v
                for k, v in base["batch_policy"].items()
                if k not in ("pairs_per_batch", "maximum_calls_per_batch")
            },
            "triplets_per_batch": 1,
            "maximum_calls_per_batch": 4,
        },
        "skip_policy": "boundary_start_skipped_only_if_all_ends_abstain",
        "stop_policy": "stop_on_first_contract_transport_or_runtime_failure; complete_valid_triplets_only; no_retry",
    }


def committed_protocol(gate_directory, staged_directory, *, historical_replay=False):
    # Read the exact bytes once; compare that same snapshot to both the
    # committed blob and the recomputed manifest, then carry its hash forward.
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if (
        subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
        )
        != raw
    ):
        raise ValueError("span protocol must be committed")
    expected = manifest(gate_directory, staged_directory)
    if protocol != expected and historical_replay and digest == FROZEN_PROTOCOL_SHA:
        # This exact v1 run used the earlier runner. Only replay may substitute
        # its verified historical source hash; every other manifest value,
        # including the other sources and requests, must still match.
        frozen_source = subprocess.check_output(
            ("git", "show", f"{FROZEN_RUNNER_COMMIT}:{RUNNER_SOURCE}"), cwd=prior.ROOT
        )
        if hashlib.sha256(frozen_source).hexdigest() != FROZEN_RUNNER_SHA:
            raise ValueError("frozen span runner source differs")
        expected = {
            **expected,
            "source_manifest": {
                **expected["source_manifest"],
                RUNNER_SOURCE: FROZEN_RUNNER_SHA,
            },
        }
    if protocol != expected:
        raise ValueError("span protocol or frozen inputs differ")
    return protocol, digest


def _save_new(path: Path, payload: dict) -> None:
    # Encode before creating the evidence file. The exclusive creation and
    # flush/fsync semantics match the earlier writer, without locale dependence.
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


BOUNDARY_ERRORS = (
    "gold_exact",
    "gold_same_end_overreach",
    "gold_same_end_underreach",
    "gold_wrong_end",
    "gold_missing_span",
    "nongold_cluster_selected",
)


def score(case, arm, lattice, record, state, outcome):
    groups, active, clusters = staged._groups_and_state(
        case["user_message"], lattice, record["labels"], state
    )
    gold = {span for span, _ in prior.gold_items(case, "events")}
    lookup = {c.id: prior.candidate_key(c) for cs in clusters.values() for c in cs}
    chosen = [lookup[pid] for pid in outcome["spans"].values() if pid != staged.ABSTENTION]

    def overlap(x, y):
        return x[0] == y[0] and max(x[1], y[1]) < min(x[2], y[2])

    conflicts = sum(overlap(x, y) for x, y in itertools.combinations(chosen, 2))
    row = {
        "selected": len(chosen),
        "span_correct": sum(s in gold for s in chosen),
        "overlap_conflicts": conflicts,
        "complete_exact": set(chosen) == gold and not conflicts,
        "overflow": len(chosen) > 3,
    }
    diagnostics = dict.fromkeys(BOUNDARY_ERRORS, 0)
    for rep, cs in clusters.items():
        cluster_gold = {prior.candidate_key(c) for c in cs} & gold
        pid = outcome["spans"][rep]
        selected = None if pid == staged.ABSTENTION else lookup[pid]
        if not cluster_gold and selected is not None:
            diagnostics["nongold_cluster_selected"] += 1
        for expected in cluster_gold:
            if selected is None:
                key = "gold_missing_span"
            elif selected == expected:
                key = "gold_exact"
            elif (selected[0], selected[2]) != (expected[0], expected[2]):
                key = "gold_wrong_end"
            elif selected[1] < expected[1]:
                key = "gold_same_end_overreach"
            else:
                key = "gold_same_end_underreach"
            diagnostics[key] += 1
    row.update(diagnostics)
    row["gold_end_correct"] = sum(diagnostics[k] for k in BOUNDARY_ERRORS[:3])
    if arm == "rank":
        ranks = outcome["ranks"]
        row["rank_top3_gold"] = len({lookup[pid] for ids in ranks.values() for pid in ids} & gold)
    if arm == "boundary":
        ends = outcome["ends"]
        selected_groups = [groups[gid] for gid in ends.values() if gid != staged.ABSTENTION]
        end_gold = {prior.candidate_key(c) for g in selected_groups for c in g.candidates} & gold
        multi_reps = {
            rep for rep in clusters if sum(state["clusters"][g] == rep for g in active) > 1
        }
        multi_gold = {prior.candidate_key(c) for rep in multi_reps for c in clusters[rep]} & gold
        row.update(
            boundary_end_gold=len(end_gold),
            boundary_start_correct=sum(s in end_gold for s in chosen),
            boundary_multi_end_gold=len(multi_gold),
            boundary_multi_end_gold_preserved=len(multi_gold & end_gold),
        )
    return row


def process_arm(case, arm, lattice, record, state, fetch, protocol):
    ident = v1.call_id(case, arm)
    if _state_digest(state) != protocol["input_state_sha256"][case["id"]]:
        raise ValueError("initial frozen state differs")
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
    }
    steps, partial = [], None
    for step in (1, 2) if arm == "boundary" else (1,):
        view = contract.build_request(
            arm, step, case["user_message"], lattice, record["labels"], state, partial
        )
        before = _state_digest({"state": state, "partial": partial})
        if view is None:
            if arm != "boundary" or step != 2:
                raise ValueError("unexpected skipped request")
            steps.append({"step": step, "called": False, "state_sha256": before})
            partial = contract.finalize_boundary(
                partial, case["user_message"], lattice, record["labels"], state
            )
            continue
        digest = _digest(view)
        if step == 1 and digest != protocol["request_sha256"][ident]:
            raise ValueError("initial request differs")
        evidence, sha = fetch(step, view, before)
        attempt = {
            "step": step,
            "called": True,
            "request_sha256": digest,
            "state_before_sha256": before,
            "raw_sha256": sha,
            "latency_ms": evidence["latency_ms"],
            "error": None,
        }
        steps.append(attempt)
        if evidence["transport_error"] is not None or evidence["finish_reason"] != "stop":
            error = evidence["transport_error"]
            row["error"] = attempt["error"] = (
                f"transport:{error}" if error is not None else "finish_reason"
            )
            break
        try:
            partial = contract.validate_response(
                arm,
                step,
                evidence["raw"],
                case["user_message"],
                lattice,
                record["labels"],
                state,
                partial,
            )
        except ValidationError as exc:
            row["error"] = attempt["error"] = exc.code
            break
        attempt["state_after_sha256"] = _state_digest({"state": state, "partial": partial})
    else:
        row.update(contract_valid=True, **score(case, arm, lattice, record, state, partial))
    row.update(
        request_sha256=protocol["request_sha256"][ident],
        latency_ms=round(sum(s.get("latency_ms", 0) for s in steps), 3),
        physical_calls=sum(s["called"] for s in steps),
        stages=steps,
    )
    return row


def _ratio(numer, denom):
    return numer / denom if denom else None


def summarize(coverages, rows):
    by_id = {}
    for row in rows:
        by_id.setdefault(row["id"], {})[row["arm"]] = row
    triplets = [
        v
        for v in by_id.values()
        if set(v) == set(ARMS) and all(r["contract_valid"] for r in v.values())
    ]
    summary = {
        "attempted_arm_rows": len(rows),
        "planned_arm_rows": len(coverages),
        "valid_triplets": len(triplets),
        "physical_calls": sum(r["physical_calls"] for r in rows),
        "max_planned_physical_calls": len(coverages) // 3 * 4,
        "failed_contract_calls": sum(not r["contract_valid"] for r in rows),
        "complete": len(triplets) * 3 == len(coverages),
        "arms": {},
    }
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
                *BOUNDARY_ERRORS,
            )
        }
        correct, expected, included, selected = (
            totals[key] for key in ("span_correct", "expected", "included", "selected")
        )
        totals.update(
            span_recall=_ratio(correct, expected),
            conditional_span_recall=_ratio(correct, included),
            span_precision=_ratio(correct, selected),
            span_omission_rate=_ratio(expected - correct, expected),
            conditional_span_omission_rate=_ratio(included - correct, included),
            wrong_span_selections=selected - correct,
            latency_p50_ms=v1.percentile([r["latency_ms"] for r in valid], 0.5),
            latency_p95_ms=v1.percentile([r["latency_ms"] for r in valid], 0.95),
            wall_latency_p50_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.5),
            wall_latency_p95_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.95),
        )
        if arm == "rank":
            totals["rank_top3_gold"] = sum(r["rank_top3_gold"] for r in valid)
        if arm == "boundary":
            for key in (
                "boundary_end_gold",
                "boundary_start_correct",
                "boundary_multi_end_gold",
                "boundary_multi_end_gold_preserved",
            ):
                totals[key] = sum(r[key] for r in valid)
        summary["arms"][arm] = {
            "valid_triplet_metrics": totals,
            "attempted_cases": sum(r["arm"] == arm for r in rows),
            "planned_cases": sum(r["arm"] == arm for r in coverages),
        }
    return summary


def result_for(coverages, rows, checkpoints, protocol_sha256):
    return {
        "scope": "exposed_ES_frozen_recorded_S1_S2_span_only_not_live_end_to_end",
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


def _raw_path(directory, ident, step):
    return directory / f"{ident}-step{step}.json"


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

            def fetch(step, view, before, *, runtime=runtime, batch=batch, ident=ident):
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
                evidence = {
                    "raw": raw,
                    "finish_reason": finish,
                    "transport_error": error,
                    "request_sha256": _digest(view),
                    "state_before_sha256": before,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "step": step,
                    "batch": batch,
                    "runtime": runtime,
                }
                path = _raw_path(directory, ident, step)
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
            calls += row["physical_calls"]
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
    protocol, protocol_sha256 = committed_protocol(
        gate_directory, staged_directory, historical_replay=True
    )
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

            def fetch(step, view, before, *, runtime=runtime, batch=batch, ident=ident):
                path = _raw_path(directory, ident, step)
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
                        "step",
                        "batch",
                        "runtime",
                    }
                    or evidence["request_sha256"] != _digest(view)
                    or evidence["state_before_sha256"] != before
                    or evidence["step"] != step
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
                    raise ValueError("dynamic request or evidence differs")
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
            calls += row["physical_calls"]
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
        raise ValueError("span replay differs")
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
    parser.add_argument("--container", default="maeumcall-span-ranking-boundary-dev")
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
