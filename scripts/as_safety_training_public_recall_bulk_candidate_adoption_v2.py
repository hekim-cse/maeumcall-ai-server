"""Freeze the targeted follow-up review, retaining the prior candidate decisions."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_inventory_selection import MAX_CANDIDATES
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_adoption import _canonical, _pinned, _sha
from scripts.as_safety_training_public_recall_bulk_candidate_adoption import PINS as PRIOR_PINS

DRAFT = ROOT / "evals/structured_nlu/drafts/public_recall_bulk_review_v1"
PINS = {
    "source": PRIOR_PINS["source"],
    "audit": PRIOR_PINS["audit"],
    "previous": (
        DATA / "as-safety-public-recall-bulk-candidate-adopted.v1.json",
        "47c2c4cdb1b174d31cf14cb054e7074328212bde2af9169b7c67d79aacc32200",
        "ea8dc14443bd641f65e29ace6eb9c2216ad36a81beb1c03e7a83ab19d4f2b33c",
    ),
    "draft": (
        DRAFT / "targeted-contrast-review.v1.json",
        "7555d8a12250da135b6954215b7e4f6fb5e383896b469e64e99227dcd1cb0b4e",
        "e7e6ea0d0d013ab0d66c4db04ee711fc847484d6c1c0cade78f051ad96009d69",
    ),
}
REVIEW = ROOT / "docs/portfolio/nlu_safety_public_recall_bulk_targeted_review.md"
REVIEW_SHA256 = "08629841bd0e57399e0d951a81119831fb0873e4939ac9360a149e2ff6d7ae02"
OUTPUT = DATA / "as-safety-public-recall-bulk-candidate-adopted.v2.json"
USER_QUESTION = "음성 32개와 보류 57개를 제안대로 채택할까?"
USER_STATEMENT = "엉엉"
KINDS = {"partial", "extension", "none"}


def _review_rows(text):
    result = {}
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != 6 or not all(cells):
            raise ValueError("targeted review row malformed")
        identity, message, reference, coordinate, decision, reason = cells
        match = re.fullmatch(r"`([^`]+)` \((train|validation)/(partial|extension|none)\)", identity)
        pos = re.fullmatch(r"`([^`]+)` \(절 (\d+), \[(\d+),(\d+)\)\)", coordinate)
        if not match or not pos or decision not in ("**not_exact**", "**hold**"):
            raise ValueError("targeted review identity, coordinate or label differs")
        pid, intent, kind = match.groups()
        quote, ci, start, end = pos.groups()
        if pid in result or not quote.strip() or quote != quote.strip():
            raise ValueError("targeted review duplicate or blank quote")
        result[pid] = {
            "assigned_intent": intent,
            "structural_type": kind,
            "user_message": message,
            "reference_display": reference,
            "quote": quote,
            "clause_index": int(ci),
            "start": int(start),
            "end": int(end),
            "decision": decision.strip("*"),
            "reason": reason,
        }
    if len(result) != 89:
        raise ValueError("targeted review row count differs")
    return result


def _pin_check(inputs, review_text):
    if set(inputs) != set(PINS) or any(
        _sha(_canonical(inputs[k])) != p[2] for k, p in PINS.items()
    ):
        raise ValueError("targeted adoption canonical input differs")
    if _sha(review_text.encode("utf-8")) != REVIEW_SHA256:
        raise ValueError("targeted adoption review hash differs")


def _coordinate(row):
    return tuple(row[k] for k in ("clause_index", "start", "end"))


def _surface(row):
    return row["case_id"], row["clause_index"], row["quote"].rstrip(".?!。")


def _summary(rows):
    return {
        intent: dict(Counter(p["adopted_decision"] for p in rows if p["assigned_intent"] == intent))
        for intent in ("train", "validation")
    }


def build(inputs, review_text):
    """Validate the newly adopted rows against pinned provenance and coordinates."""
    _pin_check(inputs, review_text)
    source, audit, previous, draft = (inputs[k] for k in ("source", "audit", "previous", "draft"))
    if (
        previous["source_sha256"] != PINS["source"][1]
        or previous["audit_sha256"] != PINS["audit"][1]
        or audit["source_sha256"] != PINS["source"][1]
        or draft["source_sha256"] != PINS["source"][1]
        or draft["coordinate_snapshot_sha256"] != PINS["audit"][1]
        or draft["previous_adopted_candidate_sha256"] != PINS["previous"][1]
        or len(previous["proposals"]) != 76
        or previous["summary"]["adopted_not_exact"] != 21
        or previous["summary"]["adopted_hold"] != 55
        or not previous["user_review_completed"]
        or draft["approved_new_negative_candidates"] != 0
        or draft["review_recommendation_counts"] != {"not_exact": 32, "hold": 57}
        or any(obj["training_authorized"] is not False for obj in (source, audit, previous, draft))
    ):
        raise ValueError("targeted adoption provenance or release scope differs")
    reviews = _review_rows(review_text)
    cases = {c["id"]: c for c in source["cases"]}
    coordinates = {r["case_id"]: r for r in audit["rows"]}
    if len(cases) != 306 or len(coordinates) != 306 or set(cases) != set(coordinates):
        raise ValueError("targeted adoption case coverage differs")
    prior_ids = {p["candidate_id"] for p in previous["proposals"]}
    prior_coords = {(p["case_id"], _coordinate(p)) for p in previous["proposals"]}
    prior_surfaces = {_surface(p) for p in previous["proposals"]}
    if len(prior_ids) != 76 or len(prior_coords) != 76:
        raise ValueError("prior candidate identity or coordinate duplicates")
    adopted, ids, seen_coords, seen_roots_by_kind = [], set(), set(), set()
    counts = Counter()
    for p in draft["proposals"]:
        pid, cid = p["candidate_id"], p["case_id"]
        case, row = cases[cid], coordinates[cid]
        reviewed = reviews[pid]
        decision, kind = p["suggested_review_decision"], p["structural_type"]
        coord = _coordinate(p)
        ci, start, end = coord
        clauses = split_clauses(case["user_message"])
        refs = {r["id"]: r for r in case["references"]}
        ref_id = p["adopted_reference_id"]
        ref = refs.get(ref_id)
        anchor = _coordinate(ref) if ref is not None else None
        ref_display = (
            "구체 위험 없음" if ref is None else f"`{ref['quote']}` ({ref['occurrence_status']})"
        )
        match = re.fullmatch(re.escape(cid) + r"-V2-P(\d{3})", pid)
        if (
            pid in ids
            or pid in prior_ids
            or (cid, coord) in seen_coords
            or (cid, coord) in prior_coords
            or _surface(p) in prior_surfaces
            or (case["root_id"], kind) in seen_roots_by_kind
            or not match
            or not 1 <= int(match[1]) <= MAX_CANDIDATES
            or not all(type(v) is int for v in coord)
            or not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or clauses[ci - 1][start:end] != p["quote"]
            or not p["quote"].strip()
            or p["quote"] != p["quote"].strip()
            or anchor == coord
            or (
                ref is not None
                and ci == ref["clause_index"]
                and p["quote"].rstrip(".?!。") == ref["quote"].rstrip(".?!。")
            )
            or p["root_id"] != case["root_id"]
            or p["assigned_intent"] != case["assigned_intent"]
            or p["source_notice_number"] != case["source_notice_number"]
            or case["independent_split_status"] != "provisional_assignment_only"
            or case["training_eligible"] is not False
            or case["training_authorized"] is not False
            or p["semantic_label"] is not None
            or p["review_status"] != "pending_user_review"
            or p["training_eligible"] is not False
            or p["candidate_selection_eligible"] is not False
            or decision not in ("not_exact", "hold")
            or kind not in KINDS
            or any(
                p[k] != reviewed[k]
                for k in (
                    "assigned_intent",
                    "structural_type",
                    "quote",
                    "clause_index",
                    "start",
                    "end",
                )
            )
            or reviewed["decision"] != decision
            or reviewed["reason"] != p["suggested_review_reason"]
            or reviewed["user_message"] != case["user_message"]
            or reviewed["reference_display"] != ref_display
            or row["message_sha256"] != _sha(case["user_message"].encode("utf-8"))
            or (ref_id is None) != (not refs)
            or (ref is None) != (kind == "none")
            or p["reference_occurrence"]
            != (ref["occurrence_status"] if ref is not None else "none")
        ):
            raise ValueError(
                "targeted adoption candidate identity, coordinate, disjointness or decision differs"
            )
        if anchor is not None and (
            ci != anchor[0]
            or not (
                (kind == "partial" and anchor[1] <= start < end <= anchor[2])
                or (kind == "extension" and start <= anchor[1] < anchor[2] <= end)
            )
        ):
            raise ValueError("targeted adoption geometry differs")
        lattice = row["baseline_generated"] + row["v2_appended"]
        if int(match[1]) > len(lattice) or tuple(lattice[int(match[1]) - 1]) != coord:
            raise ValueError("targeted adoption candidate is not original visible coordinate")
        ids.add(pid)
        seen_coords.add((cid, coord))
        seen_roots_by_kind.add((case["root_id"], kind))
        counts[decision] += 1
        adopted.append(
            {
                **deepcopy(p),
                "semantic_label": "not_exact" if decision == "not_exact" else None,
                "review_status": "adopted_not_exact" if decision == "not_exact" else "adopted_hold",
                "candidate_selection_eligible": decision == "not_exact",
                "adopted_decision": decision,
            }
        )
    if (
        ids != set(reviews)
        or counts != {"not_exact": 32, "hold": 57}
        or len({p["root_id"] for p in adopted}) != 68
    ):
        raise ValueError("targeted adoption counts differ")
    cumulative = deepcopy(previous["proposals"]) + adopted
    total = Counter(p["adopted_decision"] for p in cumulative)
    if total != {"not_exact": 53, "hold": 112}:
        raise ValueError("targeted cumulative decision counts differ")
    return {
        "scope": "user_adopted_bulk_targeted_boundary_negative_and_hold_cumulative_no_training_release",
        "adoption": {
            "user_question": USER_QUESTION,
            "user_statement": USER_STATEMENT,
            "decision_date": "2026-12-11",
            "input_sha256": {k: p[1] for k, p in PINS.items()},
            "review_sha256": REVIEW_SHA256,
        },
        "source_sha256": PINS["source"][1],
        "audit_sha256": PINS["audit"][1],
        "previous_adopted_candidate_sha256": PINS["previous"][1],
        "draft_sha256": PINS["draft"][1],
        "summary": {
            "adopted_candidates": 165,
            "adopted_not_exact": 53,
            "adopted_hold": 112,
            "previous_adopted_candidates": 76,
            "new_adopted_candidates": 89,
            "new_adopted_not_exact": 32,
            "new_adopted_hold": 57,
            "new_distinct_root_count": 68,
            "new_by_intent": _summary(adopted),
            "by_intent": _summary(cumulative),
            "existing_gold_reference_count_unchanged": source["summary"]["references"],
            "new_positive_references": 0,
            "training_eligible_candidates": 0,
        },
        "proposals": cumulative,
        "source_independence_established": False,
        "model_score_based_hard_negative_mining": False,
        "user_review_completed": True,
        "training_authorized": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def load_adopted():
    inputs = {k: json.loads(_pinned(path, digest)) for k, (path, digest, _) in PINS.items()}
    return build(inputs, _pinned(REVIEW, REVIEW_SHA256).decode("utf-8"))


def artifact_bytes(ledger):
    return (json.dumps(ledger, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    publish_bytes(args.output, artifact_bytes(load_adopted()))


if __name__ == "__main__":
    main()
