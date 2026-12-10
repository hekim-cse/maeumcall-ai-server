"""Coordinate-only candidate inclusion audit of the user-adopted public pilot.

The published recall notice is a provenance seed for fictional Korean text, not
an individual incident. Held source roots are examined technically but remain
excluded from proposed allocation. No candidate is automatically labelled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from collections import Counter
from copy import deepcopy
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    EVENT_MAX_WORDS,
    MAX_CANDIDATES,
    build_event_lattice,
)
from experiments.as_safety_inventory_selection_v2 import build_event_lattice_v2
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-public-recall-pilot-adopted.v1.json"
OUTPUT = (
    ROOT
    / "evals/structured_nlu/results/as-safety-public-recall-pilot-candidate-audit-development.v1.json"
)
SOURCE_SHA256 = "443c1c812035a9607d618a5392c1e4a8c0bd6d51bda44c5eeb92246b75ac8a03"
OUTPUT_SHA256 = "4ea43ac9a4e3472634deaeb410008a6dd496c141842d03edebf29fd1949e06fd"
SOURCE_CANONICAL_SHA256 = "6819ad462815825798e6ba153dab7f2a9f59bfa4227b88f32a9addae776f6a32"
ROWS_CANONICAL_SHA256 = "e160911ce74648a7cdfc6c0f79797c8c48f7bbe8de66c9bdad5250a353b465ee"
RUNTIME_CANONICAL_SHA256 = "face6b256f92351a744b09e39da7ff36ca0af9d8b16d5d32730b2e566ebb501d"
GENERATOR_SHA256 = {
    "experiments/as_safety_inventory_selection.py": "06195c7fd9ad317d4795f0bfc0845f53bebfb6888b5e8d5ea3dbe29cd99ff7de",
    "experiments/as_safety_inventory_selection_v2.py": "14876c7272560551a6724f7ae99d239ca3c8bf5531571579a631c56fceb4a062",
    "experiments/as_safety_v2/source_lattice.py": "206a7984a921e05e18274bc6468b2e231f9c86c0aa0d923f2dec0875f9e53262",
    "experiments/as_safety_v2/quotes.py": "580d7816523c40cdda89850afde042bf5f29a28805e984a1cac643ed0a2a2f88",
}
HELD_ROOTS = {"PT04", "PV02"}
KIWI_VERSION = "0.23.2"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical_sha(value):
    return sha(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    )


def _read(path, digest):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("pinned input must not be a symlink")
    raw = path.read_bytes()
    if sha(raw) != digest:
        raise ValueError("pinned input content differs")
    return json.loads(raw)


def _coords(candidate):
    return [candidate.clause_index, candidate.start, candidate.end]


def _capture_rows(source, kiwi):
    rows = []
    for case in source["cases"]:
        # Only raw text reaches generation. The reference labels are used
        # separately by the frozen replay below.
        message = case["user_message"]
        baseline = build_event_lattice(message, kiwi)
        extended = build_event_lattice_v2(message, kiwi)
        if extended.generated[: len(baseline.generated)] != baseline.generated:
            raise ValueError("baseline candidate order changed")
        rows.append(
            {
                "case_id": case["id"],
                "message_sha256": sha(message.encode()),
                "baseline_generated": [_coords(c) for c in baseline.generated],
                "v2_appended": [_coords(c) for c in extended.generated[len(baseline.generated) :]],
            }
        )
    return rows


def _validate_coords(raw, clauses):
    if type(raw) is not list or len(raw) != 3 or any(type(value) is not int for value in raw):
        raise ValueError("invalid candidate coordinate")
    ci, start, end = raw
    if (
        not 1 <= ci <= len(clauses)
        or not 0 <= start < end <= len(clauses[ci - 1])
        or not clauses[ci - 1][start:end].strip()
    ):
        raise ValueError("candidate coordinate outside source")
    return tuple(raw)


def _status(position, generated):
    if position in generated[:MAX_CANDIDATES]:
        return "visible"
    if position in generated:
        return "generated_only"
    return "absent"


def _add_metrics(total, row):
    for name, value in row.items():
        if name == "max_v2_generated_per_case":
            total[name] = max(total[name], value)
        else:
            total[name] += value


def summarize(source, rows):
    if set(source["held_source_roots"]) != HELD_ROOTS:
        raise ValueError("source hold scope differs")
    if len(rows) != 24 or len(source["cases"]) != 24:
        raise ValueError("public candidate audit case count differs")
    root_map = {row["root_id"]: row for row in source["roots"]}
    if (
        len(root_map) != 12
        or len(source["roots"]) != 12
        or len({row["source_family_id"] for row in root_map.values()}) != 12
    ):
        raise ValueError("public recall source roots differ")
    root_counts = Counter()
    ids = set()
    overall = Counter()
    per_partition = {
        name: Counter()
        for name in ("train_unheld", "validation_unheld", "train_held", "validation_held")
    }
    recovered = []
    details = []
    for case, row in zip(source["cases"], rows, strict=True):
        cid = case["id"]
        message = case["user_message"]
        if (
            cid in ids
            or row["case_id"] != cid
            or row["message_sha256"] != sha(message.encode())
            or case["message_sha256"] != row["message_sha256"]
        ):
            raise ValueError("invalid case ID or message anchor")
        ids.add(cid)
        clauses = split_clauses(message)
        baseline = [_validate_coords(raw, clauses) for raw in row["baseline_generated"]]
        extras = [_validate_coords(raw, clauses) for raw in row["v2_appended"]]
        combined = baseline + extras
        if len(combined) != len(set(combined)) or not baseline:
            raise ValueError("duplicate or missing generated coordinate")
        held = case["root_id"] in HELD_ROOTS
        root = root_map[case["root_id"]]
        root_counts[case["root_id"]] += 1
        if (
            case["independent_split_status"] != ("held" if held else "provisional_assignment_only")
            or case["assigned_intent"] != root["assigned_intent"]
            or case["source_family_id"] != root["source_family_id"]
            or case["author_type"] != "AI"
            or case["common_ai_provenance"] is not True
            or case["customer_message_is_real"] is not False
            or case["complete_event_inventory_established"] is not False
        ):
            raise ValueError("public case lineage or review scope differs")
        partition = f"{case['assigned_intent']}_{'held' if held else 'unheld'}"
        counts = Counter(
            {
                "utterances": 1,
                "none_utterances": int(not case["references"]),
                "reference_count": len(case["references"]),
                "baseline_generated": len(baseline),
                "baseline_visible_candidates": min(MAX_CANDIDATES, len(baseline)),
                "v2_generated": len(combined),
                "v2_visible_candidates": min(MAX_CANDIDATES, len(combined)),
                "additional_generated": len(extras),
                "baseline_budget_truncated_cases": int(len(baseline) > MAX_CANDIDATES),
                "v2_budget_truncated_cases": int(len(combined) > MAX_CANDIDATES),
                "baseline_reference_visible": 0,
                "baseline_reference_generated_only": 0,
                "baseline_reference_absent": 0,
                "v2_reference_visible": 0,
                "v2_reference_generated_only": 0,
                "v2_reference_absent": 0,
                "newly_budget_truncated_cases": int(
                    len(baseline) <= MAX_CANDIDATES < len(combined)
                ),
                "max_v2_generated_per_case": len(combined),
            }
        )
        refs = []
        ref_positions = set()
        for ref in case["references"]:
            p = _validate_coords([ref["clause_index"], ref["start"], ref["end"]], clauses)
            ci, start, end = p
            quote = clauses[ci - 1][start:end]
            if (
                quote != ref["quote"]
                or sha(quote.encode()) != ref["quote_sha256"]
                or ref["semantic_label"] != "exact"
                or ref["training_eligible"] is not False
                or ref["candidate_selection_eligible"] is not False
                or ref["lattice_membership"] != "not_evaluated"
                or p in ref_positions
            ):
                raise ValueError("adopted source reference differs")
            ref_positions.add(p)
            before, after = _status(p, baseline), _status(p, combined)
            counts[f"baseline_reference_{before}"] += 1
            counts[f"v2_reference_{after}"] += 1
            if before != "visible" and after == "visible":
                recovered.append(ref["reference_id"])
            refs.append(
                {
                    "reference_id": ref["reference_id"],
                    "baseline_coverage": before,
                    "v2_coverage": after,
                }
            )
        counts["new_coordinates_not_matching_existing_approved_reference"] = len(extras) - sum(
            p in extras
            for p in [
                tuple((ref["clause_index"], ref["start"], ref["end"])) for ref in case["references"]
            ]
        )
        _add_metrics(overall, counts)
        _add_metrics(per_partition[partition], counts)
        details.append(
            {
                "case_id": cid,
                "root_id": case["root_id"],
                "assigned_intent": case["assigned_intent"],
                "source_root_held": held,
                "counts": dict(sorted(counts.items())),
                "reference_coverage": refs,
            }
        )
    if set(root_counts) != set(root_map) or any(count != 2 for count in root_counts.values()):
        raise ValueError("public paired roots differ")
    if (
        _canonical_sha(source) != SOURCE_CANONICAL_SHA256
        or _canonical_sha(rows) != ROWS_CANONICAL_SHA256
    ):
        raise ValueError("direct-call pinned source or capture rows differ")
    return {
        "overall": dict(sorted(overall.items())),
        "by_intent_and_hold": {
            key: dict(sorted(value.items())) for key, value in per_partition.items()
        },
        "recovered_reference_ids": recovered,
        "case_coverage": details,
    }


def build(source, rows, runtime):
    if _canonical_sha(runtime) != RUNTIME_CANONICAL_SHA256:
        raise ValueError("capture runtime metadata differs")
    return {
        "scope": "public_recall_pilot_exposed_coordinate_availability_only",
        "source_sha256": SOURCE_SHA256,
        "generator_source_sha256": dict(GENERATOR_SHA256),
        "runtime": deepcopy(runtime),
        "event_max_words": EVENT_MAX_WORDS,
        "max_visible_candidates": MAX_CANDIDATES,
        "source_held_roots": sorted(HELD_ROOTS),
        "snapshot_replay_without_runtime_tokenization": True,
        "runtime_equivalence_across_platforms_established": False,
        "rows": deepcopy(rows),
        "metrics": summarize(source, rows),
        "approved_new_negative_candidates": 0,
        "structural_candidate_review_pending": True,
        "candidate_membership_is_semantic_selection_accuracy": False,
        "semantic_independent_source_established": False,
        "training_authorized": False,
        "model_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def _runtime():
    return {
        "system": platform.system(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "kiwi_version": kiwipiepy.__version__,
        "kiwi_num_workers": 1,
    }


def _bytes(result):
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture-runtime", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--compare-runtime", action="store_true")
    args = parser.parse_args()
    source = _read(SOURCE, SOURCE_SHA256)
    if args.capture_runtime:
        if kiwipiepy.__version__ != KIWI_VERSION:
            raise ValueError("Kiwi version differs")
        if any(
            (ROOT / p).is_symlink() or sha((ROOT / p).read_bytes()) != digest
            for p, digest in GENERATOR_SHA256.items()
        ):
            raise ValueError("historical candidate generator differs")
        result = build(source, _capture_rows(source, Kiwi(num_workers=1)), _runtime())
        data = _bytes(result)
        publish_bytes(OUTPUT, data)
        print(sha(data))
        return
    frozen = _read(OUTPUT, OUTPUT_SHA256)
    if args.compare_runtime:
        current = _capture_rows(source, Kiwi(num_workers=1))
        changed = [
            old["case_id"] for old, new in zip(frozen["rows"], current, strict=True) if old != new
        ]
        print(json.dumps({"runtime": _runtime(), "changed_case_ids": changed}, ensure_ascii=False))
        return
    if _bytes(build(source, frozen["rows"], frozen["runtime"])) != OUTPUT.read_bytes():
        raise ValueError("frozen candidate audit differs")
    print(OUTPUT_SHA256)


if __name__ == "__main__":
    main()
