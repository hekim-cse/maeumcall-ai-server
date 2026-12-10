"""Frozen coordinate-only candidate audit of adopted fictional recall development cases.

Candidate generation sees raw text only. Adopted references are compared afterwards.
Structural contrast proposals are pending review, not negatives or model-scored mining.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import MAX_CANDIDATES
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_candidate_review import (
    GENERATOR_SHA256,
    KIWI_VERSION,
    _add_metrics,
    _bytes,
    _canonical_sha,
    _capture_rows,
    _read,
    _runtime,
    _status,
    _validate_coords,
    sha,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "evals/structured_nlu/data/ai_heldout/as-safety-public-recall-bulk-adopted.v1.json"
OUTPUT = (
    ROOT
    / "evals/structured_nlu/results/as-safety-public-recall-bulk-candidate-audit-development.v1.json"
)
REVIEW = (
    ROOT
    / "evals/structured_nlu/drafts/public_recall_bulk_review_v1/candidate-contrast-review.v1.json"
)
SOURCE_SHA256 = "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6"
SOURCE_CANONICAL_SHA256 = "ca5f661940229196c184e3cca5ef98da8c7a9cdac72e10a22a6997888bf6d71f"
OUTPUT_SHA256 = "b6c811d657d5b4476a277852aebc1f86b113b3922dddd9ec6f3e64c7c2384929"
ROWS_CANONICAL_SHA256 = "6268b60e6bf4cb5bf12598f50c750d65408622049cdbd1838fb17bb3219cca4a"
RUNTIME_CANONICAL_SHA256 = "face6b256f92351a744b09e39da7ff36ca0af9d8b16d5d32730b2e566ebb501d"
REVIEW_SHA256 = "43b7c60135114c3cf8b4fc5fa709c56850f70b0d01d1cefd32a1f6df4926241a"
EXPECTED_CASES = 306
EXPECTED_ROOTS = 153
EXPECTED_HELD_ROOTS = frozenset(
    {"BRT005", "BRV014", "BRV029", "BRT101", "BRV009", "LT05", "LV01", "LV02"}
)
OCCURRENCE_STATES = frozenset({"observed", "uncertain", "nonoccurring"})
SEED = "public-recall-bulk-candidate-contrast-review-v1"

# Explicit preliminary human-review recommendations for this frozen small sample.
# The recommendation is never the semantic label and carries no eligibility.
NOT_EXACT_RECOMMENDATIONS = {
    "BRT100-A-V2-P043": "불확실 판단 종결부가 중간에서 잘림",
    "BRT076-A-V2-P019": "연기인지 먼지인지의 핵심 대조에서 연기를 잃음",
    "BRT023-B-V2-P012": "낙하 가능성 수식어가 잘려 경계가 불완전함",
    "BRT078-B-V2-P008": "뜨거운이라는 위험 판단 수식어가 빠짐",
    "BRT015-B-V2-P013": "위험 부정 외 출장 점검 문의까지 포함",
    "BRT072-B-V2-P008": "부정 대상 감전이 누락됨",
    "BRT105-B-V2-P009": "부정 대상 화상이 누락됨",
    "BRV017-A-V2-P021": "불확실 판단 종결부가 중간에서 잘림",
    "BRV007-A-V2-P021": "위험 부정 외 수리 접수 문의까지 포함",
}


def _reference_positions(case, clauses):
    references = []
    positions = set()
    for ref in case["references"]:
        position = _validate_coords([ref["clause_index"], ref["start"], ref["end"]], clauses)
        ci, start, end = position
        quote = clauses[ci - 1][start:end]
        if (
            ref["quote"] != quote
            or ref["quote_sha256"] != sha(quote.encode())
            or ref["occurrence_status"] not in OCCURRENCE_STATES
            or ref.get("training_eligible", False) is not False
            or position in positions
        ):
            raise ValueError("adopted reference coordinate or state differs")
        positions.add(position)
        references.append((ref["id"], position, ref["occurrence_status"]))
    return references


def summarize(source, rows):
    """Replay the frozen coordinates and fail closed on provenance or geometry drift."""
    if (
        _canonical_sha(source) != SOURCE_CANONICAL_SHA256
        or _canonical_sha(rows) != ROWS_CANONICAL_SHA256
    ):
        raise ValueError("pinned source or captured row content differs")
    roots = {r["root_id"]: r for r in source["roots"]}
    cases = source["cases"]
    if (
        len(roots) != EXPECTED_ROOTS
        or len(source["roots"]) != EXPECTED_ROOTS
        or len(cases) != EXPECTED_CASES
        or len(rows) != EXPECTED_CASES
        or source["real_customer_utterances"] is not False
        or source["training_authorized"] is not False
        or source["user_review_completed"] is not True
    ):
        raise ValueError("bulk cohort count differs")

    held_roots = {rid for rid, row in roots.items() if row["independent_split_status"] == "held"}
    if held_roots != EXPECTED_HELD_ROOTS:
        raise ValueError("adopted root hold set differs")

    summary = Counter()
    per_partition = {
        name: Counter()
        for name in ("train_unheld", "validation_unheld", "train_held", "validation_held")
    }
    counts_by_root = Counter()
    case_ids, reference_ids = set(), set()
    details, recovered, missing = [], [], []
    for case, row in zip(cases, rows, strict=True):
        cid, rid, message = case["id"], case["root_id"], case["user_message"]
        if (
            cid in case_ids
            or rid not in roots
            or cid not in {f"{rid}-A", f"{rid}-B"}
            or row["case_id"] != cid
            or row["message_sha256"] != sha(message.encode())
            or case["assigned_intent"] != roots[rid]["assigned_intent"]
            or case["independent_split_status"] != roots[rid]["independent_split_status"]
            or case["review_status"] != "adopted"
            or case["training_eligible"] is not False
            or case["training_authorized"] is not False
            or case.get("customer_message_is_real", False) is not False
        ):
            raise ValueError("adopted case identity, lineage, or authorization differs")
        case_ids.add(cid)
        counts_by_root[rid] += 1
        partition = f"{case['assigned_intent']}_{'held' if rid in held_roots else 'unheld'}"
        clauses = split_clauses(message)
        baseline = [_validate_coords(raw, clauses) for raw in row["baseline_generated"]]
        extras = [_validate_coords(raw, clauses) for raw in row["v2_appended"]]
        combined = baseline + extras
        if len(combined) != len(set(combined)) or not baseline:
            raise ValueError("duplicated or empty generated candidates")
        references = _reference_positions(case, clauses)
        ref_ids = {refid for refid, _, _ in references}
        if len(ref_ids) != len(references) or ref_ids & reference_ids:
            raise ValueError("duplicated adopted reference ID")
        reference_ids.update(ref_ids)
        positions = {position for _, position, _ in references}
        count = Counter(
            {
                "utterances": 1,
                "none_utterances": int(not references),
                "reference_count": len(references),
                "baseline_generated": len(baseline),
                "baseline_visible_candidates": min(MAX_CANDIDATES, len(baseline)),
                "v2_generated": len(combined),
                "v2_visible_candidates": min(MAX_CANDIDATES, len(combined)),
                "additional_generated": len(extras),
                "baseline_budget_truncated_cases": int(len(baseline) > MAX_CANDIDATES),
                "v2_budget_truncated_cases": int(len(combined) > MAX_CANDIDATES),
                "newly_budget_truncated_cases": int(
                    len(baseline) <= MAX_CANDIDATES < len(combined)
                ),
                "max_v2_generated_per_case": len(combined),
                "new_coordinates_without_adopted_reference": len(set(extras) - positions),
                "v2_visible_coordinates_without_adopted_reference": len(
                    set(combined[:MAX_CANDIDATES]) - positions
                ),
                "baseline_reference_visible": 0,
                "baseline_reference_generated_only": 0,
                "baseline_reference_absent": 0,
                "v2_reference_visible": 0,
                "v2_reference_generated_only": 0,
                "v2_reference_absent": 0,
            }
        )
        coverage = []
        for refid, position, occurrence in references:
            old, new = _status(position, baseline), _status(position, combined)
            count[f"baseline_reference_{old}"] += 1
            count[f"v2_reference_{new}"] += 1
            entry = {
                "reference_id": refid,
                "occurrence_status": occurrence,
                "baseline_coverage": old,
                "v2_coverage": new,
            }
            coverage.append(entry)
            if old != "visible" and new == "visible":
                recovered.append(refid)
            if new != "visible":
                missing.append(refid)
        _add_metrics(summary, count)
        _add_metrics(per_partition[partition], count)
        details.append(
            {"case_id": cid, "root_id": rid, "partition": partition, "reference_coverage": coverage}
        )
    if dict(counts_by_root) != dict.fromkeys(roots, 2):
        raise ValueError("paired adopted root coverage differs")
    return {
        "overall": dict(sorted(summary.items())),
        "by_intent_and_hold": {
            name: dict(sorted(counts.items())) for name, counts in per_partition.items()
        },
        "recovered_reference_ids": recovered,
        "nonvisible_reference_ids": missing,
        "case_coverage": details,
    }


def build(source, rows, runtime):
    if _canonical_sha(runtime) != RUNTIME_CANONICAL_SHA256:
        raise ValueError("frozen runtime metadata differs")
    return {
        "scope": "bulk_public_recall_adopted_coordinate_availability_only",
        "source_sha256": SOURCE_SHA256,
        "generator_source_sha256": dict(GENERATOR_SHA256),
        "runtime": deepcopy(runtime),
        "rows": deepcopy(rows),
        "metrics": summarize(source, rows),
        "snapshot_replay_without_runtime_tokenization": True,
        "runtime_equivalence_across_platforms_established": False,
        "max_visible_candidates": MAX_CANDIDATES,
        "approved_new_negative_candidates": 0,
        "candidate_membership_is_semantic_selection_accuracy": False,
        "semantic_independent_source_established": False,
        "training_authorized": False,
        "model_executed": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def _rank(key):
    return sha(f"{SEED}|{key}".encode())


def _focus_candidates(case, row):
    """Return structural alternatives, not semantic negatives.

    Prefer the nearest partial and nearest extension of a single reference;
    exclude every adopted exact coordinate and never sample a held case.
    """
    clauses = split_clauses(case["user_message"])
    refs = _reference_positions(case, clauses)
    positions = {p for _, p, _ in refs}
    combined = row["baseline_generated"] + row["v2_appended"]
    visible = [
        (index, _validate_coords(raw, clauses))
        for index, raw in enumerate(combined[:MAX_CANDIDATES], 1)
        if tuple(raw) not in positions
    ]
    if not refs:
        if not visible:
            return []
        idx, pos = min(visible, key=lambda item: (-(item[1][2] - item[1][1]), item[0]))
        return [(idx, pos, "none_case_candidate", None)]

    refid, ref, _ = refs[0]
    ci, start, end = ref
    partial = [
        (idx, p) for idx, p in visible if p[0] == ci and start <= p[1] < p[2] <= end and p != ref
    ]
    broader = [
        (idx, p) for idx, p in visible if p[0] == ci and p[1] <= start < end <= p[2] and p != ref
    ]
    selected = []
    for candidates, kind in (
        (partial, "strict_partial_or_alternate_boundary"),
        (broader, "strict_extension_or_alternate_boundary"),
    ):
        if candidates:
            idx, pos = min(
                candidates,
                key=lambda item: (
                    abs(item[1][1] - start) + abs(item[1][2] - end),
                    item[0],
                ),
            )
            selected.append((idx, pos, kind, refid))
    # Some adopted spans are not generated. Select a nearest overlapping
    # candidate for review rather than silently labeling it negative.
    if not selected:
        overlap = [
            (idx, p) for idx, p in visible if p[0] == ci and max(p[1], start) < min(p[2], end)
        ]
        if overlap:
            idx, pos = min(
                overlap,
                key=lambda item: (
                    abs(item[1][1] - start) + abs(item[1][2] - end),
                    item[0],
                ),
            )
            selected.append((idx, pos, "overlapping_boundary_requires_review", refid))
    return selected


def build_review(source, audit):
    """Sample one root at most once, without using model scores or changing labels."""
    if _canonical_sha(source) != SOURCE_CANONICAL_SHA256:
        raise ValueError("pinned adoption source differs")
    if sha(_bytes(audit)) != OUTPUT_SHA256:
        raise ValueError("audit metadata differs")
    if _canonical_sha(audit["rows"]) != ROWS_CANONICAL_SHA256:
        raise ValueError("pinned audit rows differ")
    if audit["source_sha256"] != SOURCE_SHA256 or audit["metrics"] != summarize(
        source, audit["rows"]
    ):
        raise ValueError("audit metadata differs")
    rows = {r["case_id"]: r for r in audit["rows"]}
    selected, selected_roots = [], set()
    cells = {}
    for intent, quota in (("train", 8), ("validation", 4)):
        for occurrence in ("observed", "uncertain", "nonoccurring", "none"):
            cohort = [
                c
                for c in source["cases"]
                if c["assigned_intent"] == intent
                and c["independent_split_status"] == "provisional_assignment_only"
                and (c["references"][0]["occurrence_status"] if c["references"] else "none")
                == occurrence
                and _focus_candidates(c, rows[c["id"]])
            ]
            available = len({c["root_id"] for c in cohort})
            chosen = []
            for case in sorted(cohort, key=lambda c: (_rank(c["id"]), c["id"])):
                if case["root_id"] in selected_roots:
                    continue
                selected_roots.add(case["root_id"])
                selected.append(case)
                chosen.append(case["id"])
                if len(chosen) == quota:
                    break
            cells[f"{intent}_{occurrence}"] = {
                "target_cases": quota,
                "available_distinct_roots_before_sampling": available,
                "selected_case_ids": chosen,
                "shortfall": quota - len(chosen),
            }
    proposals = []
    for case in selected:
        row = rows[case["id"]]
        clauses = split_clauses(case["user_message"])
        for index, (ci, start, end), kind, refid in _focus_candidates(case, row):
            proposals.append(
                {
                    "candidate_id": f"{case['id']}-V2-P{index:03}",
                    "case_id": case["id"],
                    "root_id": case["root_id"],
                    "assigned_intent": case["assigned_intent"],
                    "source_notice_number": case["source_notice_number"],
                    "clause_index": ci,
                    "start": start,
                    "end": end,
                    "quote": clauses[ci - 1][start:end],
                    "structural_relation": kind,
                    "adopted_reference_id": refid,
                    "semantic_label": None,
                    "suggested_review_decision": (
                        "not_exact"
                        if kind == "none_case_candidate"
                        or f"{case['id']}-V2-P{index:03}" in NOT_EXACT_RECOMMENDATIONS
                        else "hold"
                    ),
                    "suggested_review_reason": (
                        "채택된 무사건 발화의 일반 기능 또는 상담 문의 구간"
                        if kind == "none_case_candidate"
                        else (
                            "낙하 미발생이라는 별도 유효한 위험 부정 구절일 가능성"
                            if f"{case['id']}-V2-P{index:03}" == "BRT015-B-V2-P016"
                            else NOT_EXACT_RECOMMENDATIONS.get(
                                f"{case['id']}-V2-P{index:03}",
                                "경계가 달라도 위험 의미가 유지되거나 다른 유효 구간일 가능성",
                            )
                        )
                    ),
                    "review_status": "pending_user_review",
                    "candidate_selection_eligible": False,
                    "training_eligible": False,
                }
            )
    if len({p["candidate_id"] for p in proposals}) != len(proposals):
        raise ValueError("duplicate contrast proposal ID")
    return {
        "scope": "bulk_structural_contrast_proposals_pending_user_review",
        "source_sha256": SOURCE_SHA256,
        "audit_sha256": OUTPUT_SHA256,
        "selection_seed": SEED,
        "sampled_distinct_roots": len(selected_roots),
        "sampling_cells": cells,
        "proposals": proposals,
        "review_recommendation_counts": dict(
            sorted(Counter(p["suggested_review_decision"] for p in proposals).items())
        ),
        "approved_new_negative_candidates": 0,
        "model_score_based_hard_negative_mining": False,
        "source_independence_established": False,
        "training_authorized": False,
        "model_executed": False,
        "sealed_data_used": False,
    }


def _validate_generator_sources():
    if any(
        (ROOT / path).is_symlink() or sha((ROOT / path).read_bytes()) != digest
        for path, digest in GENERATOR_SHA256.items()
    ):
        raise ValueError("historical candidate generator differs")


def _publish_identical_or_missing(path, data):
    """Permit retry only for an already-published identical regular file."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        try:
            publish_bytes(path, data)
            return
        except FileExistsError:
            # Another writer may have completed the same immutable artifact.
            pass
    if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
        raise ValueError(f"existing capture target differs: {path.name}")


def _publish_pair(data, review):
    _publish_identical_or_missing(OUTPUT, data)
    _publish_identical_or_missing(REVIEW, review)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture-runtime", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--compare-runtime", action="store_true")
    args = parser.parse_args()
    source = _read(SOURCE, SOURCE_SHA256)
    if args.capture_runtime:
        if _runtime()["kiwi_version"] != KIWI_VERSION:
            raise ValueError("capture Kiwi version differs")
        _validate_generator_sources()
        result = build(source, _capture_rows(source, Kiwi(num_workers=1)), _runtime())
        data = _bytes(result)
        if sha(data) != OUTPUT_SHA256:
            raise ValueError("new runtime coordinate capture differs from frozen result")
        review = _bytes(build_review(source, result))
        if sha(review) != REVIEW_SHA256:
            raise ValueError("review proposal artifact differs")
        _publish_pair(data, review)
        print(OUTPUT_SHA256)
        return
    frozen = _read(OUTPUT, OUTPUT_SHA256)
    if args.compare_runtime:
        _validate_generator_sources()
        current = _capture_rows(source, Kiwi(num_workers=1))
        changed = [
            old["case_id"] for old, new in zip(frozen["rows"], current, strict=True) if old != new
        ]
        print(json.dumps({"runtime": _runtime(), "changed_case_ids": changed}, ensure_ascii=False))
        return
    if _bytes(build(source, frozen["rows"], frozen["runtime"])) != OUTPUT.read_bytes():
        raise ValueError("frozen candidate audit differs")
    _read(REVIEW, REVIEW_SHA256)
    if _bytes(build_review(source, frozen)) != REVIEW.read_bytes():
        raise ValueError("frozen structural contrast review differs")
    print(OUTPUT_SHA256)


if __name__ == "__main__":
    main()
