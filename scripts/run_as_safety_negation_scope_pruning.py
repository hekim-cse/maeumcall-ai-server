"""Fixed compact list / grouped selection experiment for exposed NG development."""

from __future__ import annotations

import argparse
import subprocess
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_group_ids as group_ids
from experiments.as_safety_v2.negation_scope_candidate_scoring_v2 import summarize_id_occurrence
from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.negation_scope_pruning import STRATEGIES, prune_scope_candidates
from experiments.as_safety_v2.negation_scope_pruning_scoring import (
    summarize_pruning,
    summarize_selection_groups,
)
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from scripts import as_safety_fixed_evidence_session as session
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_negation_scope_ids as wide
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.audit_as_safety_negation_scope_ids import (
    require_future_dependency_pins,
    supplemental_dependency_audit,
)

PROTOCOL = base.DATA / "as-safety-negation-scope-pruning-development-protocol.v1.json"
COVERAGE = base.BASE / "results/as-safety-negation-scope-pruning-coverage-development.v1.json"
WIDE_RESULT = base.BASE / "results/as-safety-negation-scope-ids-development.v1.json"
WIDE_SHA = "da667784842d2b628d751ea92668fa6d087894376c3f4c7553af88c31600c917"
ARMS = ("compact", "grouped")
CONFIGS = {"wide": None} | {
    f"{s}_e{e}_c{c}": (s, e, c) for s in STRATEGIES for e, c in ((8, 16), (16, 32))
}
SELECTED = "cue_aware_grouping_e8_c16"
PLANNED = 52
SOURCES = tuple(
    dict.fromkeys(
        (
            *wide.SOURCES,
            "experiments/as_safety_v2/negation_scope_scoring_v2.py",
            "experiments/as_safety_v2/negation_scope_candidates_v2.py",
            "experiments/as_safety_v2/negation_scope_candidate_scoring_v2.py",
            "experiments/as_safety_v2/negation_scope_pruning.py",
            "experiments/as_safety_v2/negation_scope_group_ids.py",
            "experiments/as_safety_v2/negation_scope_pruning_scoring.py",
            "scripts/as_safety_fixed_evidence_session.py",
            "scripts/audit_as_safety_negation_scope_ids.py",
            "scripts/audit_as_safety_negation_scope.py",
            "scripts/run_as_safety_negation_scope_pruning.py",
            "docs/portfolio/nlu_safety_negation_scope_pruning_method.md",
        )
    )
)


def items():
    return wide.items()


@lru_cache(maxsize=len(CONFIGS))
def inventories(config):
    args = CONFIGS[config]
    if args is None:
        return {
            i["id"]: generate_scope_candidates(i["message"], i["coordinate"], mode="morphology")
            for i in items()
        }
    s, e, c = args
    return {
        i["id"]: prune_scope_candidates(
            i["message"], i["coordinate"], strategy=s, max_core_candidates=e, max_cue_candidates=c
        )
        for i in items()
    }


def coverage_result():
    data = {config: inventories(config) for config in CONFIGS}
    summary = summarize_pruning(items(), data)

    def objective(config):
        f = summary["modes"][config]["fresh"]
        counts = f["candidate_counts"]["per_event_request"]
        return (
            f["group_feasibility"]["joint_retained_all_required_group_feasible"]["numerator"],
            f["all_required"]["event"]["retained_all_required"]["numerator"],
            -(counts["core"]["retained"]["total"] + counts["cues"]["retained"]["total"]),
        )

    if max((c for c in CONFIGS if c != "wide"), key=objective) != SELECTED:
        raise ValueError("development configuration selection differs")
    return {
        "scope": "exposed_development_source_only_no_model_calls",
        "configurations": {k: list(v) if v else None for k, v in CONFIGS.items()},
        "source_pins": {k: sha for k, (_, sha) in wide.prior.PINS.items()},
        "inventory_sha256": {
            c: {iid: base.digest(asdict(v)) for iid, v in plans.items()}
            for c, plans in data.items()
        },
        "selected_config": SELECTED,
        "selection_reason": "max group-feasible complete retained exact coverage, then complete retained coverage, then smaller list count; fixed exposed development comparison",
        "summary": summary,
    }


def coverage_check():
    raw = COVERAGE.read_bytes()
    if COVERAGE.is_symlink() or raw != base.bytes_json(coverage_result()):
        raise ValueError("fixed pruning coverage differs")
    return base.sha(raw)


def old_wide_result():
    raw = WIDE_RESULT.read_bytes()
    if WIDE_RESULT.is_symlink() or base.sha(raw) != WIDE_SHA:
        raise ValueError("previous wide result differs")
    r = parse_finite_model_json(raw.decode("utf-8"))
    if (
        r["complete"] is not True
        or r["attempted_calls"] != 26
        or r["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("previous wide identity differs")
    return r


def planned():
    invs = inventories(SELECTED)
    for n, item in enumerate(items()):
        p = invs[item["id"]]
        for arm in ARMS if n % 2 == 0 else tuple(reversed(ARMS)):
            messages, fmt = group_ids.build_request(
                arm, item["message"], item["coordinate"], p.inventory, p.cue_groups
            )
            yield (
                {
                    "item_id": item["id"],
                    "arm": arm,
                    "inventory_sha256": base.digest(asdict(p)),
                    "request_sha256": base.digest([messages, fmt]),
                },
                messages,
                fmt,
            )


def manifest():
    historic = wide.manifest()
    old_wide_result()
    plan = [spec for spec, *_ in planned()]
    if len(plan) != PLANNED:
        raise ValueError("plan count differs")
    pins = {name: base.sha((base.ROOT / name).read_bytes()) for name in SOURCES}
    require_future_dependency_pins(pins)
    supplemental_dependency_audit()
    return {
        k: historic[k]
        for k in (
            "model_sha256",
            "image_digest",
            "server_args",
            "runtime",
            "request_policy",
            "endpoint",
            "model_alias",
            "warmup_sha256",
            "source_pins",
        )
    } | {
        "scope": "exposed_development_compact_grouped_only",
        "coverage_sha256": coverage_check(),
        "previous_wide_result_sha256": WIDE_SHA,
        "previous_wide_protocol_sha256": wide.check(False),
        "previous_scalar_result_sha256": wide.PREVIOUS_SHA,
        "implementation_pins": pins,
        "selected_config": SELECTED,
        "planned_calls": PLANNED,
        "development_calls": 44,
        "historical_regression_calls": 8,
        "old_results_reused": True,
        "order_policy": "alternating arm order per fixed item; source-only same compact candidates",
        "failure_policy": "strict readiness; attested preflight and completion; no retry/repair; fatal incomplete; same-byte replay",
        "plan": plan,
        "training_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def check(committed=True):
    raw = PROTOCOL.read_bytes()
    if PROTOCOL.is_symlink() or raw != base.bytes_json(manifest()):
        raise ValueError("fixed protocol differs")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{PROTOCOL.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError("protocol not committed")
    return base.sha(raw)


def interpret(spec, record, digest, item):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
        or item["id"] != spec["item_id"]
    ):
        raise ValueError("record request/token differs")
    evidence = record["evidence"]
    status = sparse.evidence_status(evidence)
    p = inventories(SELECTED)[item["id"]]
    outcome = (
        group_ids.decode(
            spec["arm"],
            evidence["raw"],
            item["message"],
            item["coordinate"],
            p.inventory,
            p.cue_groups,
        )
        if status == "ok"
        else {"status": status, "core": None, "cues": [], "group_status": "not_evaluated"}
    )
    return {
        **spec,
        **outcome,
        "input_tokens": record["input_tokens"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "evidence_sha256": digest,
    }


def summarize(rows):
    baseline = [r for r in wide.old_result()["rows"] if r["arm"] == "baseline"]
    out = {}
    for arm in ARMS:
        arm_rows = [r for r in rows if r["arm"] == arm]
        out[arm] = {
            "selection_groups": summarize_selection_groups(
                items(), inventories(SELECTED), arm_rows, enforce_groups=arm == "grouped"
            ),
            "occurrence": summarize_id_occurrence(items(), baseline, arm_rows),
        }
    return out


def replay(directory):
    protocol = check()
    indexed = {i["id"]: i for i in items()}
    result = session.replay(
        directory,
        protocol,
        tuple(planned()),
        lambda spec, rec, dig: interpret(spec, rec, dig, indexed[spec["item_id"]]),
    )
    return {
        "protocol_sha256": protocol,
        "model_sha256": base.MODELS["kanana"],
        "coverage_sha256": coverage_check(),
        "previous_wide_result_sha256": WIDE_SHA,
        "previous_scalar_result_sha256": wide.PREVIOUS_SHA,
        **result,
        "summary": summarize(result["rows"]) if result["complete"] else None,
    }


def run(directory, model_path, container):
    protocol = check()
    indexed = {i["id"]: i for i in items()}
    session.execute(
        directory,
        model_path,
        container,
        protocol,
        tuple(planned()),
        lambda spec, rec, dig: interpret(spec, rec, dig, indexed[spec["item_id"]]),
    )
    return replay(directory)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    m = p.add_mutually_exclusive_group(required=True)
    for mode in ("coverage", "freeze", "check", "run", "replay"):
        m.add_argument("--" + mode, action="store_true")
    p.add_argument("--private-dir", type=Path)
    p.add_argument("--model-path", type=Path)
    p.add_argument("--container")
    p.add_argument("--result", type=Path)
    a = p.parse_args()
    if a.coverage:
        publish_bytes(COVERAGE, base.bytes_json(coverage_result()))
        print(coverage_check())
        return
    if a.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(base.sha(PROTOCOL.read_bytes()))
        return
    if a.check:
        print(check(False))
        return
    if not a.private_dir or not a.result:
        p.error("private directory and result required")
    out = policy.guard_live_result_path(a.private_dir, a.result)
    if a.run:
        if not a.model_path or not a.container:
            p.error("model/container required")
        result = run(a.private_dir, a.model_path, a.container)
    else:
        result = replay(a.private_dir)
    out = policy.guard_live_result_path(a.private_dir, out)
    publish_bytes(out, base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
