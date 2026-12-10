"""Replayable development-only ablation for append-only event lattice endings.

Capture local tokenizer output once, then verify coordinates and recompute
coverage from frozen source labels without rerunning Kiwi. Neither capture nor
replay accesses sealed data, invokes an NLU model, or measures selection accuracy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from collections import Counter
from itertools import product
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    EVENT_MAX_WORDS,
    MAX_CANDIDATES,
    build_event_lattice,
)
from experiments.as_safety_inventory_selection_v2 import EndingExtensions, build_event_lattice_v2
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
RESULTS = ROOT / "evals/structured_nlu/results"
SNAPSHOT = RESULTS / "as-safety-event-lattice-v2-development-snapshot.v1.json"
OUTPUT = RESULTS / "as-safety-event-lattice-v2-development-audit.v1.json"
SNAPSHOT_SHA256 = "690508b1040d50670a17136230a864a98e06b0f01faff821ae88a8b322e83e27"
INPUTS = {
    "TR": (
        "as-safety-span-training-review-adopted.v2.json",
        "8a48c4fe59d4af5e91a32287bd458fc476069f1c32048c1f4e2f9b91ee4bb842",
    ),
    "ND": (
        "as-safety-span-training-nd-adopted.v2.json",
        "e699341b7141aeeefe733bf6a44172d877e15bf1e053814c584f03ceb16f276d",
    ),
    "ACQ": (
        "as-safety-span-acquisition-pilot-adopted.v2.json",
        "3b8727b33c05cbbfcd1c49cfa34ea31360d55864c702ad9c73bdddf8fe1b163b",
    ),
}
CASE_IDS = {
    "TR": [f"TR{i:03}" for i in range(1, 245)],
    "ND": [f"ND{i:02}" for i in range(1, 33)],
    "ACQ": [*(f"AT{i:02}" for i in range(1, 17)), *(f"AV{i:02}" for i in range(1, 9))],
}
LABEL_COUNTS = {
    "TR": {"positive_reference": 279, "approved_negative": 473, "held": 1, "quarantined": 1},
    "ND": {"positive_reference": 27, "approved_negative": 98, "held": 29},
    "ACQ": {"positive_reference": 20, "approved_negative": 59, "held": 36},
}
FLAGS = tuple(product((False, True), repeat=3))
CONDITION_IDS = tuple("".join(str(int(flag)) for flag in flags) for flags in FLAGS)
LABELS = ("positive_reference", "approved_negative", "held", "quarantined")
STATUSES = ("visible", "generated_only", "absent")
CODE_PATHS = (
    "experiments/as_safety_inventory_selection.py",
    "experiments/as_safety_inventory_selection_v2.py",
    "experiments/as_safety_v2/source_lattice.py",
    "experiments/as_safety_v2/quotes.py",
)
INPUT_HASHES = {name: digest for name, (_, digest) in INPUTS.items()}
CASE_CANONICAL_HASHES = {
    "TR": "959d2665d6bf1c0819cf3cac9f9e853941e22982d58db2abb08e9f1ac86b3a51",
    "ND": "9a175770424cf98cf9144d216cf20e35434c44f31e80401998e41b05a29bac3b",
    "ACQ": "6e20c4c384e51383c9ae50ad9fc8b7c5281f03642e6daaad06c1533725a6ad08",
}


def _require_datasets(datasets):
    if set(datasets) != set(CASE_CANONICAL_HASHES):
        raise ValueError("canonical exposed dataset coverage differs")
    for name, expected in CASE_CANONICAL_HASHES.items():
        value = json.dumps(
            datasets[name], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        if _sha(value) != expected:
            raise ValueError(f"canonical exposed dataset differs: {name}")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _pinned(path, digest):
    if path.is_symlink():
        raise ValueError("pinned input must not be symlink")
    data = path.read_bytes()
    if _sha(data) != digest:
        raise ValueError(f"pinned input differs: {path.name}")
    return data


def _context_id(case):
    return case.get("id", case.get("record_id"))


def load_cases(root=DATA):
    result = {}
    for name, (filename, expected_hash) in INPUTS.items():
        cases = json.loads(_pinned(root / filename, expected_hash))["cases"]
        if [_context_id(case) for case in cases] != CASE_IDS[name]:
            raise ValueError("unexpected exposed case coverage")
        result[name] = cases
    return result


def _coords(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _position(row):
    return row["clause_index"], row["start"], row["end"]


def _reviewed_rows(case):
    """Explicit accepted anchors, negatives, and reviewed exclusions only."""
    refs = case["references"]
    proposals = (
        case["candidate_review_proposals"]
        if "candidate_review_proposals" in case
        else [p for ref in refs for p in ref["boundary_suggestions"]]
    )
    clauses = split_clauses(case["user_message"])
    result = []
    for is_ref, row in [*((True, ref) for ref in refs), *((False, p) for p in proposals)]:
        pos = _position(row)
        index, start, end = pos
        quote = row["quote"]
        if (
            any(type(value) is not int for value in pos)
            or not 1 <= index <= len(clauses)
            or not 0 <= start < end <= len(clauses[index - 1])
            or clauses[index - 1][start:end] != quote
            or row["quote_sha256"] != _sha(quote.encode("utf-8"))
        ):
            raise ValueError("source anchor mismatch")
        if is_ref:
            if (
                row["semantic_label"] != "exact"
                or row.get("review_status", row.get("status")) != "adopted"
                or row["lattice_membership"] not in STATUSES
                or row["training_eligible"] != (row["lattice_membership"] == "visible")
            ):
                raise ValueError("unrecognized positive reference label")
            kind = "positive_reference"
            identifier = row["reference_id"]
            recorded = row["lattice_membership"]
        else:
            label, status, eligible = (
                row["semantic_label"],
                row["review_status"],
                row["training_eligible"],
            )
            if label == "not_exact" and status == "adopted" and eligible is True:
                kind = "approved_negative"
            elif label is None and eligible is False and status in ("held", "quarantined"):
                kind = status
            else:
                raise ValueError("unrecognized reviewed proposal label")
            identifier = row.get("suggestion_id", row.get("proposal_id"))
            recorded = (
                "visible"  # these proposals were selected from the historical visible lattice
            )
        if type(identifier) is not str or not identifier.startswith(_context_id(case) + "-"):
            raise ValueError("reviewed ID differs from case")
        result.append((kind, identifier, pos, recorded))
    if len({rid for _, rid, _, _ in result}) != len(result) or len(
        {pos for _, _, pos, _ in result}
    ) != len(result):
        raise ValueError("duplicate reviewed ID or coordinate")
    return result


def _status(position, visible, generated):
    return (
        "visible"
        if position in visible
        else "generated_only"
        if position in generated
        else "absent"
    )


def _check_lattice(message, lattice):
    clauses = split_clauses(message)
    seen = set()
    if (
        lattice.source_sha256 != _sha(message.encode("utf-8"))
        or lattice.candidates != lattice.generated[:MAX_CANDIDATES]
        or lattice.truncated != (len(lattice.generated) > MAX_CANDIDATES)
    ):
        raise ValueError("lattice source/budget mismatch")
    for index, candidate in enumerate(lattice.generated, 1):
        pos = _coords(candidate)
        ci, start, end = pos
        if (
            pos in seen
            or candidate.id != f"P{index:03}"
            or any(type(v) is not int for v in pos)
            or not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or candidate.quote != clauses[ci - 1][start:end]
            or candidate.quote_sha256 != _sha(candidate.quote.encode("utf-8"))
        ):
            raise ValueError("lattice candidate integrity mismatch")
        seen.add(pos)
    return [list(_coords(c)) for c in lattice.generated]


def capture(datasets, kiwi):
    """Use text only for generation. Reviewed rows are not consulted here."""
    _require_datasets(datasets)
    rows = {}
    for name in INPUTS:
        cases = datasets[name]
        rows[name] = []
        for case in cases:
            message = case["user_message"]
            baseline = build_event_lattice(message, kiwi)
            baseline_positions = _check_lattice(message, baseline)
            suffixes = {}
            for cid, flags in zip(CONDITION_IDS, FLAGS, strict=True):
                lattice = build_event_lattice_v2(message, kiwi, extensions=EndingExtensions(*flags))
                positions = _check_lattice(message, lattice)
                if lattice.generated[: len(baseline.generated)] != baseline.generated:
                    raise ValueError("historical candidate order lost during capture")
                if lattice.candidates[: len(baseline.candidates)] != baseline.candidates:
                    raise ValueError("historical visible candidate order lost during capture")
                suffixes[cid] = positions[len(baseline_positions) :]
            rows[name].append(
                {
                    "case_id": _context_id(case),
                    "message_sha256": _sha(message.encode("utf-8")),
                    "baseline_generated": baseline_positions,
                    "condition_appended_coordinates": suffixes,
                }
            )
    return {
        "scope": "local_runtime_exposed_development_coordinate_snapshot_only",
        "inputs_sha256": INPUT_HASHES.copy(),
        "generator_source_sha256": {path: _sha((ROOT / path).read_bytes()) for path in CODE_PATHS},
        "runtime": {
            "system": platform.system(),
            "machine": platform.machine(),
            "release": platform.release(),
            "python_version": platform.python_version(),
            "kiwi_version": kiwipiepy.__version__,
            "kiwi_num_workers": 1,
        },
        "max_candidates_visible": MAX_CANDIDATES,
        "event_max_words": EVENT_MAX_WORDS,
        "ordered_coordinate_encoding": "candidate ID P001... assigned in stored prefix/suffix order; exact quotes are pinned source slices",
        "cases": rows,
    }


def _positions(rows, clauses):
    result = []
    for raw in rows:
        if (
            not isinstance(raw, (list, tuple))
            or len(raw) != 3
            or any(type(val) is not int for val in raw)
        ):
            raise ValueError("invalid frozen coordinate")
        index, start, end = raw
        if not 1 <= index <= len(clauses) or not 0 <= start < end <= len(clauses[index - 1]):
            raise ValueError("invalid frozen coordinate")
        result.append(tuple(raw))
    if len(set(result)) != len(result):
        raise ValueError("duplicate frozen coordinate")
    return result


def _empty_summary():
    return Counter({f"{label}_{status}": 0 for label in LABELS for status in STATUSES})


def _summarize_geometry(snapshot, datasets):
    """Validate coordinates and summarize a local capture; not an authenticated replay.

    This internal helper checks source lineage and geometry but deliberately
    does not authenticate the capture or its runtime metadata. Frozen/public
    verification must use replay(), which also requires the committed digest.
    """
    _require_datasets(datasets)
    if (
        snapshot["inputs_sha256"] != INPUT_HASHES
        or snapshot["max_candidates_visible"] != MAX_CANDIDATES
        or snapshot["event_max_words"] != EVENT_MAX_WORDS
        or set(snapshot["cases"]) != set(datasets)
        or set(datasets) != set(INPUTS)
    ):
        raise ValueError("frozen capture provenance differs")
    conditions = {
        cond: {
            "condition_id": cond,
            "switches": dict(
                zip(("polite_yo", "connect_de", "terminal_question"), flags, strict=True)
            ),
            "by_dataset": {},
        }
        for cond, flags in zip(CONDITION_IDS, FLAGS, strict=True)
    }
    drift = []
    reviewed_ids = set()
    for name in INPUTS:
        cases = datasets[name]
        if [_context_id(c) for c in cases] != CASE_IDS[name]:
            raise ValueError("reviewed dataset coverage differs")
        count = Counter()
        summaries = {cond: _empty_summary() for cond in CONDITION_IDS}
        recovered = {cond: [] for cond in CONDITION_IDS}
        missing = {cond: {label: [] for label in LABELS} for cond in CONDITION_IDS}
        generated_only = {cond: {label: [] for label in LABELS} for cond in CONDITION_IDS}
        for case, row in zip(cases, snapshot["cases"][name], strict=True):
            message = case["user_message"]
            if row["case_id"] != _context_id(case) or row["message_sha256"] != _sha(
                message.encode("utf-8")
            ):
                raise ValueError("frozen case provenance differs")
            clauses = split_clauses(message)
            base = _positions(row["baseline_generated"], clauses)
            if (
                not base
                or set(row["condition_appended_coordinates"]) != set(CONDITION_IDS)
                or row["condition_appended_coordinates"]["000"]
            ):
                raise ValueError("frozen baseline/conditions differ")
            old = set(base)
            old_visible = set(base[:MAX_CANDIDATES])
            reviewed = _reviewed_rows(case)
            reviewed_positions = set()
            for label, rid, pos, recorded in reviewed:
                if rid in reviewed_ids:
                    raise ValueError("duplicate reviewed corpus ID")
                reviewed_ids.add(rid)
                count[label] += 1
                reviewed_positions.add(pos)
                current = _status(pos, old_visible, old)
                if current != recorded:
                    drift.append(
                        {
                            "dataset": name,
                            "case_id": _context_id(case),
                            "reviewed_id": rid,
                            "historical_status": recorded,
                            "local_v1_status": current,
                        }
                    )
            for cond in CONDITION_IDS:
                suffix = _positions(row["condition_appended_coordinates"][cond], clauses)
                extra = set(suffix)
                if extra & old:
                    raise ValueError("frozen suffix overlaps baseline")
                generated = old | extra
                visible = set((base + suffix)[:MAX_CANDIDATES])
                total = summaries[cond]
                for label, rid, pos, _ in reviewed:
                    status = _status(pos, visible, generated)
                    total[f"{label}_{status}"] += 1
                    if status == "absent":
                        missing[cond][label].append(rid)
                    elif status == "generated_only":
                        generated_only[cond][label].append(rid)
                    if (
                        label == "positive_reference"
                        and status == "visible"
                        and pos not in old_visible
                    ):
                        recovered[cond].append(rid)
                total.update(
                    {
                        "utterances": 1,
                        "generated": len(generated),
                        "visible": len(visible),
                        "extra_generated": len(extra),
                        "extra_visible": len(extra & visible),
                        "extra_unreviewed_coordinates": len(extra - reviewed_positions),
                        "budget_truncated_cases": int(len(generated) > MAX_CANDIDATES),
                        "newly_budget_truncated_cases": int(
                            len(generated) > MAX_CANDIDATES and len(old) <= MAX_CANDIDATES
                        ),
                    }
                )
                total["max_generated_per_case"] = max(
                    total["max_generated_per_case"], len(generated)
                )
        if count != LABEL_COUNTS[name]:
            raise ValueError("reviewed source label counts differ")
        for cond in CONDITION_IDS:
            conditions[cond]["by_dataset"][name] = {
                "summary": dict(sorted(summaries[cond].items())),
                "newly_visible_positive_reference_ids": sorted(recovered[cond]),
                "absent_reviewed_ids": {label: sorted(ids) for label, ids in missing[cond].items()},
                "generated_only_reviewed_ids": {
                    label: sorted(ids) for label, ids in generated_only[cond].items()
                },
            }
    for cond in CONDITION_IDS:
        combined = Counter()
        for row in conditions[cond]["by_dataset"].values():
            for field, value in row["summary"].items():
                if field == "max_generated_per_case":
                    combined[field] = max(combined[field], value)
                else:
                    combined[field] += value
        conditions[cond]["combined_summary"] = dict(sorted(combined.items()))
    return {
        "scope": "exposed_development_coordinate_recall_only",
        "inputs_sha256": INPUT_HASHES.copy(),
        "snapshot_sha256": _sha(snapshot_bytes(snapshot)),
        "generator_source_sha256": snapshot["generator_source_sha256"].copy(),
        "capture_runtime": snapshot["runtime"].copy(),
        "snapshot_replay_recomputes_metrics_without_runtime_tokenization": True,
        "runtime_equivalence_across_platforms_established": False,
        "historical_recorded_label_presence_drift_vs_local_v1": drift,
        "conditions": [conditions[cond] for cond in CONDITION_IDS],
        "service_changed": False,
        "model_executed": False,
        "training_executed": False,
        "sealed_data_used": False,
        "semantic_accuracy_measured": False,
    }


def replay(snapshot, datasets):
    """Authenticate the pinned frozen capture, then recompute its metrics."""
    if _sha(snapshot_bytes(snapshot)) != SNAPSHOT_SHA256:
        raise ValueError("frozen snapshot digest differs")
    return _summarize_geometry(snapshot, datasets)


def snapshot_bytes(snapshot):
    return (json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def output_bytes(report):
    return (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--capture-runtime", action="store_true", help="publish new local snapshot and metrics"
    )
    mode.add_argument(
        "--check", action="store_true", help="check frozen snapshot and replayed metrics"
    )
    mode.add_argument("--compare-runtime", action="store_true", help="report runtime drift only")
    mode.add_argument(
        "--write-audit", action="store_true", help="publish missing audit from pinned snapshot"
    )
    args = parser.parse_args()
    cases = load_cases()
    if args.capture_runtime:
        if any(path.exists() or path.is_symlink() for path in (SNAPSHOT, OUTPUT)):
            raise FileExistsError("development capture output already exists")
        snapshot = capture(cases, Kiwi(num_workers=1))
        data = snapshot_bytes(snapshot)
        report = output_bytes(_summarize_geometry(snapshot, cases))
        # A failed second link leaves the valid snapshot untouched. Its pinned
        # audit can then be published with --write-audit; no overwrite is allowed.
        publish_bytes(SNAPSHOT, data)
        publish_bytes(OUTPUT, report)
        print(json.dumps({"snapshot_sha256": _sha(data), "audit_sha256": _sha(report)}))
    else:
        snapshot = json.loads(_pinned(SNAPSHOT, SNAPSHOT_SHA256))
        if args.compare_runtime:
            current = capture(cases, Kiwi(num_workers=1))
            changed = [
                row["case_id"]
                for name in cases
                for row, other in zip(snapshot["cases"][name], current["cases"][name], strict=True)
                if row != other
            ]
            print(json.dumps({"runtime": current["runtime"], "changed_case_ids": changed}))
        else:
            report = output_bytes(replay(snapshot, cases))
            if args.write_audit:
                publish_bytes(OUTPUT, report)
            elif OUTPUT.is_symlink() or OUTPUT.read_bytes() != report:
                raise ValueError("frozen development audit differs")
            print(json.dumps({"snapshot_sha256": SNAPSHOT_SHA256, "audit_sha256": _sha(report)}))


if __name__ == "__main__":
    main()
