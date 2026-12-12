"""Offline audit of stage-conditional source scope evidence for a fixed NG cohort.

Public auditing checks the committed requests, normalized stage responses,
provenance and recomputed summary, not the authenticity of model inference or
latency. Optional owner-only replay additionally checks the recorded response
bytes in both phases; it does not retokenize or re-certify historical runtime.
No code path invokes a model, Docker or cloud infrastructure.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from experiments.as_safety_v2 import negation_scope_hierarchy as hierarchy
from experiments.as_safety_v2.staged_evidence_v2 import guard_result_path
from scripts import as_safety_sparse_replay_v2 as policy
from scripts import audit_as_safety_negation_scope_ids as wide_auditor
from scripts import run_as_safety_negation_scope_hierarchy as runner
from scripts import run_as_safety_negation_scope_pruning as pruning

_BASE_ERRORS = {"invalid_json", "duplicate_key", "nonfinite_number"}
_SELECTION_ERRORS = _BASE_ERRORS | {
    "scope_ids_fields_invalid",
    "scope_core_id_invalid",
    "scope_cues_invalid",
    "scope_abstain_inconsistent",
    "scope_cue_id_invalid",
    "scope_cue_duplicate",
}
_LABEL_ERRORS = _BASE_ERRORS | {"scope_cue_fields_invalid"}
_META = {"input_tokens", "elapsed_seconds", "finish_reason", "transport_error", "evidence_sha256"}
_PHASE_KEYS = {
    "protocol_sha256",
    "complete",
    "runtime_final_attested",
    "planned_calls",
    "attempted_calls",
    "attested_calls",
    "unattested_attempt",
    "rows",
}


def _same(left, right):
    # JSON bytes reject Python bool == int and float == int lookalikes.
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _selection_payload(row):
    return {"status": row["status"], "core_id": row["core_id"], "cue_ids": row["cue_ids"]}


def _label_payload(row):
    return {"status": row["status"], "labels": row["labels"]}


def _verify_row(row, spec, item, inventory, selection=None):
    arm = spec["arm"]
    selection_arm = arm == "selection"
    if arm not in ("selection", "kind", "relation"):
        raise ValueError("unknown hierarchy stage")
    outcome_fields = {"status", "core_id", "cue_ids"} if selection_arm else {"status", "labels"}
    if (
        type(row) is not dict
        or set(row) != set(spec) | _META | outcome_fields
        or not _same({key: row[key] for key in spec}, spec)
        or any(
            not wide_auditor._sha(row[key])
            for key in ("request_sha256", "inventory_sha256", "evidence_sha256")
        )
        or type(row["input_tokens"]) is not int
        or not 0 < row["input_tokens"] <= 4096 - runner.base.POLICY.max_tokens
    ):
        raise ValueError("public hierarchy request or row metadata differs")
    if not selection_arm and not wide_auditor._sha(row["selection_sha256"]):
        raise ValueError("public derived selection digest differs")
    elapsed, status, finish, transport = (
        row["elapsed_seconds"],
        row["status"],
        row["finish_reason"],
        row["transport_error"],
    )
    if (
        type(elapsed) not in (int, float)
        or not math.isfinite(elapsed)
        or not 0 <= elapsed <= runner.previous.sparse.MAX_SECONDS
        or type(status) is not str
    ):
        raise ValueError("public hierarchy latency or status differs")
    payload = _selection_payload(row) if selection_arm else _label_payload(row)
    empty = (
        row["core_id"] is None and type(row["cue_ids"]) is list and not row["cue_ids"]
        if selection_arm
        else type(row["labels"]) is dict and not row["labels"]
    )
    if transport is not None:
        if (
            type(transport) is not str
            or transport not in runner.previous.sparse.previous.TRANSPORT_CODES
            or finish != "transport_error"
            or status != f"transport:{transport}"
            or not empty
            or policy.is_fatal_transport(transport)
        ):
            raise ValueError("public hierarchy transport differs")
    elif finish == "length":
        if status != "finish_reason:length" or not empty:
            raise ValueError("public hierarchy length failure differs")
    elif finish != "stop":
        raise ValueError("public hierarchy finish reason differs")
    elif status == "ok":
        normalized = {k: v for k, v in payload.items() if k != "status"}
        args = (item["message"], item["coordinate"], inventory.inventory, inventory.cue_groups)
        raw = runner.base.bytes_json(normalized).decode("utf-8")
        actual = (
            hierarchy.decode_selection(raw, *args)
            if selection_arm
            else hierarchy.decode_labels(arm, raw, *args, selection)
        )
        if actual["status"] != "ok" or not _same(payload, actual):
            raise ValueError("public hierarchy normalized stage result/provenance differs")
    else:
        allowed = (
            _SELECTION_ERRORS if selection_arm else (_LABEL_ERRORS | {f"scope_cue_{arm}_invalid"})
        )
        if status not in allowed or not empty:
            raise ValueError("public hierarchy decode failure differs")


def _verify_phase(phase, protocol_sha, plan, items, inventories, selections=None):
    plan = tuple(plan)
    if (
        type(phase) is not dict
        or set(phase) != _PHASE_KEYS
        or phase["protocol_sha256"] != protocol_sha
        or phase["complete"] is not True
        or phase["unattested_attempt"] is not None
        or any(
            type(phase[k]) is not int or phase[k] != len(plan)
            for k in ("planned_calls", "attempted_calls", "attested_calls")
        )
        or type(phase["rows"]) is not list
        or len(phase["rows"]) != len(plan)
        or phase["runtime_final_attested"] is not bool(plan)
    ):
        raise ValueError("public hierarchy phase identity/completeness differs")
    for row, (spec, messages, fmt) in zip(phase["rows"], plan, strict=True):
        iid = spec["item_id"]
        if runner.base.digest([messages, fmt]) != spec["request_sha256"]:
            raise ValueError("public hierarchy regenerated request digest differs")
        _verify_row(
            row, spec, items[iid], inventories[iid], None if selections is None else selections[iid]
        )
    if len({r["evidence_sha256"] for r in phase["rows"]}) != len(plan):
        raise ValueError("public hierarchy evidence digest duplicated")
    if plan and not policy.is_complete(
        phase["rows"], phase["runtime_final_attested"], planned_slots=len(plan)
    ):
        raise ValueError("public hierarchy completion policy differs")


def _request_spec(item, arm, plan, messages, fmt):
    return {
        "item_id": item["id"],
        "arm": arm,
        "inventory_sha256": runner.base.digest(asdict(plan)),
        "request_sha256": runner.base.digest([messages, fmt]),
    }


def _initial_plan(items, inventories):
    for item in items.values():
        plan = inventories[item["id"]]
        args = (item["message"], item["coordinate"], plan.inventory, plan.cue_groups)
        messages, fmt = hierarchy.build_selection(*args)
        yield _request_spec(item, "selection", plan, messages, fmt), messages, fmt


def _secondary_plan(items, inventories, selection_rows):
    # Independently derive deterministic eligibility and order from the
    # normalized selection records, not from a caller's chosen child rows.
    for index, row in enumerate(selection_rows):
        selection = _selection_payload(row)
        if selection["status"] != "ok" or not selection["cue_ids"]:
            continue
        item = items[row["item_id"]]
        plan = inventories[row["item_id"]]
        args = (item["message"], item["coordinate"], plan.inventory, plan.cue_groups, selection)
        for offset in (0, 1):
            arm = ("kind", "relation")[(index + offset) % 2]
            messages, fmt = hierarchy.build_labels(arm, *args)
            spec = _request_spec(item, arm, plan, messages, fmt) | {
                "selection_sha256": runner.base.digest(row)
            }
            yield spec, messages, fmt


def _verify_public(public):
    # Each check verifies the committed protocol and reconstructs all source
    # inventories, phase requests and downstream eligibility from the frozen data.
    if type(public) is not dict or set(public) != {
        "protocol_sha256",
        "derived_protocol_sha256",
        "model_sha256",
        "previous_result_sha256",
        "complete",
        "attempted_calls",
        "selection",
        "labels",
        "summary",
    }:
        raise ValueError("public hierarchy result fields differ")
    protocol_sha = runner.check()
    items = {item["id"]: item for item in pruning.items()}
    inventories = pruning.inventories(pruning.SELECTED)
    selection, label = public["selection"], public["labels"]
    initial_plan = tuple(_initial_plan(items, inventories))
    if not _same(initial_plan, tuple(runner.selection_plan())):
        raise ValueError("independently regenerated initial plan differs")
    _verify_phase(selection, protocol_sha, initial_plan, items, inventories)
    derived_sha = runner.check_derived(selection)
    secondary_plan = tuple(_secondary_plan(items, inventories, selection["rows"]))
    if not _same(secondary_plan, tuple(runner.derived_plan(selection))):
        raise ValueError("independently regenerated derived plan differs")
    selections = {row["item_id"]: _selection_payload(row) for row in selection["rows"]}
    _verify_phase(label, derived_sha, secondary_plan, items, inventories, selections)
    expected = runner.build_result(selection, label)
    if not _same(public, expected):
        raise ValueError("public hierarchy recomputed result differs")
    return protocol_sha, derived_sha


def audit_selection(selection_path: Path, *, private_dir: Path | None = None) -> dict:
    """Check stage 1 alone before freezing child requests; no truth scoring."""
    selection, digest = wide_auditor._canonical_file(Path(selection_path))
    protocol_sha = runner.check()
    items = {item["id"]: item for item in pruning.items()}
    inventories = pruning.inventories(pruning.SELECTED)
    plan = tuple(_initial_plan(items, inventories))
    if not _same(plan, tuple(runner.selection_plan())):
        raise ValueError("independently regenerated initial plan differs")
    _verify_phase(selection, protocol_sha, plan, items, inventories)
    if private_dir is not None:
        guard_result_path(private_dir, selection_path)
        if not _same(selection, runner.replay_phase("selection", private_dir)):
            raise ValueError("selection private evidence differs")
    eligible = sum(row["status"] == "ok" and bool(row["cue_ids"]) for row in selection["rows"])
    return {
        "protocol_sha256": protocol_sha,
        "selection_result_sha256": digest,
        "actual_attempted_calls": selection["attempted_calls"],
        "derived_calls": 2 * eligible,
        "private_replay_verified": private_dir is not None,
        "status_counts": dict(sorted(Counter(row["status"] for row in selection["rows"]).items())),
        "scope": "selection evidence only, no reference labels or correctness metrics",
    }


def audit(
    result_path: Path, *, selection_dir: Path | None = None, label_dir: Path | None = None
) -> dict:
    public, digest = wide_auditor._canonical_file(Path(result_path))
    protocol_sha, derived_sha = _verify_public(public)
    if label_dir is not None and selection_dir is None:
        raise ValueError("label private replay requires the selection evidence")
    if selection_dir is not None:
        guard_result_path(selection_dir, result_path)
        selection = runner.replay_phase("selection", selection_dir)
        if not _same(selection, public["selection"]):
            raise ValueError("selection private evidence differs")
        if public["labels"]["planned_calls"]:
            if label_dir is None:
                raise ValueError("both private phases must be present for replay")
            guard_result_path(label_dir, result_path)
            label = runner.replay_phase("labels", label_dir, selection)
            if not _same(label, public["labels"]):
                raise ValueError("label private evidence differs")
            # The declared design keeps the same container active across both
            # sessions. Verify the recorded states, not a new runtime probe.
            selection_start = runner.session.historical._read(Path(selection_dir) / "start.json")
            label_start = runner.session.historical._read(Path(label_dir) / "start.json")
            if not _same(selection_start["runtime"], label_start["runtime"]):
                raise ValueError("private hierarchy runtime changed between phases")
        elif label_dir is not None:
            raise ValueError("empty derived phase cannot have private calls")
        else:
            label = public["labels"]
        if not _same(public, runner.build_result(selection, label)):
            raise ValueError("private hierarchy replay summary differs")
    statuses = Counter(
        row["arm"] + ":" + row["status"]
        for phase in (public["selection"], public["labels"])
        for row in phase["rows"]
    )
    return {
        "public_result_sha256": digest,
        "protocol_sha256": protocol_sha,
        "derived_protocol_sha256": derived_sha,
        "private_replay_verified": selection_dir is not None,
        "actual_attempted_calls": public["selection"]["attempted_calls"]
        + public["labels"]["attempted_calls"],
        "status_counts": dict(sorted(statuses.items())),
        "summary_sha256": runner.base.sha(runner.base.bytes_json(public["summary"])),
        "public_evidence_scope": "committed source requests, phase links, normalized outputs and summary; optional private replay checks recorded bytes, not independent model/tokenizer/latency attestation",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--public-result", "--result", type=Path)
    mode.add_argument("--selection-result", type=Path)
    parser.add_argument("--selection-dir", type=Path)
    parser.add_argument("--label-dir", type=Path)
    args = parser.parse_args()
    if args.selection_result is not None:
        if args.label_dir is not None:
            parser.error("selection-only audit cannot have label private evidence")
        report = audit_selection(args.selection_result, private_dir=args.selection_dir)
    else:
        report = audit(
            args.public_result, selection_dir=args.selection_dir, label_dir=args.label_dir
        )
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
