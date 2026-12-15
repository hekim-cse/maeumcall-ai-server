"""Replay EV16 evidence selection and score the four frozen cascade conditions."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import (
    _duration,
    _load,
    _require,
    _same,
    _sha,
)
from experiments.release_schema_constraint.candidate_evidence_fields import parse_response
from experiments.release_schema_constraint.candidate_evidence_runner import (
    ARMS,
    CHECKPOINTS,
    EVIDENCE_STAGES,
    PROTOCOL,
    REVIEWED,
    ROOT,
    SOURCE_FILES,
    _validate_reviewed,
)
from experiments.release_schema_constraint.hierarchy_aggregate import (
    _replay_call,
    _runtime_identity,
)
from experiments.release_schema_constraint.hierarchy_fields import fixed_proposals
from experiments.release_schema_constraint.hierarchy_metrics import (
    _rate,
    generator_entry_count,
    summarize_hierarchy,
)
from experiments.release_schema_constraint.runner import private_write

# Spell out the rotation independently of fixed_schedule.
_CYCLE = (
    ("baseline", "role_only", "certainty_only", "both"),
    ("role_only", "certainty_only", "both", "baseline"),
    ("certainty_only", "both", "baseline", "role_only"),
    ("both", "baseline", "role_only", "certainty_only"),
)
_SPLITS = ("single", "mixed")
_ABSENT = object()


def _block_schedule(block):
    return [
        [arm, case_id]
        for cycle, case_id in zip(_CYCLE, CHECKPOINTS[block * 4 : block * 4 + 4], strict=True)
        for arm in cycle
    ]


def _committed_sources(checkout):
    try:
        return {
            key: _sha(
                subprocess.check_output(
                    ["git", "show", f"{checkout}:{Path(path).as_posix()}"],
                    cwd=ROOT,
                    stderr=subprocess.PIPE,
                )
            )
            for key, path in SOURCE_FILES.items()
        }
    except subprocess.CalledProcessError as exc:
        raise ValueError("Frozen EV16 source checkout or blob unavailable") from exc


def _manifest_identity(manifest, protocol, protocol_sha, block, schedule):
    checkout = manifest.get("checkout")
    _require(
        isinstance(checkout, str)
        and len(checkout) == 40
        and all(c in "0123456789abcdef" for c in checkout),
        "Invalid EV16 checkout ID",
    )
    snapshot = manifest.get("model_snapshot_path")
    _require(
        _same(manifest.get("source_provenance_version"), 2)
        and manifest.get("source_worktree_clean") is True
        and manifest.get("local_verified_snapshot") is True
        and isinstance(snapshot, str)
        and Path(snapshot).is_absolute()
        and isinstance(manifest.get("platform"), str)
        and bool(manifest["platform"]),
        "Incomplete EV16 runtime provenance",
    )
    sources = _committed_sources(checkout)
    for key, path in SOURCE_FILES.items():
        if Path(path).name in {"candidate_evidence_fields.py", "hierarchy_fields.py"}:
            _require(
                _sha((ROOT / path).read_bytes()) == sources[key],
                "Current EV16 parser/projection differs from the frozen checkout",
            )
    per_block = {
        "case_block": block,
        "fixed_cases": list(CHECKPOINTS[block * 4 : block * 4 + 4]),
        "request_schedule": schedule,
    }
    expected = {
        **per_block,
        **sources,
        "protocol_sha256": protocol_sha,
        "reviewed_dataset_sha256": protocol["reviewed_dataset_sha256"],
        "scope": protocol["scope"],
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "weights_sha256": protocol["model_weight_sha256"],
        "model_artifact_sha256": protocol["model_artifact_sha256"],
        "software": protocol["software"],
        "arms": list(ARMS),
        "external_api_calls": 0,
    }
    for key, value in expected.items():
        _require(_same(manifest.get(key), value), f"EV16 manifest differs from fixed input: {key}")
    return {key: value for key, value in manifest.items() if key not in per_block}


def _replay_evidence_call(call, stage, proposals, budget, units):
    if call.get("validator_status") == "provider_error":
        _require("evidence" not in call, "Failed stage cannot contain evidence")
        return _replay_call(call, stage, proposals, budget, provenance_version=2)
    _require(
        call.get("stage") == stage and call.get("fields") == sorted(proposals),
        "Raw stage or subset violates request schedule",
    )
    _require(_duration(call.get("elapsed_seconds")), "Invalid raw stage time")
    _require(
        generator_entry_count(call) == 1 and "generator_entries" in call,
        "Missing or invalid evidence-stage generator entry",
    )
    _require("generation_seconds" in call, "Generator entry is missing measured time")
    measured = [
        call[name] for name in ("generation_seconds", "constraint_setup_seconds") if name in call
    ]
    _require(all(_duration(value) for value in measured), "Invalid generation timing")
    _require(sum(measured) <= call["elapsed_seconds"], "Measured generation exceeds raw stage time")
    for name in ("input_tokens", "output_tokens"):
        if name in call:
            _require(type(call[name]) is int and call[name] >= 0, f"Invalid raw stage {name}")
    if "output_tokens" in call:
        _require(call["output_tokens"] <= budget, "Generation exceeded frozen token budget")
    _require("raw" in call, "Missing raw stage response")
    try:
        decision, evidence = parse_response(call["raw"], proposals, stage, units=units, select=True)
    except (TypeError, ValueError) as exc:
        _require(
            call.get("validator_status") == type(exc).__name__
            and "decision" not in call
            and "evidence" not in call,
            "Raw stage validator mismatch after replay",
        )
        return {}
    _require(
        call.get("validator_status") == "valid"
        and _same(call.get("decision"), decision)
        and _same(call.get("evidence"), evidence)
        and {"input_tokens", "output_tokens"} <= set(call),
        "Raw stage decision or evidence differs from replay",
    )
    return decision


def _replay_row(row, case, block, budget):
    proposals, units = fixed_proposals(case), case["units"]
    expected = {
        "case_id": case["id"],
        "case_block": block,
        "scenario": case["scenario"],
        "operation": f"{case['scenario']}_extraction",
        "conversation_state": case["prior"]["conversation_state"],
        "user_message": case["user_message"],
        "prior_fields": case["prior"]["fields"],
        "proposals": proposals,
        "units": units,
    }
    for key, value in expected.items():
        _require(_same(row.get(key), value), f"Raw case differs from fixed input: {key}")
    _require(_duration(row.get("elapsed_seconds")), "Invalid raw gate request time")
    calls = row.get("calls")
    _require(isinstance(calls, list) and calls, "Missing raw call journal")

    def replay_stage(index, name, subset):
        call = calls[index]
        if name in EVIDENCE_STAGES[row["arm"]]:
            return _replay_evidence_call(call, name, subset, budget, units)
        _require("evidence" not in call, "Binary stage cannot contain evidence")
        return _replay_call(call, name, subset, budget, provenance_version=2)

    fit = dict.fromkeys(proposals)
    fit.update(replay_stage(0, "fit", proposals))
    routed = {key: proposal for key, proposal in proposals.items() if fit[key] == "1"}
    _require(len(calls) == (2 if routed else 1), "Raw call count violates cascade routing")
    certainty = dict.fromkeys(proposals)
    if routed:
        certainty.update(replay_stage(1, "certainty", routed))
    final = {
        key: "R" if fit[key] == "0" else {"1": "A", "0": "H"}.get(certainty[key])
        for key in proposals
    }
    for key, value in {
        "decisions": final,
        "fit_decisions": fit,
        "certainty_decisions": certainty,
        "complete": all(label is not None for label in final.values()),
    }.items():
        _require(_same(row.get(key), value), f"Raw row {key} differs from replay")
    _require(
        sum(call["elapsed_seconds"] for call in calls) <= row["elapsed_seconds"],
        "Raw gate wall time smaller than its serial stage times",
    )


def _selection_stats(pairs):
    pairs = list(pairs)
    planned = len(pairs)
    observed = sum(actual is not _ABSENT for _, actual in pairs)
    correct = sum(gold == actual for gold, actual in pairs)
    return {
        "planned": planned,
        "observed": observed,
        "unobserved": planned - observed,
        "correct": correct,
        "accuracy_all_planned": _rate(correct, planned),
        "accuracy_observed": _rate(correct, observed),
    }


def _evidence_summary(rows, cases):
    selected = EVIDENCE_STAGES[rows[0]["arm"]]
    role, approved, held, routed, misrouted = [], [], [], [], []
    for row in rows:
        case = cases[row["case_id"]]
        by_stage = {c["stage"]: c.get("evidence", {}) for c in row["calls"]}
        for proposal in case["proposals"]:
            key, truth = proposal["field"], proposal["decision"]
            if "fit" in selected:
                expected = proposal["role_unit"]
                role.append(
                    (None if expected is None else str(expected), by_stage["fit"].get(key, _ABSENT))
                )
            if "certainty" not in selected:
                continue
            actual = by_stage.get("certainty", {}).get(key, _ABSENT)
            passed_fit = row["fit_decisions"][key] == "1"
            if truth == "R":
                if passed_fit:
                    misrouted.append(actual)
                continue
            expected = proposal["commitment_unit"]
            pair = (None if expected is None else str(expected), actual)
            (approved if truth == "A" else held).append(pair)
            if passed_fit:
                routed.append(pair)
    return {
        "role": {
            "all": _selection_stats(role),
            "positive_span": _selection_stats(pair for pair in role if pair[0] is not None),
            "null_role": _selection_stats(pair for pair in role if pair[0] is None),
        }
        if "fit" in selected
        else None,
        "commitment": {
            "all_gold_fit": _selection_stats(approved + held),
            "routed_gold_fit": _selection_stats(routed),
            "positive_span": _selection_stats(approved),
            "null_commitment": _selection_stats(held),
            "misrouted_R": {
                "routed": len(misrouted),
                "observed": sum(actual is not _ABSENT for actual in misrouted),
                "selected_non_null": sum(isinstance(actual, str) for actual in misrouted),
                "selected_null": sum(actual is None for actual in misrouted),
                "unobserved": sum(actual is _ABSENT for actual in misrouted),
            },
        }
        if "certainty" in selected
        else None,
    }


def _split(case):
    return "mixed" if len(case["proposals"]) > 1 else "single"


def _summary(rows, cases):
    cases = {row["case_id"]: cases[row["case_id"]] for row in rows}
    gold = {
        case_id: {
            **case,
            "contrast_group": f"{case['scenario']}-{'mixed' if _split(case) == 'mixed' else 'paired'}",
            "proposals": [
                {
                    **proposal,
                    "fit": proposal["decision"] != "R",
                    "certainty": None
                    if proposal["decision"] == "R"
                    else proposal["decision"] == "A",
                }
                for proposal in case["proposals"]
            ],
        }
        for case_id, case in cases.items()
    }
    summary = summarize_hierarchy([{**row, "arm": "binary_cascade"} for row in rows], gold)
    summary["arm"] = rows[0]["arm"]
    summary["evidence"] = _evidence_summary(rows, cases)
    return summary


def aggregate(blocks_root):
    """Verify each persisted request and retain all planned outcomes by split."""
    protocol_bytes, review_bytes = PROTOCOL.read_bytes(), REVIEWED.read_bytes()
    protocol, review = _load(protocol_bytes), _load(review_bytes)
    protocol_sha, review_sha = _sha(protocol_bytes), _sha(review_bytes)
    _require(
        _same(protocol["version"], 1)
        and protocol["reviewed_dataset_sha256"] == review_sha
        and protocol["arms"] == list(ARMS)
        and protocol["checkpoints"] == list(CHECKPOINTS)
        and _same(protocol["block_size"], 4)
        and _same(protocol["block_count"], 4),
        "EV16 protocol or dataset identity mismatch",
    )
    cases = {case["id"]: case for case in _validate_reviewed(review, protocol)}
    for split in _SPLITS:
        _require(
            Counter(
                p["decision"] for c in cases.values() if _split(c) == split for p in c["proposals"]
            )
            == {"A": 4, "R": 4, "H": 4},
            "EV16 split must retain balanced planned gold labels",
        )
    root = Path(blocks_root)
    _require(
        {path.name for path in root.glob("block-*") if path.is_dir()}
        == {f"block-{i}" for i in range(4)},
        "Missing or extra EV16 block directories",
    )
    all_rows, blocks, schedule = [], [], []
    common_manifest = common_runtime = None
    raw_combined = hashlib.sha256()
    for block in range(4):
        path = root / f"block-{block}"
        manifest_bytes, runtime_bytes, raw_bytes, result_bytes = (
            (path / name).read_bytes()
            for name in ("manifest.json", "runtime.json", "raw.jsonl", "result.json")
        )
        manifest, runtime, receipt = map(_load, (manifest_bytes, runtime_bytes, result_bytes))
        hashes = {
            "manifest_sha256": _sha(manifest_bytes),
            "runtime_sha256": _sha(runtime_bytes),
            "raw_sha256": _sha(raw_bytes),
        }
        _require(all(receipt.get(k) == v for k, v in hashes.items()), "EV16 receipt hash mismatch")
        expected = _block_schedule(block)
        identity = _manifest_identity(manifest, protocol, protocol_sha, block, expected)
        runtime_identity = _runtime_identity(runtime, protocol)
        if block == 0:
            common_manifest, common_runtime = identity, runtime_identity
        _require(_same(identity, common_manifest), "EV16 block manifest drift")
        _require(_same(runtime_identity, common_runtime), "EV16 block runtime drift")
        _require(raw_bytes.endswith(b"\n"), "Incomplete EV16 raw journal")
        rows = [_load(line) for line in raw_bytes.splitlines()]
        _require(
            [[row["arm"], row["case_id"]] for row in rows] == expected,
            "EV16 raw schedule mismatch",
        )
        for row in rows:
            _replay_row(row, cases[row["case_id"]], block, protocol["max_new_tokens"])
        calls = [call for row in rows for call in row["calls"]]
        _require(
            receipt.get("completed") is True
            and _same(receipt.get("requests"), len(rows))
            and _same(receipt.get("calls"), len(calls))
            and _same(receipt.get("stage_attempts"), len(calls))
            and _same(
                receipt.get("generator_entries"), sum(call["generator_entries"] for call in calls)
            )
            and _same(receipt.get("external_api_calls"), 0),
            "Invalid EV16 block completion receipt",
        )
        raw_combined.update(raw_bytes)
        all_rows.extend(rows)
        schedule.extend(expected)
        blocks.append({"case_block": block, **hashes, "result_sha256": _sha(result_bytes)})

    arms = {}
    for arm in ARMS:
        rows = [row for row in all_rows if row["arm"] == arm]
        arms[arm] = _summary(rows, cases)
        arms[arm]["splits"] = {
            split: _summary([row for row in rows if _split(cases[row["case_id"]]) == split], cases)
            for split in _SPLITS
        }
    return {
        "scope": protocol["scope"],
        "protocol_sha256": protocol_sha,
        "reviewed_dataset_sha256": review_sha,
        "common_manifest": common_manifest,
        "common_runtime": common_runtime,
        "raw_concatenated_sha256": raw_combined.hexdigest(),
        "aggregate_source_sha256": _sha(Path(__file__).read_bytes()),
        "scorer_source_sha256": _sha(Path(__file__).with_name("hierarchy_metrics.py").read_bytes()),
        "blocks": blocks,
        "request_schedule": schedule,
        "requests": len(all_rows),
        "stage_attempts": sum(arm["calls"]["stage_attempts"] for arm in arms.values()),
        "generator_entries": sum(arm["calls"]["generator_entries"] for arm in arms.values()),
        "external_api_calls": 0,
        "arms": arms,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    _require(
        not output.is_relative_to(ROOT) and not output.exists(),
        "Use new private output outside repository",
    )
    private_write(output, aggregate(args.blocks_root))


if __name__ == "__main__":
    main()
