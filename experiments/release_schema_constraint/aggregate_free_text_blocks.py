"""Verify and aggregate the four frozen FT V2 blocks without rerunning any request."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from experiments.release_schema_constraint.candidate_metrics import score, summarize
from experiments.release_schema_constraint.free_text_metrics import summarize_free_text
from experiments.release_schema_constraint.runner import (
    FREE_TEXT_ARMS,
    ROOT,
    private_write,
    scheduled_requests,
)
from experiments.release_schema_constraint.semantic_gate_metrics import summarize_gates

PROTOCOL = Path(__file__).with_name("protocol_reservation_free_text_v2.json")
REVIEW = ROOT / "evals/release_dialogue/reservation_free_text_reviewed.v1.json"
SEED = ROOT / "evals/release_dialogue/reservation_free_text_seed.v1.json"
CHECKPOINTS = [[f"FT{i:02d}", 2] for i in range(1, 21)]
BLOCK_COUNT = 4
BLOCK_SIZE = 5
SOURCE_MODULES = (
    "candidate_ids.py",
    "candidate_metrics.py",
    "reservation_grounding.py",
    "reservation_candidate_schema.py",
    "semantic_gates.py",
    "semantic_gate_metrics.py",
    "free_text_grounding.py",
    "free_text_metrics.py",
)
SCORER_MODULES = (
    "candidate_metrics.py",
    "semantic_gate_metrics.py",
    "free_text_metrics.py",
)


@dataclass(frozen=True)
class BlockCohort:
    """Pinned inputs and scorer set for a sequential isolated-block experiment."""

    protocol: Path
    review: Path
    seed: Path
    version: int
    arms: tuple[str, ...]
    checkpoints: list[list]
    block_count: int
    block_size: int
    approval_status: str
    source_modules: tuple[str, ...]
    scorer_modules: tuple[str, ...]
    arm_summary: Callable
    extra_manifest_hashes: tuple[str, ...] = ()
    model_artifact_hashes: bool = False


def _ft_cohort():
    # Read constants at call time so fixture tests can substitute private paths.
    return BlockCohort(
        PROTOCOL,
        REVIEW,
        SEED,
        2,
        FREE_TEXT_ARMS,
        CHECKPOINTS,
        BLOCK_COUNT,
        BLOCK_SIZE,
        "user_adopted_all_20",
        SOURCE_MODULES,
        SCORER_MODULES,
        _arm_summary,
    )


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _load(data):
    return json.loads(data, object_pairs_hook=_unique_object)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _same(left, right):
    # Round-trip through JSON normalizes Counter integer keys to the on-disk keys,
    # while preserving bool vs number and exact string values.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _duration(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def _is_sha(value):
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _arm_summary(rows, gold):
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    return {
        "requests": len(rows),
        "http_status": {
            str(key): value for key, value in Counter(row["http_status"] for row in rows).items()
        },
        "exact_checkpoints": sum(row["score"]["exact"] for row in rows),
        "state_matches": sum(row["score"]["state_match"] for row in rows),
        "fields_correct": sum(sum(row["score"]["field_checks"].values()) for row in rows),
        "fields_total": sum(len(row["score"]["field_checks"]) for row in rows),
        "attempts": len(attempts),
        "input_tokens": sum(a.get("input_tokens", 0) for a in attempts),
        "output_tokens": sum(a.get("output_tokens", 0) for a in attempts),
        "generation_seconds": sum(a.get("generation_seconds", 0) for a in attempts),
        "request_seconds": sum(row["elapsed_seconds"] for row in rows),
        "cases": [
            {
                "id": row["case_id"],
                "turn": row["turn"],
                "status": row["http_status"],
                "exact": row["score"]["exact"],
                "elapsed_seconds": row["elapsed_seconds"],
                "validator_statuses": [
                    a.get("validator_status", "unverified") for a in row["attempts"]
                ],
            }
            for row in rows
        ],
        "candidate_metrics": summarize(rows, gold),
        "semantic_gates": summarize_gates(rows, gold),
        "free_text": summarize_free_text(rows, gold),
    }


def _arm_summaries(rows, arms, gold, *, arm_summary=_arm_summary):
    return {arm: arm_summary([row for row in rows if row["arm"] == arm], gold) for arm in arms}


def _manifest_identity(manifest, protocol, protocol_sha, block, schedule, cohort):
    _require(
        type(manifest["case_block"]) is int and manifest["case_block"] == block,
        "Wrong case_block manifest ID",
    )
    _require(manifest["protocol_sha256"] == protocol_sha, "Protocol hash mismatch")
    _require(
        manifest["fixed_cases"]
        == cohort.checkpoints[block * cohort.block_size : (block + 1) * cohort.block_size],
        "Pinned case block mismatch",
    )
    _require(manifest["request_schedule"] == schedule, "Manifest block schedule mismatch")
    _require(manifest["arms"] == protocol["arms"], "Manifest arms mismatch")
    _require(manifest["scope"] == protocol["scope"], "Manifest scope mismatch")
    _require(
        manifest["weights_sha256"] == protocol["model_weight_sha256"], "Manifest weights mismatch"
    )
    _require(manifest["model_revision"] == protocol["model_revision"], "Model revision mismatch")
    _require(
        type(manifest["external_api_calls"]) is int and manifest["external_api_calls"] == 0,
        "External API calls not zero",
    )
    _require(
        isinstance(manifest["checkout"], str)
        and len(manifest["checkout"]) == 40
        and all(c in "0123456789abcdef" for c in manifest["checkout"]),
        "Invalid checkout ID",
    )
    for key in (
        "schema_source_sha256",
        "alphabet_source_sha256",
        "runner_source_sha256",
        *(name + "_sha256" for name in cohort.source_modules),
        *cohort.extra_manifest_hashes,
    ):
        _require(_is_sha(manifest[key]), f"Missing or malformed manifest hash: {key}")
    if cohort.model_artifact_hashes:
        artifacts = manifest["model_artifact_sha256"]
        _require(
            isinstance(artifacts, dict)
            and set(artifacts)
            == {
                "config.json",
                "generation_config.json",
                "special_tokens_map.json",
                "tokenizer_config.json",
                "tokenizer.json",
            }
            and all(_is_sha(value) for value in artifacts.values())
            and artifacts == protocol["model_artifact_sha256"],
            "Missing, malformed or mismatched pinned model artifact hashes",
        )
    for name in cohort.scorer_modules:
        _require(
            manifest[name + "_sha256"] == _sha(Path(__file__).with_name(name).read_bytes()),
            f"Current scorer source differs: {name}",
        )
    software = manifest["software"]
    _require(
        all(
            isinstance(software[key], str) and software[key]
            for key in (
                "torch",
                "transformers",
                "lm-format-enforcer",
                "interegular",
                "fastapi",
                "kiwipiepy",
                "kiwipiepy_model",
            )
        ),
        "Missing package versions",
    )
    _require(
        software["kiwipiepy"] == protocol["kiwi_version"]
        and software["kiwipiepy_model"] == protocol["kiwi_model_version"],
        "Kiwi package pin mismatch",
    )
    _require(software["lm-format-enforcer"] == "0.11.3", "LMFE package pin mismatch")
    return {
        key: value
        for key, value in manifest.items()
        if key not in {"case_block", "fixed_cases", "request_schedule"}
    }


def _runtime_identity(runtime, protocol):
    _require(_duration(runtime["kiwi_warmup_seconds"]), "Invalid Kiwi warmup duration")
    _require(_is_sha(runtime["chat_template_sha256"]), "Missing chat-template hash")
    _require(
        runtime["generation_budget"] == protocol["max_new_tokens"],
        "Runtime generation budget mismatch",
    )
    _require(runtime["warmup_on_startup"] is True, "Runtime warmup not enabled")
    _require(
        type(runtime["torch_cpu_threads"]) is int and runtime["torch_cpu_threads"] > 0,
        "Invalid CPU thread count",
    )
    _require(
        all(isinstance(runtime[key], str) and runtime[key] for key in ("device", "dtype")),
        "Missing runtime device/dtype",
    )
    return {key: value for key, value in runtime.items() if key != "kiwi_warmup_seconds"}


def aggregate(blocks_root: Path, *, cohort: BlockCohort | None = None):
    """Return a new summary only after all frozen inputs and full blocks verify."""
    cohort = cohort if cohort is not None else _ft_cohort()
    protocol_bytes, review_bytes, seed_bytes = (
        p.read_bytes() for p in (cohort.protocol, cohort.review, cohort.seed)
    )
    protocol = _load(protocol_bytes)
    protocol_sha = _sha(protocol_bytes)
    _require(
        protocol["version"] == cohort.version
        and protocol["arms"] == list(cohort.arms)
        and protocol["checkpoints"] == cohort.checkpoints
        and protocol["block_count"] == cohort.block_count
        and protocol["block_size"] == cohort.block_size,
        "Unexpected frozen block protocol",
    )
    _require(_sha(review_bytes) == protocol["reviewed_dataset_sha256"], "Reviewed hash mismatch")
    _require(_sha(seed_bytes) == protocol["source_journal_sha256"], "Seed hash mismatch")
    reviewed, seed = _load(review_bytes), _load(seed_bytes)
    _require(seed["dataset_sha256"] == _sha(review_bytes), "Seed review hash mismatch")
    _require(
        reviewed["approval"]["status"] == cohort.approval_status
        and all(row["approval_status"] == "user_adopted" for row in reviewed["cases"])
        and [row["id"] for row in reviewed["cases"]] == [row[0] for row in cohort.checkpoints],
        "Cohort approval or identity mismatch",
    )
    frozen = seed["requests"]
    _require(
        [[row["case_id"], row["turn"]] for row in frozen] == cohort.checkpoints
        and all(row["seed"]["http_status"] == 200 for row in frozen),
        "Seed schedule mismatch",
    )
    gold = {row["id"]: row for row in reviewed["cases"]}
    seed_requests = {row["case_id"]: row["request"] for row in frozen}
    schedule = [
        [arm, row["case_id"], row["turn"]]
        for arm, row in scheduled_requests(protocol["arms"], frozen, counterbalanced=True)
    ]
    _require(
        {entry.name for entry in blocks_root.glob("block-*") if entry.is_dir()}
        == {f"block-{i}" for i in range(cohort.block_count)},
        "Missing or extra block directories",
    )
    observations, blocks = [], []
    common_manifest = common_runtime = None
    combined_raw = hashlib.sha256()
    for block in range(cohort.block_count):
        directory = blocks_root / f"block-{block}"
        manifest_bytes, raw_bytes, result_bytes, runtime_bytes = (
            (directory / name).read_bytes()
            for name in ("manifest.json", "raw.jsonl", "result.json", "runtime.json")
        )
        manifest, result, runtime = map(_load, (manifest_bytes, result_bytes, runtime_bytes))
        hashes = {
            "manifest_sha256": _sha(manifest_bytes),
            "raw_sha256": _sha(raw_bytes),
            "runtime_sha256": _sha(runtime_bytes),
        }
        _require(
            all(result[key] == value for key, value in hashes.items()),
            f"Block {block}: result link hash mismatch",
        )
        _require(
            result["external_api_calls"] == 0
            and result["scope"] == protocol["scope"]
            and result["local_cost"] == "unmeasured",
            f"Block {block}: result metadata mismatch",
        )
        if "case_block" in result:
            _require(result["case_block"] == block, f"Block {block}: result ID mismatch")
        _require(
            _duration(result["tokenizer_constraint_cache_setup_seconds"]),
            f"Block {block}: invalid cache setup duration",
        )
        width = cohort.block_size * len(cohort.arms)
        expected = schedule[block * width : (block + 1) * width]
        manifest_identity = _manifest_identity(
            manifest, protocol, protocol_sha, block, expected, cohort
        )
        runtime_identity = _runtime_identity(runtime, protocol)
        if block == 0:
            common_manifest, common_runtime = manifest_identity, runtime_identity
        _require(_same(common_manifest, manifest_identity), f"Block {block}: manifest drift")
        _require(_same(common_runtime, runtime_identity), f"Block {block}: runtime drift")
        _require(raw_bytes.endswith(b"\n"), f"Block {block}: incomplete raw journal")
        rows = [_load(line) for line in raw_bytes.splitlines()]
        _require(
            [[row["arm"], row["case_id"], row["turn"]] for row in rows] == expected,
            f"Block {block}: raw schedule mismatch, missing, extra or duplicate rows",
        )
        for row in rows:
            case_id = row["case_id"]
            _require(
                type(row["turn"]) is int
                and type(row["http_status"]) is int
                and 100 <= row["http_status"] <= 599
                and _duration(row["elapsed_seconds"]),
                f"Block {block}: invalid raw observation metadata",
            )
            _require(
                row["user_message"] == seed_requests[case_id]["userMessage"]
                and _same(row["scenario_state"], seed_requests[case_id]["scenarioState"]),
                f"Block {block}: raw prior or utterance mismatch",
            )
            _require(
                "score_error" not in row and "candidate_rows" in row,
                f"Block {block}: incomplete candidate scoring",
            )
            _require(
                _same(row["score"], score(row, gold[case_id])),
                f"Block {block}: raw score differs from recomputation",
            )
        _require(
            _same(
                result["arms"],
                _arm_summaries(rows, protocol["arms"], gold, arm_summary=cohort.arm_summary),
            ),
            f"Block {block}: result arms differ from recomputation",
        )
        observations.extend(rows)
        combined_raw.update(raw_bytes)
        blocks.append(
            {
                "case_block": block,
                **hashes,
                "result_sha256": _sha(result_bytes),
                "manifest": manifest,
                "runtime": runtime,
                "tokenizer_constraint_cache_setup_seconds": result[
                    "tokenizer_constraint_cache_setup_seconds"
                ],
            }
        )
    return {
        "protocol_sha256": protocol_sha,
        "reviewed_dataset_sha256": _sha(review_bytes),
        "source_journal_sha256": _sha(seed_bytes),
        "scope": protocol["scope"],
        "external_api_calls": 0,
        "local_cost": "unmeasured",
        "raw_concatenated_sha256": combined_raw.hexdigest(),
        "request_schedule": schedule,
        "common_manifest": common_manifest,
        "common_runtime": common_runtime,
        "blocks": blocks,
        "arms": _arm_summaries(
            observations, protocol["arms"], gold, arm_summary=cohort.arm_summary
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    blocks_root = args.blocks_root.resolve()
    if output.is_relative_to(ROOT) or output.exists() or blocks_root.is_relative_to(ROOT):
        raise ValueError("Use existing private block directories and a new private output file")
    private_write(output, aggregate(blocks_root))


if __name__ == "__main__":
    main()
