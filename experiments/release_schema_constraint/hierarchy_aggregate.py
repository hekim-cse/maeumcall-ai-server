"""Replay and aggregate all four private HB16 gate-only blocks without inference."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import (
    _duration,
    _is_sha,
    _load,
    _require,
    _same,
    _sha,
)
from experiments.release_schema_constraint.hierarchy_fields import (
    fixed_proposals,
    parse_hierarchy_decisions,
)
from experiments.release_schema_constraint.hierarchy_metrics import (
    ARMS,
    _gold_proposals,
    generator_entry_count,
    summarize_hierarchy,
)
from experiments.release_schema_constraint.hierarchy_runner import (
    CHECKPOINTS,
    PROTOCOL,
    REVIEWED,
    ROOT,
    SEED,
    _validate_seed,
    fixed_schedule,
)
from experiments.release_schema_constraint.runner import private_write

SOURCE_FILES = {
    "runner_source_sha256": "experiments/release_schema_constraint/hierarchy_runner.py",
    "hierarchy_fields.py_sha256": "experiments/release_schema_constraint/hierarchy_fields.py",
    "alphabet_source_sha256": "experiments/release_schema_constraint/alphabet.py",
    "provider_source_sha256": "llm/huggingface_provider.py",
    "config_source_sha256": "core/config.py",
}
_RUNTIME_TIMING = {"ready_seconds", "tokenizer_constraint_setup_seconds"}


def _source_hashes(checkout):
    """Hash committed blobs at the recorded checkout, never a moving worktree."""
    try:
        return {
            key: _sha(
                subprocess.check_output(
                    ["git", "show", f"{checkout}:{path}"], cwd=ROOT, stderr=subprocess.PIPE
                )
            )
            for key, path in SOURCE_FILES.items()
        }
    except subprocess.CalledProcessError as exc:
        raise ValueError("Frozen source checkout or blob unavailable") from exc


def _manifest_identity(manifest, protocol, protocol_sha, block, expected):
    checkout = manifest.get("checkout")
    _require(
        isinstance(checkout, str)
        and len(checkout) == 40
        and all(c in "0123456789abcdef" for c in checkout),
        "Invalid checkout ID",
    )
    provenance_version = manifest.get("source_provenance_version", 1)
    _require(
        type(provenance_version) is int and provenance_version in (1, 2),
        "Unknown provenance version",
    )
    if provenance_version == 2:
        _require(manifest.get("source_worktree_clean") is True, "Missing clean-worktree provenance")
        _require(
            manifest.get("local_verified_snapshot") is True
            and isinstance(manifest.get("model_snapshot_path"), str)
            and Path(manifest["model_snapshot_path"]).is_absolute(),
            "Missing locally verified model snapshot provenance",
        )
    sources = _source_hashes(checkout)
    # Replaying historical JSON with a different parser/field projection would
    # silently change its contract. The runner itself is not executed here.
    _require(
        _sha((ROOT / SOURCE_FILES["hierarchy_fields.py_sha256"]).read_bytes())
        == sources["hierarchy_fields.py_sha256"],
        "Current parser/projection differs from frozen source checkout",
    )
    frozen = {
        "protocol_sha256": protocol_sha,
        "reviewed_dataset_sha256": protocol["reviewed_dataset_sha256"],
        "source_journal_sha256": protocol["source_journal_sha256"],
        "scope": protocol["scope"],
        "model_name": protocol["model_name"],
        "model_revision": protocol["model_revision"],
        "weights_sha256": protocol["model_weight_sha256"],
        "model_artifact_sha256": protocol["model_artifact_sha256"],
        "software": protocol["software"],
        "arms": list(ARMS),
        "external_api_calls": 0,
        "case_block": block,
        "fixed_cases": list(CHECKPOINTS[block * 4 : (block + 1) * 4]),
        "request_schedule": expected,
        **sources,
    }
    for key, value in frozen.items():
        _require(_same(manifest.get(key), value), f"Manifest differs from frozen input: {key}")
    _require(
        isinstance(manifest.get("platform"), str) and bool(manifest["platform"]),
        "Missing manifest platform",
    )
    return {
        k: v
        for k, v in manifest.items()
        if k not in {"case_block", "fixed_cases", "request_schedule"}
    }


def _runtime_identity(runtime, protocol):
    _require(
        set(runtime)
        >= {
            *_RUNTIME_TIMING,
            "device",
            "dtype",
            "torch_cpu_threads",
            "chat_template_sha256",
            "generation_budget",
            "warmup_on_startup",
        },
        "Incomplete runtime metadata",
    )
    _require(
        all(_duration(runtime[key]) for key in _RUNTIME_TIMING)
        and all(isinstance(runtime[key], str) and runtime[key] for key in ("device", "dtype"))
        and type(runtime["torch_cpu_threads"]) is int
        and runtime["torch_cpu_threads"] > 0
        and _is_sha(runtime["chat_template_sha256"])
        and _same(runtime["generation_budget"], protocol["max_new_tokens"])
        and runtime["warmup_on_startup"] is True,
        "Invalid or unpinned runtime metadata",
    )
    for key, value in protocol.get("runtime", {}).items():
        _require(_same(runtime.get(key), value), f"Runtime differs from protocol: {key}")
    return {key: value for key, value in runtime.items() if key not in _RUNTIME_TIMING}


def _replay_call(call, stage, proposals, budget, *, provenance_version=1):
    _require(
        call.get("stage") == stage and call.get("fields") == sorted(proposals),
        "Raw stage or subset violates request schedule",
    )
    _require(_duration(call.get("elapsed_seconds")), "Invalid raw stage time")
    for name in ("generation_seconds", "constraint_setup_seconds"):
        if name in call:
            _require(_duration(call[name]), f"Invalid raw stage {name}")
    _require(
        sum(call.get(name, 0) for name in ("generation_seconds", "constraint_setup_seconds"))
        <= call["elapsed_seconds"],
        "Measured generation and constraint setup exceed raw stage time",
    )
    if provenance_version == 2:
        _require("generator_entries" in call, "Missing explicit generator entry count")
    entries = generator_entry_count(call)
    _require(entries is None or entries <= 1, "Unexpected repeated generator entry")
    if provenance_version == 2 and entries == 1:
        _require("generation_seconds" in call, "Generator entry is missing measured time")
    if "generation_seconds" in call or "output_tokens" in call:
        _require(entries == 1, "Generated timing or tokens without generator entry")
    for name in ("input_tokens", "output_tokens"):
        if name in call:
            _require(type(call[name]) is int and call[name] >= 0, f"Invalid raw stage {name}")
    if "output_tokens" in call:
        _require(call["output_tokens"] <= budget, "Generation exceeded frozen token budget")
    if call.get("validator_status") == "provider_error":
        _require(
            "raw" not in call
            and "decision" not in call
            and isinstance(call.get("provider_error_type"), str)
            and call.get("provider_error_kind")
            in {"mps_oom", "memory_allocation", "mps_backend", "other"},
            "Invalid provider error observation",
        )
        return {}
    _require("raw" in call, "Missing raw stage response")
    try:
        parsed = parse_hierarchy_decisions(call["raw"], proposals, stage)
    except (TypeError, ValueError) as exc:
        _require(
            call.get("validator_status") == type(exc).__name__ and "decision" not in call,
            "Raw stage validator mismatch after replay",
        )
        return {}
    _require(
        call.get("validator_status") == "valid"
        and _same(call.get("decision"), parsed)
        and {"input_tokens", "output_tokens", "generation_seconds"} <= set(call),
        "Raw stage decision or measured generation differs from replay",
    )
    return parsed


def _replay_row(row, case, block, budget, *, provenance_version=1):
    proposals = fixed_proposals(case)
    expected = {
        "case_id": case["id"],
        "case_block": block,
        "scenario": case["scenario"],
        "operation": f"{case['scenario']}_extraction",
        "conversation_state": case["prior"]["conversation_state"],
        "user_message": case["user_message"],
        "prior_fields": case["prior"]["fields"],
        "proposals": proposals,
    }
    for key, value in expected.items():
        _require(_same(row.get(key), value), f"Raw case differs from fixed input: {key}")
    _require(_duration(row.get("elapsed_seconds")), "Invalid raw gate request time")
    calls = row["calls"]
    _require(isinstance(calls, list), "Missing raw call journal")
    call_index = 0

    def stage(name, subset):
        nonlocal call_index
        _require(call_index < len(calls), "Missing scheduled raw call")
        outcome = _replay_call(
            calls[call_index], name, subset, budget, provenance_version=provenance_version
        )
        call_index += 1
        return outcome

    final = dict.fromkeys(proposals)
    fit = dict.fromkeys(proposals)
    cert = dict.fromkeys(proposals)
    arm = row["arm"]
    if arm == "flat_batch":
        final.update(stage("flat", proposals))
    elif arm == "flat_single":
        for key in sorted(proposals):
            final.update(stage("flat", {key: proposals[key]}))
    else:
        fit.update(stage("fit", proposals))
        subset = (
            proposals
            if arm == "binary_independent"
            else {key: proposals[key] for key in proposals if fit[key] == "1"}
        )
        if subset:
            cert.update(stage("certainty", subset))
        for key in proposals:
            if fit[key] == "0":
                final[key] = "R"
            elif fit[key] == "1" and cert[key] is not None:
                final[key] = "A" if cert[key] == "1" else "H"
    _require(call_index == len(calls), "Extra unscheduled raw call")
    for key, value in {
        "decisions": final,
        "fit_decisions": fit,
        "certainty_decisions": cert,
        "complete": all(value is not None for value in final.values()),
    }.items():
        _require(_same(row.get(key), value), f"Raw row {key} differs from replay")
    _require(
        sum(call["elapsed_seconds"] for call in calls) <= row["elapsed_seconds"],
        "Raw gate wall time smaller than its serial stage times",
    )


def aggregate(blocks_root):
    """Validate immutable receipts and replay decisions against the frozen reviewed dataset."""
    protocol_bytes, review_bytes = PROTOCOL.read_bytes(), REVIEWED.read_bytes()
    protocol, review = _load(protocol_bytes), _load(review_bytes)
    protocol_sha = _sha(protocol_bytes)
    _require(
        protocol["version"] == 1
        and protocol["reviewed_dataset_sha256"] == _sha(review_bytes)
        and review["approval"]["status"] == "user_adopted_all_16",
        "Protocol or reviewed dataset not approved and frozen",
    )
    cases = review["cases"]
    seed_bytes = SEED.read_bytes()
    _require(_sha(seed_bytes) == protocol["source_journal_sha256"], "Frozen seed hash mismatch")
    _validate_seed(_load(seed_bytes), cases, protocol["reviewed_dataset_sha256"])
    _require(all(case["approval_status"] == "user_adopted" for case in cases), "Unadopted case")
    labels = Counter(p["decision"] for case in cases for p in _gold_proposals(case).values())
    _require(labels == {"A": 8, "R": 8, "H": 8}, "Unexpected frozen truth distribution")
    blocks_root = Path(blocks_root)
    _require(
        {p.name for p in blocks_root.glob("block-*") if p.is_dir()}
        == {f"block-{i}" for i in range(4)},
        "Missing or extra block directories",
    )
    all_rows, schedule, blocks = [], [], []
    common_manifest = common_runtime = None
    raw_combined = hashlib.sha256()
    for block in range(4):
        expected_pairs = fixed_schedule(cases, protocol, block)
        expected = [[arm, case["id"]] for arm, case in expected_pairs]
        directory = blocks_root / f"block-{block}"
        manifest_bytes, runtime_bytes, raw_bytes, result_bytes = (
            (directory / name).read_bytes()
            for name in ("manifest.json", "runtime.json", "raw.jsonl", "result.json")
        )
        manifest, runtime, result = map(_load, (manifest_bytes, runtime_bytes, result_bytes))
        hashes = {
            "manifest_sha256": _sha(manifest_bytes),
            "runtime_sha256": _sha(runtime_bytes),
            "raw_sha256": _sha(raw_bytes),
        }
        _require(
            all(result.get(k) == v for k, v in hashes.items()), "Block result link hash mismatch"
        )
        identity = _manifest_identity(manifest, protocol, protocol_sha, block, expected)
        runtime_identity = _runtime_identity(runtime, protocol)
        if block == 0:
            common_manifest, common_runtime = identity, runtime_identity
        _require(_same(identity, common_manifest), "Block manifest drift")
        _require(_same(runtime_identity, common_runtime), "Block runtime drift")
        _require(raw_bytes.endswith(b"\n"), "Incomplete raw journal")
        rows = [_load(line) for line in raw_bytes.splitlines()]
        _require(
            [[row["arm"], row["case_id"]] for row in rows] == expected, "Raw schedule mismatch"
        )
        provenance_version = manifest.get("source_provenance_version", 1)
        for row, (_, case) in zip(rows, expected_pairs, strict=True):
            _replay_row(
                row, case, block, protocol["max_new_tokens"], provenance_version=provenance_version
            )
        _require(
            result.get("completed") is True
            and _same(result.get("requests"), len(rows))
            and _same(result.get("calls"), sum(len(r["calls"]) for r in rows))
            and _same(result.get("external_api_calls"), 0),
            "Invalid block completion receipt",
        )
        if provenance_version == 2:
            _require(
                _same(result.get("stage_attempts"), sum(len(r["calls"]) for r in rows))
                and _same(
                    result.get("generator_entries"),
                    sum(c["generator_entries"] for r in rows for c in r["calls"]),
                ),
                "Invalid stage/generator completion receipt",
            )
        raw_combined.update(raw_bytes)
        all_rows.extend(rows)
        schedule.extend(expected)
        blocks.append(
            {
                "case_block": block,
                **hashes,
                "result_sha256": _sha(result_bytes),
                "manifest": manifest,
                "runtime": runtime,
            }
        )
    _require(len(all_rows) == 64, "Incomplete HB16 full experiment")
    generator_counts = [generator_entry_count(c) for row in all_rows for c in row["calls"]]
    known_generators = [count for count in generator_counts if count is not None]
    return {
        "scope": protocol["scope"],
        "protocol_sha256": protocol_sha,
        "reviewed_dataset_sha256": _sha(review_bytes),
        "source_journal_sha256": _sha(seed_bytes),
        "common_manifest": common_manifest,
        "common_runtime": common_runtime,
        "raw_concatenated_sha256": raw_combined.hexdigest(),
        "scorer_source_sha256": _sha(Path(__file__).with_name("hierarchy_metrics.py").read_bytes()),
        "aggregate_source_sha256": _sha(Path(__file__).read_bytes()),
        "blocks": blocks,
        "request_schedule": schedule,
        "requests": len(all_rows),
        "calls": len(generator_counts),  # Historical alias for stage attempts.
        "stage_attempts": len(generator_counts),
        "generator_entries_known": sum(known_generators),
        "generator_entries": sum(known_generators)
        if len(known_generators) == len(generator_counts)
        else None,
        "generator_count_unknown_stage_attempts": len(generator_counts) - len(known_generators),
        "external_api_calls": 0,
        "arms": {
            arm: summarize_hierarchy([row for row in all_rows if row["arm"] == arm], review)
            for arm in ARMS
        },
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
