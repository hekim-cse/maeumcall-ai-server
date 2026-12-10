"""Adopt reviewed ND candidate-pair labels without changing the frozen anchors.

The exact reviewed table determines 98 not_exact candidate-boundary labels and
29 explicitly held candidates. Held candidates and unlisted lattice spans have
no negative label. Preserve the initial ND ledger as the immutable predecessor.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.json_contract import parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_nd_review import OUTPUT as V1

V1_SHA256 = "02148e2397802f6577d0945a479c88958021b850054d40e27bcace9ca325a960"
DECISION_REVIEW = ROOT / "docs/portfolio/nlu_safety_span_nd_negative_decision_review.md"
DECISION_SHA256 = "7d917e01c15150489b9da8db5a32dded6f29e5a552f2ea03299225b75a3d9d0d"
OUTPUT = DATA / "as-safety-span-training-nd-adopted.v2.json"
ORIGINAL_APPROVAL = "전부 채택 ㄱㄱ."
USER_STATEMENT = (
    "ㄱㄱ. 실제 셸 접근 다시 확인해서 음성 98개·보류 29개를 원장에 반영해줘. "
    "ND17 기존 정답 유지하고 서브 에이전트 활용해서 분할 갱신, 테스트, README·노션 기록, "
    "PR 리뷰·CI·병합까지 한 번에 실제로 진행해줘."
)
DECISIONS = {"hold": 29, "not_exact": 98}
ABSENT_ID = "ND17-E01"
HELD_ALTERNATIVE_ID = "ND17-NP01"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pinned(path, expected):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("pinned source must not be a symlink")
    raw = path.read_bytes()
    if _sha(raw) != expected:
        raise ValueError("pinned ND adoption source hash differs")
    return raw.decode("utf-8")


def _decision_rows(text):
    section = None
    decisions = {}
    for line in text.splitlines():
        if line == "## 보류 제안 29개":
            section = "hold"
        elif line == "## not_exact 제안 98개":
            section = "not_exact"
        elif line.startswith("## "):
            section = None
        if not re.match(r"^\| ND\d{2}-NP\d{2} \|", line):
            continue
        if section is None or not line.endswith("|"):
            raise ValueError("ND decision row outside decision table")
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if len(cells) != (3 if section == "hold" else 2) or not all(cells):
            raise ValueError("ND decision table columns differ")
        pid, anchor = cells[:2]
        match = re.fullmatch(r"(\d+)절 `([^`]+)`", anchor)
        if not match or not match[2].strip() or pid in decisions:
            raise ValueError("ND decision row anchor or ID differs")
        decisions[pid] = {
            "decision": section,
            "clause_index": int(match[1]),
            "quote": match[2],
            "reason": cells[2] if section == "hold" else None,
        }
    if Counter(row["decision"] for row in decisions.values()) != DECISIONS:
        raise ValueError("ND decision counts differ")
    return decisions


def _check_anchor(row, clauses):
    index, start, end = (row[key] for key in ("clause_index", "start", "end"))
    if (
        any(type(value) is not int for value in (index, start, end))
        or not 1 <= index <= len(clauses)
        or not 0 <= start < end <= len(clauses[index - 1])
        or row["quote"] != clauses[index - 1][start:end]
        or row["quote_sha256"] != _sha(row["quote"].encode("utf-8"))
    ):
        raise ValueError("ND ledger source candidate anchor differs")
    return index, start, end


def _build(v1, decisions):
    seen = set()
    assigned = Counter()
    identities = set()
    absent = []
    if len(v1["cases"]) != 32 or any(
        case["id"] != f"ND{i:02}" for i, case in enumerate(v1["cases"], 1)
    ):
        raise ValueError("ND original case coverage differs")
    for case in v1["cases"]:
        if (
            case["review_status"] != "adopted"
            or case["complete_event_inventory_established"] is not False
            or case["message_sha256"] != _sha(case["user_message"].encode("utf-8"))
        ):
            raise ValueError("ND original case scope differs")
        clauses = split_clauses(case["user_message"])
        anchor_keys = set()
        for ref in case["references"]:
            key = _check_anchor(ref, clauses)
            rid = ref["reference_id"]
            if key in anchor_keys or rid in identities or ref["semantic_label"] != "exact":
                raise ValueError("ND original reference differs")
            identities.add(rid)
            anchor_keys.add(key)
            if ref["lattice_membership"] == "visible" and ref["training_eligible"] is True:
                assigned["visible_positive"] += 1
            elif ref["lattice_membership"] == "absent" and ref["training_eligible"] is False:
                absent.append(rid)
            else:
                raise ValueError("ND original reference visibility differs")
        proposal_keys = set()
        for proposal in case["candidate_review_proposals"]:
            key = _check_anchor(proposal, clauses)
            pid = proposal["proposal_id"]
            if (
                pid in seen
                or pid in identities
                or pid not in decisions
                or key in anchor_keys
                or key in proposal_keys
                or proposal["review_status"] != "unreviewed"
                or proposal["semantic_label"] is not None
                or proposal["training_eligible"] is not False
            ):
                raise ValueError("ND prior proposal contract differs")
            decision = decisions[pid]
            if (
                decision["clause_index"] != proposal["clause_index"]
                or decision["quote"] != proposal["quote"]
            ):
                raise ValueError("ND review literal candidate differs from v1")
            label = decision["decision"]
            if label not in DECISIONS:
                raise ValueError("unknown ND decision")
            if pid == HELD_ALTERNATIVE_ID and label != "hold":
                raise ValueError("absent ND17 replacement must remain held")
            if proposal["overlapping_other_event_ids"] and label != "hold":
                raise ValueError("ND cross-event candidate may not become negative")
            proposal.update(
                review_status="held" if label == "hold" else "adopted",
                semantic_label=None if label == "hold" else "not_exact",
                training_eligible=label == "not_exact",
                decision_review_decision=label,
                decision_review_reason=decision["reason"],
            )
            seen.add(pid)
            identities.add(pid)
            proposal_keys.add(key)
            assigned[label] += 1
    if (
        seen != set(decisions)
        or assigned != {**DECISIONS, "visible_positive": 26}
        or absent != [ABSENT_ID]
    ):
        raise ValueError("ND adoption totals differ")
    v1["scope"] = "nd32_user_adopted_development_candidate_pairs_with_explicit_negative_review"
    v1["adoption"].update(
        negative_candidate_labels_adopted=98,
        negative_review={
            "previous_adoption_path": V1.relative_to(ROOT).as_posix(),
            "previous_adoption_sha256": V1_SHA256,
            "review_path": DECISION_REVIEW.relative_to(ROOT).as_posix(),
            "review_sha256": DECISION_SHA256,
            "original_user_approval": ORIGINAL_APPROVAL,
            "user_statement": USER_STATEMENT,
            "decision_counts": DECISIONS,
            "absent_reference_id_preserved": ABSENT_ID,
            "held_alternative_id": HELD_ALTERNATIVE_ID,
            "label_scope": "explicit_adopted_exact_candidate_boundary_pairs_only",
            "negative_label_means_no_hazard": False,
            "unlisted_candidates_are_negative": False,
        },
    )
    v1["historical_v1_summary"] = v1["summary"]
    v1["summary"] = {
        **v1["summary"],
        "unreviewed_distinct_candidate_proposals": 0,
        "reviewed_distinct_candidate_proposals": 127,
        "adopted_negative": 98,
        "held_candidates": 29,
    }
    return v1


def load_nd_adopted_v2(v1_path=V1, decision_path=DECISION_REVIEW):
    return _build(
        parse_model_json(_pinned(v1_path, V1_SHA256)),
        _decision_rows(_pinned(decision_path, DECISION_SHA256)),
    )


def adoption_bytes(result=None):
    return (
        json.dumps(load_nd_adopted_v2() if result is None else result, ensure_ascii=False, indent=2)
        + "\n"
    ).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = load_nd_adopted_v2()
    data = adoption_bytes(result)
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise ValueError("ND successor ledger differs")
    else:
        publish_bytes(OUTPUT, data)
    print(json.dumps({"sha256": _sha(data), **result["summary"]}))


if __name__ == "__main__":
    main()
