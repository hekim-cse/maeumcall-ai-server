"""Two-phase fixed evidence run of three independent scope classification stages."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_hierarchy as contract
from experiments.as_safety_v2.negation_scope_hierarchy_scoring import summarize_hierarchy
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json
from scripts import as_safety_fixed_evidence_session_v2 as session
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import run_as_safety_negation_scope_pruning as previous
from scripts.as_safety_training_artifact_io import publish_bytes

base = previous.base
PROTOCOL = base.DATA / "as-safety-negation-scope-hierarchy-development-protocol.v1.json"
DERIVED = base.DATA / "as-safety-negation-scope-hierarchy-derived-protocol.v1.json"
SELECTION = base.BASE / "results/as-safety-negation-scope-hierarchy-selection-development.v1.json"
RESULT = base.BASE / "results/as-safety-negation-scope-hierarchy-development.v1.json"
PREVIOUS_RESULT = base.BASE / "results/as-safety-negation-scope-pruning-development.v1.json"
PREVIOUS_SHA = "af4713d807dfe134246fdf9725a43a82d065b2c090027aa587ecfa64d7bb9aeb"
STAGES = ("selection", "kind", "relation")
SOURCES = tuple(
    dict.fromkeys(
        (
            *previous.SOURCES,
            "experiments/as_safety_v2/negation_scope_hierarchy.py",
            "experiments/as_safety_v2/negation_scope_hierarchy_scoring.py",
            "scripts/as_safety_fixed_evidence_session_v2.py",
            "scripts/as_safety_negation_scope_runtime_v3.py",
            "scripts/audit_as_safety_nonoccurrence_gate.py",
            "scripts/run_as_safety_filtered_event_pair.py",
            "scripts/run_as_safety_hazard_presence_gate.py",
            "scripts/run_as_safety_predicted_inventory_development.py",
            "scripts/run_as_safety_negation_scope_hierarchy.py",
            "docs/portfolio/nlu_safety_negation_scope_hierarchy_method.md",
        )
    )
)


def items():
    return previous.items()


@lru_cache(maxsize=1)
def indexed():
    return {i["id"]: i for i in items()}


def inventories():
    return previous.inventories(previous.SELECTED)


def previous_result():
    raw = PREVIOUS_RESULT.read_bytes()
    if PREVIOUS_RESULT.is_symlink() or base.sha(raw) != PREVIOUS_SHA:
        raise ValueError("prior compact/grouped result differs")
    result = parse_finite_model_json(raw.decode("utf-8"))
    if (
        not result["complete"]
        or result["attempted_calls"] != 52
        or result["model_sha256"] != base.MODELS["kanana"]
    ):
        raise ValueError("prior result identity differs")
    return result


def _context(item):
    inv = inventories()[item["id"]]
    return inv, (item["message"], item["coordinate"], inv.inventory, inv.cue_groups)


def selection_outcome(row):
    return {key: row[key] for key in ("status", "core_id", "cue_ids")}


def _spec(item, arm, inv, messages, fmt):
    return {
        "item_id": item["id"],
        "arm": arm,
        "inventory_sha256": base.digest(asdict(inv)),
        "request_sha256": base.digest([messages, fmt]),
    }


def selection_plan():
    for item in items():
        inv, args = _context(item)
        messages, fmt = contract.build_selection(*args)
        yield _spec(item, "selection", inv, messages, fmt), messages, fmt


def manifest():
    prior = previous.manifest()
    previous_result()
    plan = [s for s, *_ in selection_plan()]
    if len(plan) != 26:
        raise ValueError("selection cohort differs")
    pins = {p: base.sha((base.ROOT / p).read_bytes()) for p in SOURCES}
    previous.require_future_dependency_pins(pins)
    previous.supplemental_dependency_audit()
    return {
        k: prior[k]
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
            "coverage_sha256",
            "previous_scalar_result_sha256",
            "selected_config",
        )
    } | {
        "scope": "exposed_development_hierarchical_scope_only",
        "previous_protocol_sha256": previous.check(False),
        "previous_result_sha256": PREVIOUS_SHA,
        "implementation_pins": pins,
        "plan": plan,
        "selection_calls": 26,
        "label_calls_upper_bound": 52,
        "derived_policy": "all and only valid nonempty selection rows, canonical ID mapping; kind and relation independently receive identical selected source IDs and core, neither sees the other labels; alternate order by fixed item index; commit derived plan before calls",
        "failure_policy": "no retry or repair; source IDs only; invalid selection skips children; invalid required child rejects cascade; incomplete phases never scored; v2 session and v3 runtime",
        "sealed_data_used": False,
        "training_executed": False,
        "service_changed": False,
    }


def _check_file(path, expected, committed):
    raw = path.read_bytes()
    if path.is_symlink() or raw != base.bytes_json(expected):
        raise ValueError(f"fixed artifact differs: {path.name}")
    if (
        committed
        and subprocess.check_output(
            ("git", "show", f"HEAD:{path.relative_to(base.ROOT)}"), cwd=base.ROOT
        )
        != raw
    ):
        raise ValueError(f"artifact not committed: {path.name}")
    return base.sha(raw)


def check(committed=True):
    return _check_file(PROTOCOL, manifest(), committed)


_PHASE_FIELDS = {
    "protocol_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "attested_calls",
    "unattested_attempt",
    "rows",
}
_META_FIELDS = {
    "input_tokens",
    "elapsed_seconds",
    "finish_reason",
    "transport_error",
    "evidence_sha256",
}
_BASE_ERRORS = {"invalid_json", "duplicate_key", "nonfinite_number"}
_SELECTION_ERRORS = _BASE_ERRORS | {
    "scope_ids_fields_invalid",
    "scope_core_id_invalid",
    "scope_cues_invalid",
    "scope_abstain_inconsistent",
    "scope_cue_id_invalid",
    "scope_cue_duplicate",
}


def _digest_valid(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _verify_complete_phase(result, plan, selection_result=None):
    count = len(plan)
    if (
        type(result) is not dict
        or set(result) != _PHASE_FIELDS
        or not _digest_valid(result["protocol_sha256"])
        or result["complete"] is not True
        or result["runtime_final_attested"] is not bool(count)
        or result["unattested_attempt"] is not None
        or type(result["rows"]) is not list
        or len(result["rows"]) != count
        or any(
            type(result[key]) is not int or result[key] != count
            for key in ("planned_calls", "attempted_calls", "attested_calls")
        )
    ):
        raise ValueError("phase incomplete or metadata differs")
    seen = set()
    parents = (
        {r["item_id"]: selection_outcome(r) for r in selection_result["rows"]}
        if selection_result
        else {}
    )
    for row, (spec, *_) in zip(result["rows"], plan, strict=True):
        arm = spec["arm"]
        output_fields = (
            {"status", "core_id", "cue_ids"} if arm == "selection" else {"status", "labels"}
        )
        if (
            type(row) is not dict
            or set(row) != set(spec) | output_fields | _META_FIELDS
            or any(row[k] != v for k, v in spec.items())
            or not _digest_valid(row["evidence_sha256"])
            or row["evidence_sha256"] in seen
            or type(row["input_tokens"]) is not int
            or not 0 < row["input_tokens"] <= 4096 - base.POLICY.max_tokens
        ):
            raise ValueError("phase row metadata differs")
        seen.add(row["evidence_sha256"])
        outcome = {k: row[k] for k in output_fields}
        status = outcome["status"]
        if type(status) is not str:
            raise ValueError("phase status differs")
        evidence_status = previous.sparse.evidence_status(
            {
                "raw": None if row["transport_error"] is not None else "",
                **{k: row[k] for k in ("elapsed_seconds", "finish_reason", "transport_error")},
            }
        )
        if policy.is_fatal_transport(row["transport_error"]):
            raise ValueError("fatal response cannot be complete")
        if status == "ok":
            _, args = _context(indexed()[row["item_id"]])
            raw = json.dumps(
                {k: v for k, v in outcome.items() if k != "status"}, ensure_ascii=False
            )
            decoded = (
                contract.decode_selection(raw, *args)
                if arm == "selection"
                else contract.decode_labels(arm, raw, *args, parents[row["item_id"]])
            )
            if evidence_status != "ok" or base.digest(decoded) != base.digest(outcome):
                raise ValueError("phase normalized output differs")
        else:
            blank = (
                {"status": status, "core_id": None, "cue_ids": []}
                if arm == "selection"
                else {"status": status, "labels": {}}
            )
            allowed = (
                _SELECTION_ERRORS
                if arm == "selection"
                else _BASE_ERRORS | {"scope_cue_fields_invalid", f"scope_cue_{arm}_invalid"}
            )
            if base.digest(outcome) != base.digest(blank) or (
                status != evidence_status if evidence_status != "ok" else status not in allowed
            ):
                raise ValueError("phase error output differs")


def _verify_selection_phase(result):
    _verify_complete_phase(result, tuple(selection_plan()))


def derived_plan(selection_result):
    _verify_selection_phase(selection_result)
    for n, row in enumerate(selection_result["rows"]):
        selection = selection_outcome(row)
        if selection["status"] != "ok" or not selection["cue_ids"]:
            continue
        item = indexed()[row["item_id"]]
        inv, args = _context(item)
        for arm in ("kind", "relation") if n % 2 == 0 else ("relation", "kind"):
            messages, fmt = contract.build_labels(arm, *args, selection)
            spec = _spec(item, arm, inv, messages, fmt) | {"selection_sha256": base.digest(row)}
            yield spec, messages, fmt


def derived_manifest(selection_result):
    protocol_sha = check(False)
    if selection_result["protocol_sha256"] != protocol_sha:
        raise ValueError("selection protocol differs")
    plan = [s for s, *_ in derived_plan(selection_result)]
    return {
        "protocol_sha256": protocol_sha,
        "selection_result_sha256": base.sha(base.bytes_json(selection_result)),
        "planned_calls": len(plan),
        "plan": plan,
        "scope": "fixed_from_all_valid_nonempty_upstream_model_outputs_no_gold",
    }


def check_derived(selection_result, committed=True):
    _check_file(SELECTION, selection_result, committed)
    if committed:
        check(True)
    return _check_file(DERIVED, derived_manifest(selection_result), committed)


def interpret(spec, record, digest, selection_result=None):
    if (
        type(record) is not dict
        or set(record) != {"request_sha256", "input_tokens", "evidence"}
        or record["request_sha256"] != spec["request_sha256"]
        or type(record["input_tokens"]) is not int
        or not 0 < record["input_tokens"] <= 4096 - base.POLICY.max_tokens
    ):
        raise ValueError("record request/token differs")
    item = indexed()[spec["item_id"]]
    _, args = _context(item)
    evidence = record["evidence"]
    status = previous.sparse.evidence_status(evidence)
    arm = spec["arm"]
    if arm == "selection":
        outcome = (
            contract.decode_selection(evidence["raw"], *args)
            if status == "ok"
            else {"status": status, "core_id": None, "cue_ids": []}
        )
    elif arm in ("kind", "relation"):
        if selection_result is None:
            raise ValueError("missing selected evidence")
        row = next(r for r in selection_result["rows"] if r["item_id"] == spec["item_id"])
        if base.digest(row) != spec["selection_sha256"]:
            raise ValueError("upstream row digest differs")
        outcome = (
            contract.decode_labels(arm, evidence["raw"], *args, selection_outcome(row))
            if status == "ok"
            else {"status": status, "labels": {}}
        )
    else:
        raise ValueError("unexpected arm")
    return {
        **spec,
        **outcome,
        "input_tokens": record["input_tokens"],
        "elapsed_seconds": evidence["elapsed_seconds"],
        "finish_reason": evidence["finish_reason"],
        "transport_error": evidence["transport_error"],
        "evidence_sha256": digest,
    }


def _phase(phase, selection_result):
    if phase == "selection" and selection_result is None:
        return check(), tuple(selection_plan())
    if phase == "labels" and selection_result is not None:
        return check_derived(selection_result), tuple(derived_plan(selection_result))
    raise ValueError("invalid phase inputs")


def _empty_label_phase(directory):
    if Path(directory).exists() or Path(directory).is_symlink():
        raise ValueError("zero planned labels must have no evidence directory")
    return {
        "complete": True,
        "runtime_final_attested": False,
        "planned_calls": 0,
        "attempted_calls": 0,
        "attested_calls": 0,
        "unattested_attempt": None,
        "rows": [],
    }


def replay_phase(phase, directory, selection_result=None):
    digest, plan = _phase(phase, selection_result)
    result = (
        session.replay(
            directory, digest, plan, lambda s, r, d: interpret(s, r, d, selection_result)
        )
        if plan
        else _empty_label_phase(directory)
    )
    return {"protocol_sha256": digest, **result}


def run_phase(phase, directory, model_path, container, selection_result=None):
    digest, plan = _phase(phase, selection_result)
    if plan:
        session.execute(
            directory,
            model_path,
            container,
            digest,
            plan,
            lambda s, r, d: interpret(s, r, d, selection_result),
        )
    return replay_phase(phase, directory, selection_result)


def build_result(selection_result, label_result):
    _verify_selection_phase(selection_result)
    plan = tuple(derived_plan(selection_result))
    expected_plan = [s for s, *_ in plan]
    if label_result["protocol_sha256"] != check_derived(selection_result, False):
        raise ValueError("label phase protocol differs")
    complete = label_result["complete"] is True
    if complete:
        _verify_complete_phase(label_result, plan, selection_result)
    if complete and (
        len(label_result["rows"]) != len(expected_plan)
        or label_result["attempted_calls"] != len(expected_plan)
        or label_result["attested_calls"] != len(expected_plan)
    ):
        raise ValueError("label phase count differs")
    for row, spec in zip(label_result["rows"], expected_plan, strict=complete):
        if any(row[k] != v for k, v in spec.items()):
            raise ValueError("label rows differ from plan")
    baseline = [r for r in previous.wide.old_result()["rows"] if r["arm"] == "baseline"]
    summary = (
        summarize_hierarchy(
            items(),
            inventories(),
            selection_result["rows"],
            [r for r in label_result["rows"] if r["arm"] == "kind"],
            [r for r in label_result["rows"] if r["arm"] == "relation"],
            baseline,
            previous_result()["rows"],
        )
        if complete
        else None
    )
    return {
        "protocol_sha256": selection_result["protocol_sha256"],
        "derived_protocol_sha256": label_result["protocol_sha256"],
        "model_sha256": base.MODELS["kanana"],
        "previous_result_sha256": PREVIOUS_SHA,
        "complete": complete,
        "attempted_calls": selection_result["attempted_calls"] + label_result["attempted_calls"],
        "selection": selection_result,
        "labels": label_result,
        "summary": summary,
    }


def load_selection():
    if SELECTION.is_symlink():
        raise ValueError("selection result symlink")
    return parse_finite_model_json(SELECTION.read_text())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    m = p.add_mutually_exclusive_group(required=True)
    for action in ("freeze", "check", "derive", "check-derived", "run", "replay"):
        m.add_argument("--" + action, action="store_true")
    p.add_argument("--phase", choices=("selection", "labels"))
    p.add_argument("--private-dir", type=Path)
    p.add_argument("--selection-dir", type=Path)
    p.add_argument("--model-path", type=Path)
    p.add_argument("--container")
    p.add_argument("--result", type=Path)
    a = p.parse_args()
    if a.freeze:
        publish_bytes(PROTOCOL, base.bytes_json(manifest()))
        print(check(False))
        return
    if a.check:
        print(check(False))
        return
    if a.derive or a.check_derived:
        selection = load_selection()
        if a.derive:
            if not a.selection_dir:
                p.error("derive requires private selection evidence")
            if base.bytes_json(replay_phase("selection", a.selection_dir)) != base.bytes_json(
                selection
            ):
                raise ValueError("selection private replay differs")
            check(True)
            _check_file(SELECTION, selection, True)
            publish_bytes(DERIVED, base.bytes_json(derived_manifest(selection)))
        print(check_derived(selection, False))
        return
    if not a.phase or not a.private_dir or not a.result:
        p.error("phase/private-dir/result required")
    output = policy.guard_live_result_path(a.private_dir, a.result)
    selection = load_selection() if a.phase == "labels" else None
    if a.run:
        if a.phase == "labels":
            if not a.selection_dir:
                p.error("labels require private selection evidence")
            if base.bytes_json(replay_phase("selection", a.selection_dir)) != base.bytes_json(
                selection
            ):
                raise ValueError("selection private replay differs")
            if tuple(derived_plan(selection)):
                from scripts.as_safety_local_docker import local_docker

                expected = session.historical._read(a.selection_dir / "start.json")["runtime"]
                if (
                    base.runtime.runtime_check(a.container, a.model_path, local_docker())
                    != expected
                ):
                    raise ValueError("runtime changed between phases")
        if not a.model_path or not a.container:
            p.error("model/container required")
        result = run_phase(a.phase, a.private_dir, a.model_path, a.container, selection)
    else:
        result = replay_phase(a.phase, a.private_dir, selection)
    if a.phase == "labels":
        result = build_result(selection, result)
    publish_bytes(policy.guard_live_result_path(a.private_dir, output), base.bytes_json(result))
    print(f"complete={result['complete']} attempted={result['attempted_calls']}")


if __name__ == "__main__":
    main()
