"""Freeze adopted bulk exact-coordinate contrast decisions without training release."""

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

DRAFT = ROOT / "evals/structured_nlu/drafts/public_recall_bulk_review_v1"
PINS = {
    "source": (
        DATA / "as-safety-public-recall-bulk-adopted.v1.json",
        "13a2b50cb2492fba5ddec9ac5e795c6f10b2bf0d4811c36471020ba4e1193dd6",
        "ca5f661940229196c184e3cca5ef98da8c7a9cdac72e10a22a6997888bf6d71f",
    ),
    "audit": (
        ROOT
        / "evals/structured_nlu/results/as-safety-public-recall-bulk-candidate-audit-development.v1.json",
        "b6c811d657d5b4476a277852aebc1f86b113b3922dddd9ec6f3e64c7c2384929",
        "841e2aa7b14063c6b22d59e3f213f5abdbdc767a6f258b3849a330334d622331",
    ),
    "draft": (
        DRAFT / "candidate-contrast-review.v1.json",
        "43b7c60135114c3cf8b4fc5fa709c56850f70b0d01d1cefd32a1f6df4926241a",
        "e8291ca411df02f79069bde1019aa9f709db0313afe6235fdf07deb785b31125",
    ),
}
REVIEW = ROOT / "docs/portfolio/nlu_safety_public_recall_bulk_candidate_review.md"
REVIEW_SHA256 = "fbf12804cf71e8a3c8de961987e48ef75431f02f52eaa1016a60d13678f486d0"
OUTPUT = DATA / "as-safety-public-recall-bulk-candidate-adopted.v1.json"
USER_QUESTION = "음성 후보 21개와 보류 후보 55개를 모두 제안대로 채택할까?"
USER_STATEMENT = "웅웅"


def _review_rows(text):
    result = {}
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != 6 or not all(cells):
            raise ValueError("candidate decision review row malformed")
        identity, message, reference, coordinate, decision, reason = cells
        identity_match = re.fullmatch(r"`([^`]+)` \((train|validation)\)", identity)
        coord_match = re.fullmatch(r"`([^`]+)` \(절 (\d+), \[(\d+),(\d+)\)\)", coordinate)
        if not identity_match or not coord_match or decision not in ("**not_exact**", "**hold**"):
            raise ValueError("candidate decision review identity, coordinate or label differs")
        candidate_id, intent = identity_match.groups()
        quote, ci, start, end = coord_match.groups()
        if candidate_id in result or not quote.strip() or quote != quote.strip():
            raise ValueError("candidate decision review duplicate or blank quote")
        result[candidate_id] = {
            "assigned_intent": intent,
            "user_message": message,
            "reference_display": reference,
            "quote": quote,
            "clause_index": int(ci),
            "start": int(start),
            "end": int(end),
            "decision": decision.strip("*"),
            "reason": reason,
        }
    if len(result) != 76:
        raise ValueError("candidate decision review coverage differs")
    return result


def _require_pins(inputs, review_text):
    if set(inputs) != set(PINS):
        raise ValueError("candidate adoption inputs differ")
    if any(_sha(_canonical(inputs[key])) != pin[2] for key, pin in PINS.items()):
        raise ValueError("candidate adoption canonical input differs")
    if _sha(review_text.encode("utf-8")) != REVIEW_SHA256:
        raise ValueError("candidate adoption review hash differs")


def build(inputs, review_text):
    """Adopt exactly the reviewed sample, preserving all existing positive coordinates."""
    _require_pins(inputs, review_text)
    source, audit, draft = (inputs[key] for key in ("source", "audit", "draft"))
    if (
        draft["source_sha256"] != PINS["source"][1]
        or draft["audit_sha256"] != PINS["audit"][1]
        or audit["source_sha256"] != PINS["source"][1]
        or draft["review_recommendation_counts"] != {"not_exact": 21, "hold": 55}
        or any(obj["training_authorized"] is not False for obj in (source, audit, draft))
        or draft["approved_new_negative_candidates"] != 0
        or source["summary"]["approved_negative_count"] != 0
    ):
        raise ValueError("candidate adoption source provenance or release scope differs")
    reviews = _review_rows(review_text)
    cases = {case["id"]: case for case in source["cases"]}
    rows = {row["case_id"]: row for row in audit["rows"]}
    if (
        len(cases) != len(source["cases"])
        or set(cases) != set(rows)
        or len(rows) != len(audit["rows"])
    ):
        raise ValueError("candidate adoption case coverage differs")
    proposals, ids, seen_coords = [], set(), set()
    counts = Counter()
    by_intent = {"train": Counter(), "validation": Counter()}
    for p in draft["proposals"]:
        pid, cid = p["candidate_id"], p["case_id"]
        case, row = cases[cid], rows[cid]
        reviewed = reviews[pid]
        decision = p["suggested_review_decision"]
        coord = tuple(p[k] for k in ("clause_index", "start", "end"))
        ci, start, end = coord
        clauses = split_clauses(case["user_message"])
        match = re.fullmatch(re.escape(cid) + r"-V2-P(\d{3})", pid)
        refs = {r["id"]: r for r in case["references"]}
        ref_coords = {tuple(r[k] for k in ("clause_index", "start", "end")) for r in refs.values()}
        ref_id = p["adopted_reference_id"]
        ref_display = (
            "구체 위험 없음"
            if ref_id is None
            else f"`{refs[ref_id]['quote']}` ({refs[ref_id]['occurrence_status']})"
        )
        if (
            pid in ids
            or (cid, coord) in seen_coords
            or not match
            or not 1 <= int(match[1]) <= MAX_CANDIDATES
            or not all(type(n) is int for n in coord)
            or not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or clauses[ci - 1][start:end] != p["quote"]
            or not p["quote"].strip()
            or p["quote"] != p["quote"].strip()
            or coord in ref_coords
            or p["root_id"] != case["root_id"]
            or p["assigned_intent"] != case["assigned_intent"]
            or p["source_notice_number"] != case["source_notice_number"]
            or case["independent_split_status"] != "provisional_assignment_only"
            or case["training_authorized"] is not False
            or case["training_eligible"] is not False
            or p["semantic_label"] is not None
            or p["review_status"] != "pending_user_review"
            or p["candidate_selection_eligible"] is not False
            or p["training_eligible"] is not False
            or decision not in ("not_exact", "hold")
            or any(
                p[k] != reviewed[k]
                for k in ("assigned_intent", "quote", "clause_index", "start", "end")
            )
            or reviewed["decision"] != decision
            or reviewed["reason"] != p["suggested_review_reason"]
            or reviewed["user_message"] != case["user_message"]
            or reviewed["reference_display"] != ref_display
            or (ref_id is None) != (not refs)
            or row["message_sha256"] != _sha(case["user_message"].encode("utf-8"))
        ):
            raise ValueError(
                "reviewed candidate identity, exact coordinate, decision or hold differs"
            )
        lattice = row["baseline_generated"] + row["v2_appended"]
        if int(match[1]) > len(lattice) or tuple(lattice[int(match[1]) - 1]) != coord:
            raise ValueError("reviewed candidate is not the original visible coordinate")
        ids.add(pid)
        seen_coords.add((cid, coord))
        counts[decision] += 1
        by_intent[case["assigned_intent"]][decision] += 1
        proposals.append(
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
        or counts != {"not_exact": 21, "hold": 55}
        or len({p["case_id"] for p in proposals}) != 48
        or len({p["root_id"] for p in proposals}) != 48
    ):
        raise ValueError("candidate adoption coverage or count differs")
    return {
        "scope": "user_adopted_bulk_boundary_negative_and_hold_decisions_no_training_release",
        "adoption": {
            "user_question": USER_QUESTION,
            "user_statement": USER_STATEMENT,
            "decision_date": "2026-12-11",
            "input_sha256": {key: pin[1] for key, pin in PINS.items()},
            "review_sha256": REVIEW_SHA256,
        },
        "source_sha256": PINS["source"][1],
        "audit_sha256": PINS["audit"][1],
        "draft_sha256": PINS["draft"][1],
        "summary": {
            "adopted_candidates": 76,
            "adopted_not_exact": 21,
            "adopted_hold": 55,
            "distinct_case_count": 48,
            "distinct_root_count": 48,
            "by_intent": {k: dict(v) for k, v in by_intent.items()},
            "existing_gold_reference_count_unchanged": source["summary"]["references"],
            "new_positive_references": 0,
            "training_eligible_candidates": 0,
        },
        "proposals": proposals,
        "source_independence_established": False,
        "model_score_based_hard_negative_mining": False,
        "user_review_completed": True,
        "training_authorized": False,
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
    }


def load_adopted():
    inputs = {key: json.loads(_pinned(path, digest)) for key, (path, digest, _) in PINS.items()}
    review_text = _pinned(REVIEW, REVIEW_SHA256).decode("utf-8")
    return build(inputs, review_text)


def artifact_bytes(ledger):
    return (json.dumps(ledger, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    publish_bytes(args.output, artifact_bytes(load_adopted()))


if __name__ == "__main__":
    main()
