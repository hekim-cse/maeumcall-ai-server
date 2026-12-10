"""Adopt the 95 reviewed acquisition-pilot candidate-pair decisions.

The 59 not_exact labels are exact-boundary negatives, not evidence of no
hazard. The 36 held proposals and four nonvisible accepted anchors remain
excluded from selection labels. Preserve the original ledger and frozen
candidate geometry; no model call or training authorization.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_acq_review as acq
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes

V1 = acq.OUTPUT
V1_SHA256 = "3f241ac188f953177db59a2df37a48199825b793aa29f68eae89798dc466b995"
DECISION_REVIEW = acq.PROPOSAL_REVIEW
DECISION_SHA256 = "538840fe85f8ca59d9f6f9aa892850a585e19d94a5b4958ec7db0c22d2dc4f41"
OUTPUT = DATA / "as-safety-span-acquisition-pilot-adopted.v2.json"
USER_STATEMENT = (
    "59개 음성·36개 보류 전부 제안대로 채택 ㄱㄱ. 기존 정답 유지하고 원장·분할 갱신, "
    "README·노션 기록부터 PR 리뷰·CI·병합까지 한 번에 진행해줘. 그다음 Candidate Recall 개선하자. "
    "서브 에이전트도 활용하고!!"
)
DECISIONS = {"not_exact": 59, "hold": 36}
ABSENT_IDS = ["AT05-E01", "AT10-E01", "AT11-E02", "AV03-E01"]
TYPE_NAMES = {
    "same_end_extended": "동일 끝 확장",
    "same_end_truncated": "동일 끝 축소",
    "other_end_extended": "다른 끝 확장",
    "other_end_truncated": "다른 끝 축소",
    "no_event_control": "무사건 대조",
    "context_control": "문맥 대조",
}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pinned(path, digest):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("pilot decision input must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != digest:
        raise ValueError("pilot decision input hash differs")
    return raw.decode("utf-8")


def _decision_rows(text):
    rows = {}
    for line in text.splitlines():
        if not re.match(r"^\| A[TV]\d{2}-NP\d{2} \|", line):
            continue
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != 6 or not all(cells):
            raise ValueError("pilot decision table row differs")
        pid, anchor, coords, kind, judgment, reason = cells
        match = re.fullmatch(r"(\d+)절 `([^`]+)`", anchor)
        offset = re.fullmatch(r"(\d+)–(\d+)", coords)
        if (
            pid in rows
            or not match
            or not match[2].strip()
            or not offset
            or judgment not in DECISIONS
        ):
            raise ValueError("pilot decision geometry or verdict differs")
        rows[pid] = {
            "clause_index": int(match[1]),
            "quote": match[2],
            "start": int(offset[1]),
            "end": int(offset[2]),
            "kind": kind,
            "decision": judgment,
            "reason": reason,
        }
    if Counter(row["decision"] for row in rows.values()) != DECISIONS:
        raise ValueError("pilot decision table counts differ")
    return rows


def _build(v1, decisions):
    if (
        [case["id"] for case in v1["cases"]] != acq.IDS
        or v1["adoption"]["semantic_independence_established"] is not False
        or v1["adoption"]["complete_event_inventory_established"] is not False
        or v1["adoption"]["training_authorized"] is not False
        or v1["adoption"]["training_executed"] is not False
    ):
        raise ValueError("pilot predecessor scope differs")
    seen = set()
    keys = set()
    absent = []
    occurrence_counts = Counter()
    counts = Counter()
    for case in v1["cases"]:
        if (
            case["review_status"] != "adopted"
            or case["complete_event_inventory_established"] is not False
            or case["message_sha256"] != _sha(case["user_message"].encode("utf-8"))
        ):
            raise ValueError("pilot predecessor case state differs")
        clauses = split_clauses(case["user_message"])
        refs = set()
        for ref in case["references"]:
            key = acq._anchor(ref, clauses)
            rid = ref["reference_id"]
            if (
                key in refs
                or rid in seen
                or ref["semantic_label"] != "exact"
                or ref["review_status"] != "adopted"
            ):
                raise ValueError("pilot accepted reference differs")
            seen.add(rid)
            refs.add(key)
            if ref["lattice_membership"] == "visible" and ref["training_eligible"] is True:
                counts["visible"] += 1
            elif ref["lattice_membership"] == "absent" and ref["training_eligible"] is False:
                absent.append(rid)
            else:
                raise ValueError("pilot reference eligibility differs")
            occurrence_counts[ref["occurrence"]] += 1
        proposal_coords = set()
        for proposal in case["candidate_review_proposals"]:
            key = acq._anchor(proposal, clauses)
            pid = proposal["proposal_id"]
            if (
                pid in seen
                or pid not in decisions
                or key in refs
                or key in proposal_coords
                or proposal["review_status"] != "unreviewed"
                or proposal["semantic_label"] is not None
                or proposal["training_eligible"] is not False
            ):
                raise ValueError("pilot predecessor proposal differs")
            row = decisions[pid]
            expected_reason = proposal["review_judgment_reason"]
            overlaps = ", ".join(proposal["overlapping_reference_ids"])
            if overlaps:
                expected_reason += f" ({overlaps})"
            if (
                any(row[k] != proposal[k] for k in ("clause_index", "start", "end", "quote"))
                or row["decision"] != proposal["review_judgment_proposal"]
                or row["kind"] != ", ".join(TYPE_NAMES[k] for k in proposal["selection_types"])
                or row["reason"] != expected_reason
            ):
                raise ValueError("pilot reviewed decision literal differs from predecessor")
            decision = row["decision"]
            if decision not in DECISIONS:
                raise ValueError("pilot reviewed decision unknown")
            if (
                proposal["overlapping_other_event_ids"]
                or proposal["overlaps_multiple_adopted_events"]
                or set(proposal["overlapping_reference_ids"]).intersection(ABSENT_IDS)
            ) and decision != "hold":
                raise ValueError("pilot alternative or other-event overlap must remain held")
            proposal.update(
                review_status="held" if decision == "hold" else "adopted",
                semantic_label=None if decision == "hold" else "not_exact",
                training_eligible=decision == "not_exact",
                decision_review_decision=decision,
                decision_review_reason=proposal["review_judgment_reason"],
            )
            proposal_coords.add(key)
            seen.add(pid)
            keys.add(pid)
            counts[decision] += 1
    if (
        keys != set(decisions)
        or counts != {**DECISIONS, "visible": 16}
        or absent != ABSENT_IDS
        or occurrence_counts != acq.STATES
        or sum(not c["references"] for c in v1["cases"]) != 6
    ):
        raise ValueError("pilot adoption totals differ")
    v1["scope"] = "acquisition_pilot_24_user_adopted_development_candidate_pairs_reviewed"
    v1["adoption"].update(
        negative_candidate_labels_adopted=59,
        negative_review={
            "previous_adoption_path": V1.relative_to(ROOT).as_posix(),
            "previous_adoption_sha256": V1_SHA256,
            "review_path": DECISION_REVIEW.relative_to(ROOT).as_posix(),
            "review_sha256": DECISION_SHA256,
            "user_statement": USER_STATEMENT,
            "decision_counts": DECISIONS.copy(),
            "absent_reference_ids_preserved": ABSENT_IDS.copy(),
            "label_scope": "explicit_reviewed_exact_candidate_boundary_pairs_only",
            "negative_label_means_no_hazard": False,
            "unlisted_candidates_are_negative": False,
            "alternative_anchors_auto_adopted": False,
        },
    )
    v1["historical_v1_summary"] = v1["summary"]
    v1["summary"] = {
        **v1["summary"],
        "unreviewed_distinct_candidate_proposals": 0,
        "reviewed_distinct_candidate_proposals": 95,
        "adopted_negative": 59,
        "held_candidates": 36,
    }
    return v1


def load_acq_adopted_v2(v1_path=V1, decision_path=DECISION_REVIEW):
    return _build(
        json.loads(_pinned(v1_path, V1_SHA256)),
        _decision_rows(_pinned(decision_path, DECISION_SHA256)),
    )


def adoption_bytes(result=None):
    return (
        json.dumps(
            load_acq_adopted_v2() if result is None else result, ensure_ascii=False, indent=2
        )
        + "\n"
    ).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = load_acq_adopted_v2()
    data = adoption_bytes(result)
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("pilot successor ledger differs")
    else:
        publish_bytes(OUTPUT, data)
    print(json.dumps({"sha256": _sha(data), **result["summary"]}))


if __name__ == "__main__":
    main()
