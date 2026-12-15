"""Replay RC16 receipts and score the four prompt conditions without inference."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
from collections import Counter
from pathlib import Path

from experiments.release_schema_constraint.aggregate_free_text_blocks import (
    _load,
    _require,
    _same,
    _sha,
)
from experiments.release_schema_constraint.hierarchy_aggregate import _replay_row, _runtime_identity
from experiments.release_schema_constraint.hierarchy_metrics import (
    _binary_pairs,
    _gold_proposals,
    summarize_hierarchy,
)
from experiments.release_schema_constraint.role_commitment_runner import (
    ARMS,
    CHECKPOINTS,
    PROTOCOL,
    REVIEWED,
    ROOT,
    SOURCE_FILES,
)
from experiments.release_schema_constraint.runner import private_write

# This deliberately describes the planned order independently of the runner.
_CYCLE = (
    ("baseline", "role_only", "certainty_only", "both"),
    ("role_only", "certainty_only", "both", "baseline"),
    ("certainty_only", "both", "baseline", "role_only"),
    ("both", "baseline", "role_only", "certainty_only"),
)
_PAIRWISE = {
    "role_under_legacy_certainty": ("baseline", "role_only"),
    "role_under_focused_certainty": ("certainty_only", "both"),
    "certainty_under_legacy_role": ("baseline", "certainty_only"),
    "certainty_under_focused_role": ("role_only", "both"),
    "combined_vs_baseline": ("baseline", "both"),
}


def _block_schedule(block):
    case_ids = CHECKPOINTS[block * 4 : (block + 1) * 4]
    return [
        [arm, case_id] for order, case_id in zip(_CYCLE, case_ids, strict=True) for arm in order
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
        raise ValueError("Frozen RC16 source checkout or blob unavailable") from exc


def _manifest_identity(manifest, protocol, protocol_sha, block, expected):
    checkout = manifest.get("checkout")
    _require(
        isinstance(checkout, str)
        and len(checkout) == 40
        and all(char in "0123456789abcdef" for char in checkout),
        "Invalid RC16 checkout ID",
    )
    snapshot = manifest.get("model_snapshot_path")
    _require(
        type(manifest.get("source_provenance_version")) is int
        and manifest["source_provenance_version"] == 2
        and manifest.get("source_worktree_clean") is True
        and manifest.get("local_verified_snapshot") is True
        and isinstance(snapshot, str)
        and Path(snapshot).is_absolute()
        and isinstance(manifest.get("platform"), str)
        and bool(manifest["platform"]),
        "Missing RC16 runtime provenance",
    )
    sources = _committed_sources(checkout)
    # The replay runs the current hierarchy parser and fixed proposal projector.
    for key, path in SOURCE_FILES.items():
        if Path(path).name == "hierarchy_fields.py":
            _require(
                _sha((ROOT / path).read_bytes()) == sources[key],
                "Current RC16 parser/projection differs from the frozen checkout",
            )
    frozen = {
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
        "case_block": block,
        "fixed_cases": list(CHECKPOINTS[block * 4 : (block + 1) * 4]),
        "request_schedule": expected,
        **sources,
    }
    for key, value in frozen.items():
        _require(_same(manifest.get(key), value), f"RC16 manifest differs from fixed input: {key}")
    varying = {"case_block", "fixed_cases", "request_schedule"}
    return {key: value for key, value in manifest.items() if key not in varying}


def _summary(rows, cases):
    # RC16 changes prompt text only. The decision contract is HB16's cascade.
    # Its scorer also expects a group marker, which is derivable from RC16's
    # per-domain first three paired examples and final mixed example.
    gold = {
        case["id"]: {
            **case,
            "contrast_group": f"{case['scenario']}-{'mixed' if i % 4 == 3 else 'paired'}",
        }
        for i, case in enumerate(cases)
    }
    summary = summarize_hierarchy([{**row, "arm": "binary_cascade"} for row in rows], gold)
    summary["arm"] = rows[0]["arm"]
    return summary


def _paired_contrast(before, after):
    # Final paired counts use all planned proposals; stage-2 isolated comparisons
    # use gold-fit proposals routed to certainty in both runs.
    exact_transitions = Counter()
    fit_label_changes = 0
    uncertain_certainty_pairs = []
    approved_certainty_pairs = []
    for old_case, new_case in zip(before["cases"], after["cases"], strict=True):
        _require(old_case["case_id"] == new_case["case_id"], "Paired case identity mismatch")
        for field, old in old_case["fields"].items():
            new = new_case["fields"][field]
            truth = old["expected"]
            _require(truth == new["expected"], "Paired field truth mismatch")
            old_correct = old["predicted"] == truth
            new_correct = new["predicted"] == truth
            fit_label_changes += old["fit"] != new["fit"]
            exact_transitions[
                "both_correct"
                if old_correct and new_correct
                else "gained"
                if new_correct
                else "lost"
                if old_correct
                else "neither_correct"
            ] += 1
            if truth != "R" and old["fit"] == new["fit"] == "1":
                pairs = approved_certainty_pairs if truth == "A" else uncertain_certainty_pairs
                pairs.append((old["certainty"], new["certainty"]))
    matched_certainty = {
        "before": _binary_pairs(
            [("1", pair[0]) for pair in approved_certainty_pairs]
            + [("0", pair[0]) for pair in uncertain_certainty_pairs]
        ),
        "after": _binary_pairs(
            [("1", pair[1]) for pair in approved_certainty_pairs]
            + [("0", pair[1]) for pair in uncertain_certainty_pairs]
        ),
    }
    before_class, after_class = before["classification"], after["classification"]
    outcome_counts = (
        "correct",
        "correct_approvals",
        "wrong_approvals",
        "wrong_approvals_R",
        "wrong_approvals_H",
        "holds",
        "unobserved",
    )
    latency_keys = ("p50_seconds", "p95_seconds")
    return {
        "before_arm": before["arm"],
        "after_arm": after["arm"],
        "final_exact_transitions": {
            key: exact_transitions[key]
            for key in ("both_correct", "gained", "lost", "neither_correct")
        },
        "final_count_delta": {key: after_class[key] - before_class[key] for key in outcome_counts},
        "fit_R_reject_delta": after["fit"]["confusion"]["0"]["0"]
        - before["fit"]["confusion"]["0"]["0"],
        "fit_A_H_pass_delta": after["fit"]["confusion"]["1"]["1"]
        - before["fit"]["confusion"]["1"]["1"],
        "fit_label_changes": fit_label_changes,
        "certainty_matched_gold_fit": matched_certainty,
        "stage_attempt_delta": after["calls"]["stage_attempts"] - before["calls"]["stage_attempts"],
        "gate_request_latency_delta_seconds": {
            key: after["gate_request_latency"][key] - before["gate_request_latency"][key]
            for key in latency_keys
        },
    }


def aggregate(blocks_root):
    """Audit provenance, raw labels, routing, timing and all paired denominators."""
    protocol_bytes, review_bytes = PROTOCOL.read_bytes(), REVIEWED.read_bytes()
    protocol, review = _load(protocol_bytes), _load(review_bytes)
    protocol_sha, review_sha = _sha(protocol_bytes), _sha(review_bytes)
    cases = review["cases"]
    _require(
        _same(protocol["version"], 1)
        and protocol["reviewed_dataset_sha256"] == review_sha
        and protocol["arms"] == list(ARMS)
        and protocol["checkpoints"] == list(CHECKPOINTS)
        and _same(protocol["block_size"], 4)
        and _same(protocol["block_count"], 4)
        and review["approval_status"] == "approved"
        and [case["id"] for case in cases] == list(CHECKPOINTS)
        and all(case["approval_status"] == "approved" for case in cases),
        "RC16 protocol or dataset is not approved and frozen",
    )
    truths = Counter(
        proposal["decision"] for case in cases for proposal in _gold_proposals(case).values()
    )
    _require(truths == {"A": 8, "R": 8, "H": 8}, "Invalid RC16 gold distribution")
    blocks_root = Path(blocks_root)
    _require(
        {path.name for path in blocks_root.glob("block-*") if path.is_dir()}
        == {f"block-{i}" for i in range(4)},
        "Missing or extra RC16 block directories",
    )
    cases_by_id = {case["id"]: case for case in cases}
    all_rows, schedule, blocks = [], [], []
    common_manifest = common_runtime = None
    raw_combined = hashlib.sha256()
    for block in range(4):
        expected = _block_schedule(block)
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
            all(result.get(key) == value for key, value in hashes.items()),
            "RC16 receipt hash mismatch",
        )
        identity = _manifest_identity(manifest, protocol, protocol_sha, block, expected)
        runtime_identity = _runtime_identity(runtime, protocol)
        if block == 0:
            common_manifest, common_runtime = identity, runtime_identity
        _require(_same(identity, common_manifest), "RC16 block manifest drift")
        _require(_same(runtime_identity, common_runtime), "RC16 block runtime drift")
        _require(raw_bytes.endswith(b"\n"), "Incomplete RC16 raw journal")
        rows = [_load(line) for line in raw_bytes.splitlines()]
        _require(
            [[row["arm"], row["case_id"]] for row in rows] == expected,
            "RC16 raw schedule mismatch",
        )
        for row in rows:
            _replay_row(
                {**row, "arm": "binary_cascade"},
                cases_by_id[row["case_id"]],
                block,
                protocol["max_new_tokens"],
                provenance_version=2,
            )
        calls = [call for row in rows for call in row["calls"]]
        _require(
            result.get("completed") is True
            and _same(result.get("requests"), len(rows))
            and _same(result.get("calls"), len(calls))
            and _same(result.get("stage_attempts"), len(calls))
            and _same(
                result.get("generator_entries"), sum(call["generator_entries"] for call in calls)
            )
            and _same(result.get("external_api_calls"), 0),
            "Invalid RC16 block completion receipt",
        )
        raw_combined.update(raw_bytes)
        all_rows.extend(rows)
        schedule.extend(expected)
        blocks.append({"case_block": block, **hashes, "result_sha256": _sha(result_bytes)})
    arms = {arm: _summary([row for row in all_rows if row["arm"] == arm], cases) for arm in ARMS}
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
        "paired_contrasts": {
            key: _paired_contrast(arms[before], arms[after])
            for key, (before, after) in _PAIRWISE.items()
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
