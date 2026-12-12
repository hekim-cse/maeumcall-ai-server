"""Development candidate-coverage audit and fixed-anchor ID selection run."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import asdict
from functools import lru_cache
from itertools import product
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2.negation_scope_candidate_scoring import (
    selection_availability,
    summarize_coverage,
    summarize_id_occurrence,
)
from experiments.as_safety_v2.negation_scope_candidates import MODES, generate_scope_candidates
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_negation_scope as prior
from scripts import run_as_safety_semantic_occurrence_ablation as previous
from scripts import run_as_safety_sparse_ablation as sparse
from scripts.as_safety_local_docker import local_docker
from scripts.as_safety_negation_scope_runtime_v2 import preflight_and_attempt
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.audit_as_safety_semantic_occurrence_ablation import validate_ready_warmup

PROTOCOL = base.DATA / "as-safety-negation-scope-ids-development-protocol.v1.json"
COVERAGE = base.BASE / "results/as-safety-negation-scope-candidate-coverage-development.v1.json"
PREVIOUS_RESULT = base.BASE / "results/as-safety-negation-scope-development.v1.json"
PREVIOUS_SHA = "b28cff40e98c290760f0bf593d7ff3224a9db20d4c54ddca936e6bec147650a0"
CONFIGS = {f"{mode}_w{width}": (mode, width) for mode, width in product(MODES, (5, 8))}
SELECTED = "morphology_w8"
PLANNED = 26
SOURCES = tuple(
    dict.fromkeys(
        (
            *prior.SOURCES,
            "experiments/as_safety_v2/source_lattice.py",
            "experiments/as_safety_v2/negation_scope_candidates.py",
            "experiments/as_safety_v2/negation_scope_ids.py",
            "experiments/as_safety_v2/negation_scope_candidate_scoring.py",
            "scripts/as_safety_negation_scope_runtime_v2.py",
            "scripts/run_as_safety_negation_scope_ids.py",
            "docs/portfolio/nlu_safety_negation_scope_ids_method.md",
        )
    )
)


def items():
    return prior.items()


@lru_cache(maxsize=len(CONFIGS))
def inventories(config):
    mode, width = CONFIGS[config]
    return {
        i["id"]: generate_scope_candidates(
            i["message"], i["coordinate"], mode=mode, max_window_tokens=width
        )
        for i in items()
    }


def coverage_result():
    all_inventories = {config: inventories(config) for config in CONFIGS}
    return {
        "scope": "already_exposed_fixed_anchor_development_only_no_model_calls",
        "configurations": {
            name: {"mode": mode, "max_window_tokens": width}
            for name, (mode, width) in CONFIGS.items()
        },
        "max_core_candidates": 32,
        "max_cue_candidates": 80,
        "kiwi": {"kiwipiepy": "0.23.2", "model": "0.23.0", "workers": 1},
        "source_pins": {k: sha for k, (_, sha) in prior.PINS.items()},
        "inventory_sha256": {
            config: {iid: base.digest(asdict(inv)) for iid, inv in data.items()}
            for config, data in all_inventories.items()
        },
        "summary": summarize_coverage(items(), all_inventories),
        "selected_config": SELECTED,
        "selection_reason": "development joint retained coverage highest, morphology and union tie; choose morphology-only without redundant union on this cohort",
    }


def coverage_check():
    raw = COVERAGE.read_bytes()
    if COVERAGE.is_symlink() or raw != base.bytes_json(coverage_result()):
        raise ValueError("candidate coverage artifact differs")
    return base.sha(raw)


def old_result():
    raw = PREVIOUS_RESULT.read_bytes()
    if PREVIOUS_RESULT.is_symlink() or base.sha(raw) != PREVIOUS_SHA:
        raise ValueError("historical result differs")
    r = parse_finite_model_json(raw.decode("utf-8"))
    if (
        r["complete"] is not True
        or len(r["rows"]) != 78
        or r["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("historical result identity differs")
    return r


def planned():
    invs = inventories(SELECTED)
    for i in items():
        inv = invs[i["id"]]
        messages, fmt = ids.build_request(i["message"], i["coordinate"], inv)
        yield (
            {
                "item_id": i["id"],
                "request_sha256": base.digest([messages, fmt]),
                "inventory_sha256": base.digest(asdict(inv)),
            },
            messages,
            fmt,
        )


def manifest():
    historic = prior.manifest()
    old_result()
    plan = [spec for spec, *_ in planned()]
    if len(plan) != PLANNED:
        raise ValueError("fixed plan count differs")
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
        "scope": "exposed_development_id_selection_only",
        "coverage_sha256": coverage_check(),
        "previous_result_sha256": PREVIOUS_SHA,
        "previous_protocol_sha256": prior.check(False),
        "implementation_pins": {n: base.sha((base.ROOT / n).read_bytes()) for n in SOURCES},
        "selected_config": SELECTED,
        "planned_calls": PLANNED,
        "primary_calls": 22,
        "regression_calls": 4,
        "baseline_reused": True,
        "failure_policy": "strict readiness; preflight and completion attestations; fatal incomplete, no retry; one-read replay",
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
    inv = inventories(SELECTED)[item["id"]]
    outcome = (
        ids.decode(evidence["raw"], item["message"], item["coordinate"], inv)
        if status == "ok"
        else {"status": status, "core": None, "cues": []}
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
    prior_result = old_result()
    baseline = [r for r in prior_result["rows"] if r["arm"] == "baseline"]
    return {
        "selection": selection_availability(items(), inventories(SELECTED), rows),
        "occurrence": summarize_id_occurrence(items(), baseline, rows),
    }


def run(directory, model_path, container):
    protocol = check()
    docker = local_docker()
    identity, state = base._attest(container, model_path, "kanana", docker)
    if directory.resolve().is_relative_to(base.ROOT):
        raise ValueError("private directory must be outside repository")
    directory.mkdir(mode=0o700, exist_ok=False)
    base._private_check(directory)
    private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    msg, schema = base._warmup_request()
    warmup = {
        "request_sha256": base.digest(base._warmup_request()),
        "evidence": previous.attempt(msg, {"type": "json_object", "schema": schema}),
    }
    private_write(directory, "warmup.json", warmup)
    validate_ready_warmup(warmup)
    indexed = {i["id"]: i for i in items()}
    count = 0
    for spec, messages, fmt in planned():
        tokens, evidence = preflight_and_attempt(
            messages,
            fmt,
            container=container,
            model_path=model_path,
            docker=docker,
            identity=identity,
            state=state,
        )
        count += 1
        record = {
            "request_sha256": spec["request_sha256"],
            "input_tokens": tokens,
            "evidence": evidence,
        }
        digest = private_write(directory, f"{count:03}.json", record)
        row = interpret(spec, record, digest, indexed[spec["item_id"]])
        print(
            json.dumps(
                {
                    "index": count,
                    "item_id": row["item_id"],
                    "status": row["status"],
                    "elapsed_seconds": row["elapsed_seconds"],
                }
            ),
            flush=True,
        )
        if policy.is_fatal_transport(row["transport_error"]):
            break
    if base._attest(container, model_path, "kanana", docker) != (identity, state):
        raise ValueError("final identity differs")
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": count, "completion_calls": count, "runtime": state},
    )
    return replay(directory)


def _read(path):
    return parse_finite_model_json(path.read_bytes().decode("utf-8"))


def replay(directory):
    protocol = check()
    base._private_check(directory)
    start = _read(directory / "start.json")
    if (
        type(start) is not dict
        or set(start) != {"protocol_sha256", "model_sha256", "runtime"}
        or start["protocol_sha256"] != protocol
        or start["model_sha256"] != base.MODELS["kanana"]
        or not sparse._state_valid(start["runtime"])
    ):
        raise ValueError("start identity differs")
    validate_ready_warmup(_read(directory / "warmup.json"))
    indexed = {i["id"]: i for i in items()}
    rows = []
    for n, (spec, *_) in enumerate(planned(), 1):
        path = directory / f"{n:03}.json"
        if not path.exists():
            break
        raw = path.read_bytes()
        row = interpret(
            spec,
            parse_finite_model_json(raw.decode("utf-8")),
            base.sha(raw),
            indexed[spec["item_id"]],
        )
        rows.append(row)
        if policy.is_fatal_transport(row["transport_error"]):
            break
    count = len(rows)
    expected = {"start.json", "warmup.json"} | {f"{n:03}.json" for n in range(1, count + 1)}
    finalized = (directory / "finish.json").exists()
    if finalized:
        previous.validate_finish(_read(directory / "finish.json"), count, start["runtime"], PLANNED)
        if count < PLANNED and (
            not rows or not policy.is_fatal_transport(rows[-1]["transport_error"])
        ):
            raise ValueError("finalized partial must end on fatal transport")
        expected.add("finish.json")
    policy.validate_evidence_inventory(directory, expected)
    complete = policy.is_complete(rows, finalized, planned_slots=PLANNED)
    return {
        "protocol_sha256": protocol,
        "model_sha256": base.MODELS["kanana"],
        "coverage_sha256": coverage_check(),
        "previous_result_sha256": PREVIOUS_SHA,
        "complete": complete,
        "runtime_final_attested": finalized,
        "planned_calls": PLANNED,
        "attempted_calls": count,
        "rows": rows,
        "summary": summarize(rows) if complete else None,
    }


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
