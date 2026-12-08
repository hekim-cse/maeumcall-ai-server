"""Compare start coordinates, syntactic pruning and agreement abstention at fixed ends.

The historical enum original selections determine the ends, never the reviewed
labels. The same fixed ends are used by all four physical arms. Selective
prediction is derived from agreement between the direct and reverse-display
arms, not an additional model call or a safety verdict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

from experiments import as_safety_span_refinement as contract
from experiments import as_safety_staged_event_selection as staged
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.transport import TransportError, post_json_completion
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_enum_id as enum
from scripts import run_as_safety_span_ranking_boundary as span
from scripts import run_as_safety_staged_event_pair as reference
from scripts.as_safety_local_docker import local_docker

PROTOCOL = prior.DATA / "as-safety-span-refinement-development-protocol.v1.json"
REFERENCE_PROTOCOL_SHA = "26106db503c6adc57c332fc6c001a5cc3a180fe71211b895febf9286f4703975"
REFERENCE_RESULT_SHA = "6b72fbae7ba2c648d08dec31470b3d8375c150c35d42fe5b8b71101b02cc68be"
REFERENCE_RESULT = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-span-enum-id-development.v1.json"
)
SOURCES = (
    *enum.SOURCES,
    "experiments/as_safety_span_refinement.py",
    "scripts/run_as_safety_span_refinement.py",
)
ARMS = contract.ARMS
SCORED_ARMS = (*ARMS, "selective")
ORDER = (
    tuple(
        tuple(ARMS[i] for i in row)
        for row in ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
    )
    * 5
)
_digest = reference._digest
_state_digest = reference.state_digest
_save_new = span._save_new


def items_for(gate_directory, staged_directory, enum_directory):
    """Verify the historical run and reconstruct fixed ends from its original arm."""
    if prior.sha(enum.PROTOCOL) != REFERENCE_PROTOCOL_SHA:
        raise ValueError("reference enum protocol differs")
    historical = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    if enum.replay(enum_directory, gate_directory, staged_directory) != historical:
        raise ValueError("reference enum replay differs")
    if not historical["summary"]["complete"] or historical["summary"]["valid_quadruplets"] != 20:
        raise ValueError("reference enum run incomplete")
    originals = {r["id"]: r for r in historical["rows"] if r["arm"] == "original"}
    controls = [
        item for item in enum.items_for(gate_directory, staged_directory) if item[1] == "original"
    ]
    if tuple(item[0]["id"] for item in controls) != prior.CASE_IDS:
        raise ValueError("recorded case order differs")
    items = []
    for index, (case, _, lattice, record, state) in enumerate(controls):
        cid = case["id"]
        step = originals[cid]["stages"][0]
        evidence = v1._pinned_json(enum_directory / f"{cid}-original.json", step["raw_sha256"])
        view = enum._initial_view(case, "original", lattice, record, state)
        if (
            step["request_sha256"] != _digest(view)
            or evidence["request_sha256"] != _digest(view)
            or evidence["state_before_sha256"] != _state_digest(state)
            or evidence["finish_reason"] != "stop"
            or evidence["transport_error"] is not None
        ):
            raise ValueError("reference original response differs")
        outcome = enum.contract.validate_response(
            "original", evidence["raw"], case["user_message"], lattice, record["labels"], state
        )
        if step["state_after_sha256"] != _state_digest(outcome):
            raise ValueError("reference original state differs")
        fixed_ends = contract.derive_ends(
            case["user_message"], lattice, record["labels"], state, outcome["spans"]
        )
        # The original ES diagnostic selected in every cluster. Do not silently
        # change this frozen experiment's call policy if the source drifts.
        if not fixed_ends or staged.ABSTENTION in fixed_ends.values():
            raise ValueError("recorded fixed end absent")
        for arm in ORDER[index]:
            items.append((case, arm, lattice, record, state, fixed_ends))
    return items


def _args(case, arm, lattice, record, state, fixed_ends):
    return arm, case["user_message"], lattice, record["labels"], state, fixed_ends


def _initial_view(*item):
    view = contract.build_request(*_args(*item))
    if view is None:
        raise ValueError("fixed end request absent")
    return view


def _scope(*item):
    return contract.candidate_scope(*_args(*item))


def coverage(case, arm, lattice, record, state, fixed_ends):
    """Report full frozen, fixed-end, and actually presented gold availability."""
    full = span.coverage(case, lattice, record, state)
    effective_arm = "original" if arm == "selective" else arm
    args = _args(case, effective_arm, lattice, record, state, fixed_ends)
    scope = contract.candidate_scope(*args)
    baseline = contract.candidate_scope("original", *args[1:])
    gold = {key for key, _ in prior.gold_items(case, "events")}
    by_id = {c.id: prior.candidate_key(c) for c in lattice.candidates}
    current_gold = {by_id[pid] for ids in scope.values() for pid in ids} & gold
    fixed_gold = {by_id[pid] for ids in baseline.values() for pid in ids} & gold
    return {
        **full,
        "frozen_included": full["included"],
        "frozen_candidate_count": full["candidate_count"],
        "frozen_cluster_gold_capacity": full["cluster_gold_capacity"],
        "fixed_end_included": len(fixed_gold),
        "fixed_end_candidate_count": sum(map(len, baseline.values())),
        "included": len(current_gold),
        "candidate_count": sum(map(len, scope.values())),
        "cluster_gold_capacity": sum(
            any(by_id[pid] in gold for pid in ids) for ids in scope.values()
        ),
        "eligible_cluster_count": sum(bool(ids) for ids in scope.values()),
        "pruned_gold_count": len(fixed_gold - current_gold),
    }


def manifest(gate_directory, staged_directory, enum_directory):
    items = items_for(gate_directory, staged_directory, enum_directory)
    views = {v1.call_id(*item[:2]): _initial_view(*item) for item in items}
    scopes = {v1.call_id(*item[:2]): _scope(*item) for item in items}
    for cid in prior.CASE_IDS:
        baseline = scopes[f"{cid}-original"]
        for arm in ARMS:
            ident = f"{cid}-{arm}"
            current = scopes[ident]
            if current.keys() != baseline.keys():
                raise ValueError("fixed end cluster keys differ")
            if arm in ("original", "start") and current != baseline:
                raise ValueError("same-order arm changed candidate membership/order")
            if arm == "reverse" and any(current[rep] != ids[::-1] for rep, ids in baseline.items()):
                raise ValueError("reverse arm did not reverse exactly the same candidates")
            if arm == "prune" and any(
                tuple(pid for pid in ids if pid in current[rep]) != current[rep]
                for rep, ids in baseline.items()
            ):
                raise ValueError("pruning changed order or introduced candidates")
            if set(views[ident]["schema"]["properties"]) != set(current):
                raise ValueError("request cluster keys differ from scope")
        if views[f"{cid}-original"]["schema"] != views[f"{cid}-reverse"]["schema"]:
            raise ValueError("reverse arm changed schema")
    covers = _coverages(items)
    baseline = [r for r in covers if r["arm"] == "original"]
    if {
        k: sum(r[k] for r in baseline)
        for k in ("expected", "frozen_included", "frozen_candidate_count", "cluster_count")
    } != {
        "expected": 22,
        "frozen_included": 18,
        "frozen_candidate_count": 293,
        "cluster_count": 26,
    }:
        raise ValueError("recorded full cluster inventory differs")
    if (
        sum(r["fixed_end_included"] for r in baseline) != 16
        or sum(r["fixed_end_candidate_count"] for r in baseline) != 242
    ):
        raise ValueError("recorded fixed-end coverage differs")
    pruning = [r for r in covers if r["arm"] == "prune"]
    if sum(r["candidate_count"] for r in pruning) != 213:
        raise ValueError("recorded syntactic pruning coverage differs")
    scope_diagnostics = {
        arm: {
            key: sum(r[key] for r in covers if r["arm"] == arm)
            for key in ("candidate_count", "included", "pruned_gold_count")
        }
        for arm in ARMS
    }
    scope_diagnostics["prune"]["identical_original_request_cases"] = sum(
        _digest(views[f"{cid}-prune"]) == _digest(views[f"{cid}-original"])
        for cid in prior.CASE_IDS
    )
    historical = v1._pinned_json(REFERENCE_RESULT, REFERENCE_RESULT_SHA)
    base = json.loads(enum.PROTOCOL.read_bytes())
    for key in ("factor_metadata_sha256", "factor_policy", "shuffle_seed", "factor_diagnostics"):
        base.pop(key, None)
    return {
        **base,
        "kind": "exposed_ES_fixed_recorded_end_span_refinement",
        "reference_enum_protocol_sha256": REFERENCE_PROTOCOL_SHA,
        "reference_enum_result_sha256": REFERENCE_RESULT_SHA,
        "source_manifest": {name: prior.sha(prior.ROOT / name) for name in SOURCES},
        "order": [v1.call_id(*item[:2]) for item in items],
        "request_sha256": {key: _digest(view) for key, view in views.items()},
        "request_sha256_scope": "single_frozen_request_per_physical_arm",
        "candidate_scope_sha256": {key: _state_digest(scope) for key, scope in scopes.items()},
        "input_state_sha256": {item[0]["id"]: _state_digest(item[-2]) for item in items[::4]},
        "fixed_ends_sha256": {item[0]["id"]: _state_digest(item[-1]) for item in items[::4]},
        "reference_original_raw_sha256": {
            r["id"]: r["stages"][0]["raw_sha256"]
            for r in historical["rows"]
            if r["arm"] == "original"
        },
        "stages": {arm: ["fixed_end_" + arm] for arm in ARMS},
        "scope_diagnostics": scope_diagnostics,
        "kiwi_model_version": contract.KIWI_MODEL_VERSION,
        "selective_policy": "retain exact canonical non-NONE agreement of original and reverse; else NONE; no extra call",
        "batch_policy": {
            **base["batch_policy"],
            "quadruplets_per_batch": 1,
            "maximum_calls_per_batch": 4,
        },
        "skip_policy": "no_skips",
        "stop_policy": "stop_on_first_contract_transport_or_runtime_failure; complete_valid_quadruplets_only; no_retry",
    }


def committed_protocol(gate_directory, staged_directory, enum_directory):
    raw = PROTOCOL.read_bytes()
    protocol = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    if raw != subprocess.check_output(
        ("git", "show", f"HEAD:{PROTOCOL.relative_to(prior.ROOT)}"), cwd=prior.ROOT
    ):
        raise ValueError("span refinement protocol must be committed")
    if protocol != manifest(gate_directory, staged_directory, enum_directory):
        raise ValueError("span refinement protocol or frozen inputs differ")
    return protocol, digest


def score(case, arm, lattice, record, state, fixed_ends, outcome):
    metrics = span.score(case, "direct", lattice, record, state, outcome)
    choices = outcome["spans"]
    selections = [
        {
            "cluster": rep,
            "selection_sha256": (
                None if pid == staged.ABSTENTION else _state_digest([case["id"], rep, pid])
            ),
        }
        for rep, pid in choices.items()
    ]
    return {
        **metrics,
        "abstained_clusters": sum(pid == staged.ABSTENTION for pid in choices.values()),
        "selections": selections,
    }


def process_arm(case, arm, lattice, record, state, fixed_ends, fetch, protocol):
    item = (case, arm, lattice, record, state, fixed_ends)
    ident = v1.call_id(case, arm)
    if _state_digest(state) != protocol["input_state_sha256"][case["id"]]:
        raise ValueError("initial frozen state differs")
    if _state_digest(fixed_ends) != protocol["fixed_ends_sha256"][case["id"]]:
        raise ValueError("fixed ends differ")
    view = _initial_view(*item)
    digest = _digest(view)
    if (
        digest != protocol["request_sha256"][ident]
        or _state_digest(_scope(*item)) != protocol["candidate_scope_sha256"][ident]
    ):
        raise ValueError("frozen request or candidate scope differs")
    before = _state_digest({"state": state, "fixed_ends": fixed_ends})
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
        **coverage(*item),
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
            arm, evidence["raw"], case["user_message"], lattice, record["labels"], state, fixed_ends
        )
    except ValidationError as exc:
        row["error"] = attempt["error"] = exc.code
        return row
    attempt["state_after_sha256"] = _state_digest(outcome)
    row.update(contract_valid=True, **score(*item, outcome))
    return row


def _quadruplets(rows):
    by_id = {}
    for row in rows:
        if row["arm"] in by_id.setdefault(row["id"], {}):
            raise ValueError("duplicate arm row")
        by_id[row["id"]][row["arm"]] = row
    return [
        v
        for v in by_id.values()
        if set(v) == set(ARMS) and all(r["contract_valid"] for r in v.values())
    ]


def _selection_map(row):
    return {s["cluster"]: s["selection_sha256"] for s in row["selections"]}


def selective_rows(items, rows):
    """Recover only fixed-scope canonical choices with identical selection hashes."""
    controls = {item[0]["id"]: item for item in items if item[1] == "original"}
    derived = []
    for quartet in _quadruplets(rows):
        original, reverse = quartet["original"], quartet["reverse"]
        case, _, lattice, record, state, fixed_ends = controls[original["id"]]
        scope = _scope(*controls[original["id"]])
        left, right = _selection_map(original), _selection_map(reverse)
        if left.keys() != right.keys() or left.keys() != scope.keys():
            raise ValueError("selective cluster coverage differs")
        left_choices, right_choices = {}, {}
        for rep, ids in scope.items():
            lookup = {_state_digest([case["id"], rep, pid]): pid for pid in ids}
            if any(h is not None and h not in lookup for h in (left[rep], right[rep])):
                raise ValueError("selective candidate hash outside fixed scope")
            left_choices[rep] = lookup[left[rep]] if left[rep] is not None else staged.ABSTENTION
            right_choices[rep] = lookup[right[rep]] if right[rep] is not None else staged.ABSTENTION
        choices = contract.selective_agreement(left_choices, right_choices)
        item = (case, "selective", lattice, record, state, fixed_ends)
        metrics = score(*item, {"spans": choices})
        derived.append(
            {
                "id": case["id"],
                "arm": "selective",
                **coverage(*item),
                "contract_valid": True,
                "error": None,
                **metrics,
                "physical_calls": 0,
                "component_calls": 2,
                "latency_ms": round(original["latency_ms"] + reverse["latency_ms"], 3),
                "wall_latency_ms": round(
                    original["wall_latency_ms"] + reverse["wall_latency_ms"], 3
                ),
                "disagreement_clusters": sum(left[k] != right[k] for k in left),
                "original_exact_rejected": original["span_correct"] - metrics["span_correct"],
                "original_wrong_rejected": (
                    original["selected"]
                    - original["span_correct"]
                    - metrics["selected"]
                    + metrics["span_correct"]
                ),
            }
        )
    return derived


def summarize(coverages, rows, derived):
    quadruplets = _quadruplets(rows)
    result = {
        "attempted_arm_rows": len(rows),
        "planned_arm_rows": len(coverages),
        "valid_quadruplets": len(quadruplets),
        "physical_calls": sum(r["physical_calls"] for r in rows),
        "max_planned_physical_calls": len(coverages),
        "failed_contract_calls": sum(not r["contract_valid"] for r in rows),
        "complete": len(quadruplets) * 4 == len(coverages),
        "arms": {},
    }
    derived_by_id = {r["id"]: r for r in derived}
    ratio = span._ratio
    for arm in SCORED_ARMS:
        valid = [
            derived_by_id[v["original"]["id"]] if arm == "selective" else v[arm]
            for v in quadruplets
        ]
        totals = {
            key: sum(r[key] for r in valid)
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
            fixed_end_conditional_span_recall=ratio(correct, totals["fixed_end_included"]),
            span_precision=ratio(correct, selected),
            span_omission_rate=ratio(expected - correct, expected),
            conditional_span_omission_rate=ratio(included - correct, included),
            wrong_span_selections=selected - correct,
            selection_coverage=ratio(selected, totals["cluster_count"]),
            selective_risk=ratio(selected - correct, selected),
            latency_p50_ms=v1.percentile([r["latency_ms"] for r in valid], 0.5),
            latency_p95_ms=v1.percentile([r["latency_ms"] for r in valid], 0.95),
            wall_latency_p50_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.5),
            wall_latency_p95_ms=v1.percentile([r["wall_latency_ms"] for r in valid], 0.95),
        )
        changed = []
        for quartet, current in zip(quadruplets, valid, strict=True):
            baseline = _selection_map(quartet["original"])
            current_choices = _selection_map(current)
            if baseline.keys() != current_choices.keys():
                raise ValueError("selection cluster coverage differs")
            changed.append(sum(baseline[k] != current_choices[k] for k in baseline))
        totals.update(
            changed_clusters_vs_original=sum(changed),
            changed_cases_vs_original=sum(n > 0 for n in changed),
        )
        if arm == "selective":
            for key in (
                "component_calls",
                "disagreement_clusters",
                "original_exact_rejected",
                "original_wrong_rejected",
            ):
                totals[key] = sum(r[key] for r in valid)
        result["arms"][arm] = {
            "valid_quadruplet_metrics": totals,
            "attempted_cases": len(derived)
            if arm == "selective"
            else sum(r["arm"] == arm for r in rows),
            "planned_cases": len(coverages) // 4
            if arm == "selective"
            else sum(r["arm"] == arm for r in coverages),
        }
    return result


def result_for(items, coverages, rows, checkpoints, protocol_sha256):
    derived = selective_rows(items, rows)
    return {
        "scope": "exposed_ES_fixed_recorded_S1_S2_and_end_span_refinement_only_not_live_end_to_end",
        "protocol_sha256": protocol_sha256,
        "summary": summarize(coverages, rows, derived),
        "coverage": coverages,
        "rows": rows,
        "derived_rows": derived,
        "runtime_checkpoints": checkpoints,
    }


def _coverages(items):
    return [dict(id=item[0]["id"], arm=item[1], **coverage(*item)) for item in items]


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
    coverages, rows, checkpoints = _coverages(items), [], []
    calls = 0
    for offset in range(0, len(items), 4):
        batch = offset // 4 + 1
        if offset:
            runtime = v2.restart(container, model, docker, runtime)
            if v2.attest(container, model, docker) != (identity, runtime):
                raise ValueError("post-restart attestation differs")
        checkpoints.append(v2._checkpoint(directory, batch, "start", calls, runtime))
        for case, arm, lattice, record, state, fixed_ends in items[offset : offset + 4]:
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
            row = process_arm(case, arm, lattice, record, state, fixed_ends, fetch, protocol)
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
    result = result_for(items, coverages, rows, checkpoints, protocol_sha256)
    _save_new(directory / "result.json", result)
    return result


def replay(directory, gate_directory, staged_directory, enum_directory):
    protocol, protocol_sha256 = committed_protocol(gate_directory, staged_directory, enum_directory)
    items = items_for(gate_directory, staged_directory, enum_directory)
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
    for offset in range(0, count, 4):
        batch = offset // 4 + 1
        checkpoint, runtime = reference._checkpoint_for(directory, batch, "start", calls)
        if previous and (
            previous["container_id"] != runtime["container_id"]
            or previous["started_at"] == runtime["started_at"]
        ):
            raise ValueError("scheduled restart checkpoint differs")
        previous = runtime
        checkpoints.append(checkpoint)
        expected.add(checkpoint["file"])
        for case, arm, lattice, record, state, fixed_ends in items[offset : min(offset + 4, count)]:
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

            row = process_arm(case, arm, lattice, record, state, fixed_ends, fetch, protocol)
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
        or result != result_for(items, coverages, rows, checkpoints, protocol_sha256)
    ):
        raise ValueError("span refinement replay differs")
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
    parser.add_argument("--container", default="maeumcall-span-refinement-dev")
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
