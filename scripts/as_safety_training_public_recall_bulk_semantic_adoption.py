"""Freeze semantic sufficiency review separately from strict coordinate labels."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_public_recall_adoption import _canonical, _pinned, _sha
from scripts.as_safety_training_public_recall_bulk_candidate_adoption import PINS as INITIAL_PINS
from scripts.as_safety_training_public_recall_bulk_candidate_adoption_v2 import (
    PINS as TARGETED_PINS,
)

DRAFT = ROOT / "evals/structured_nlu/drafts/public_recall_bulk_review_v1"
PINS = {
    "source": INITIAL_PINS["source"],
    "audit": INITIAL_PINS["audit"],
    "initial": INITIAL_PINS["draft"],
    "targeted": TARGETED_PINS["draft"],
    "adopted_cumulative_v2": (
        DATA / "as-safety-public-recall-bulk-candidate-adopted.v2.json",
        "257390f4b35db5a128ff4bb6cfbca4d7f73d304e28e85c99461b0b2fe48abff7",
        "f2197a6d391f75e672a4008812ec95587227734f970a5be0d6a08f75ae4d38cd",
    ),
    "draft": (
        DRAFT / "semantic-alternative-review.v1.json",
        "9a610124e77ed156893f21bd77140d34fcb5242292042fb4614dc7b9459b1cf3",
        "c65a0ead9bbe1510bd2ee9a851c1710dcfd0af1fc06a418468cfe4c5db4013ca",
    ),
}
REVIEW = ROOT / "docs/portfolio/nlu_safety_public_recall_bulk_semantic_alternative_review.md"
REVIEW_SHA256 = "38eb75d9601984559e6b9b5118b74b94c697386b9663df9a8c220356839e98b8"
OUTPUT = DATA / "as-safety-public-recall-bulk-semantic-adopted.v1.json"
USER_QUESTION = "의미 충분 14개, 불충분 7개, 보류 3개를 모두 제안대로 채택할까?"
USER_STATEMENT = "웅ㅇ웅 ㄱㄱ"
EXPECTED = {
    "semantic_sufficient_alternative": 14,
    "insufficient_for_full_anchor": 7,
    "remain_uncertain": 3,
}


def _review_rows(text):
    result = {}
    for line in text.splitlines():
        if not re.match(r"^\| SA\d{2} /", line):
            continue
        cells = [c.strip() for c in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != 6 or not all(cells):
            raise ValueError("semantic review row malformed")
        identity, message, reference, coordinate, decision, reason = cells
        match = re.fullmatch(r"(SA\d{2}) / `([^`]+)` \((train|validation)\)", identity)
        pos = re.fullmatch(r"`([^`]+)` \(절 (\d+), \[(\d+),(\d+)\)\)", coordinate)
        decision_match = re.fullmatch(r"\*\*([^*]+)\*\*", decision)
        if not match or not pos or not decision_match or decision_match[1] not in EXPECTED:
            raise ValueError("semantic review identity, coordinate or decision differs")
        rid, pid, intent = match.groups()
        quote, ci, start, end = pos.groups()
        if rid in result or not quote.strip() or quote != quote.strip():
            raise ValueError("semantic review duplicate or blank quote")
        result[rid] = {
            "candidate_id": pid,
            "assigned_intent": intent,
            "user_message": message,
            "reference_display": reference,
            "quote": quote,
            "coordinate": {"clause_index": int(ci), "start": int(start), "end": int(end)},
            "decision": decision_match[1],
            "reason": reason,
        }
    if list(result) != [f"SA{i:02}" for i in range(1, 25)]:
        raise ValueError("semantic review row coverage differs")
    return result


def _require_pins(inputs, text):
    if set(inputs) != set(PINS) or any(
        _sha(_canonical(inputs[k])) != pin[2] for k, pin in PINS.items()
    ):
        raise ValueError("semantic adoption canonical input differs")
    if _sha(text.encode("utf-8")) != REVIEW_SHA256:
        raise ValueError("semantic adoption review hash differs")


def _keyed(rows, field):
    result = {row[field]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("semantic adoption duplicate source row")
    return result


def build(inputs, review_text):
    """Review metadata is distinct from every strict positive or negative coordinate."""
    _require_pins(inputs, review_text)
    source, audit, cumulative, draft = (
        inputs[k] for k in ("source", "audit", "adopted_cumulative_v2", "draft")
    )
    expected_provenance = {
        k: {"path": PINS[k][0].relative_to(ROOT).as_posix(), "sha256": PINS[k][1]}
        for k in ("source", "initial", "targeted", "adopted_cumulative_v2")
    }
    if (
        draft["pinned_inputs"] != expected_provenance
        or cumulative["source_sha256"] != PINS["source"][1]
        or cumulative["audit_sha256"] != PINS["audit"][1]
        or audit["source_sha256"] != PINS["source"][1]
        or cumulative["summary"]["adopted_candidates"] != 165
        or cumulative["summary"]["adopted_not_exact"] != 53
        or cumulative["summary"]["adopted_hold"] != 112
        or cumulative["user_review_completed"] is not True
        or draft["user_review_completed"] is not False
        or draft["approved_semantic_alternatives"] != 0
        or draft["existing_labels_changed"] is not False
        or draft["proposal_counts"] != EXPECTED
        or any(
            obj["training_authorized"] is not False for obj in (source, audit, cumulative, draft)
        )
    ):
        raise ValueError("semantic adoption input provenance or label scope differs")
    review = _review_rows(review_text)
    cases = _keyed(source["cases"], "id")
    audit_rows = _keyed(audit["rows"], "case_id")
    initial = _keyed(inputs["initial"]["proposals"], "candidate_id")
    targeted = _keyed(inputs["targeted"]["proposals"], "candidate_id")
    adopted = _keyed(cumulative["proposals"], "candidate_id")
    holds = {pid: p for pid, p in adopted.items() if p["adopted_decision"] == "hold"}
    hold_scope = draft["all_existing_held_scope"]
    if (
        len(cases) != 306
        or set(audit_rows) != set(cases)
        or len(initial) != 76
        or len(targeted) != 89
        or set(initial) & set(targeted)
        or set(adopted) != set(initial) | set(targeted)
        or len(holds) != 112
        or len({p["root_id"] for p in holds.values()}) != 69
        or hold_scope["candidate_count"] != len(holds)
        or hold_scope["sorted_candidate_id_sha256"] != _sha(_canonical(sorted(holds)))
        or hold_scope["unreviewed_in_this_stage_count"] != 88
    ):
        raise ValueError("semantic adoption source and hold coverage differs")
    result, seen_ids, seen_cases, seen_roots = [], set(), set(), set()
    counts, by_intent = Counter(), {"train": Counter(), "validation": Counter()}
    for row in draft["rows"]:
        rid, pid, cid = row["review_id"], row["candidate_id"], row["case_id"]
        h = holds[pid]
        c, lattice = cases[cid], audit_rows[cid]
        old = (initial | targeted)[pid]
        reviewed = review[rid]
        coords = row["coordinate"]
        ci, start, end = (coords[k] for k in ("clause_index", "start", "end"))
        clauses = split_clauses(c["user_message"])
        refs = _keyed(c["references"], "id")
        ref_id = row["reference_id"]
        ref = refs.get(ref_id)
        ref_display = (
            "구체 위험 없음" if ref is None else f"`{ref['quote']}` ({ref['occurrence_status']})"
        )
        decision = row["proposed_semantic_decision"]
        candidate_number = re.fullmatch(re.escape(cid) + r"-V2-P(\d{3})", pid)
        if (
            rid not in review
            or pid in seen_ids
            or cid in seen_cases
            or c["root_id"] in seen_roots
            or row["source_hold_batch"] != ("initial" if pid in initial else "targeted")
            or old["suggested_review_decision"] != "hold"
            or h["semantic_label"] is not None
            or h["review_status"] != "adopted_hold"
            or h["candidate_selection_eligible"] is not False
            or h["training_eligible"] is not False
            or row["prior_strict_boundary_status"] != "hold"
            or c["independent_split_status"] != "provisional_assignment_only"
            or c["training_eligible"] is not False
            or c["training_authorized"] is not False
            or cid != h["case_id"]
            or row["root_id"] != c["root_id"]
            or row["root_id"] != h["root_id"]
            or row["assigned_intent"] != c["assigned_intent"]
            or row["assigned_intent"] != h["assigned_intent"]
            or ref_id != h["adopted_reference_id"]
            or (ref_id is None) != (not refs)
            or row["reference_occurrence"] != (ref["occurrence_status"] if ref else "none")
            or (ref is None and decision != "remain_uncertain")
            or set(coords) != {"clause_index", "start", "end"}
            or any(type(v) is not int for v in (ci, start, end))
            or not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or coords != {k: h[k] for k in coords}
            or row["quote"] != h["quote"]
            or row["quote"] != clauses[ci - 1][start:end]
            or not row["quote"].strip()
            or row["quote"] != row["quote"].strip()
            or any(coords == {k: r[k] for k in coords} for r in refs.values())
            or row["semantic_label"] is not None
            or row["review_status"] != "pending_user_review"
            or row["strict_coordinate_label_changed"] is not False
            or row["training_eligible"] is not False
            or decision not in EXPECTED
            or any(
                row[k] != reviewed[k]
                for k in ("candidate_id", "assigned_intent", "quote", "coordinate", "reason")
            )
            or reviewed["user_message"] != c["user_message"]
            or reviewed["reference_display"] != ref_display
            or reviewed["decision"] != decision
            or lattice["message_sha256"] != _sha(c["user_message"].encode("utf-8"))
            or not candidate_number
            or not 1 <= int(candidate_number[1]) <= audit["max_visible_candidates"]
        ):
            raise ValueError("semantic adoption candidate provenance, coordinate or status differs")
        pool = lattice["baseline_generated"] + lattice["v2_appended"]
        if int(candidate_number[1]) > len(pool) or tuple(pool[int(candidate_number[1]) - 1]) != (
            ci,
            start,
            end,
        ):
            raise ValueError("semantic adoption candidate is not frozen visible coordinate")
        seen_ids.add(pid)
        seen_cases.add(cid)
        seen_roots.add(c["root_id"])
        counts[decision] += 1
        by_intent[c["assigned_intent"]][decision] += 1
        result.append(
            {
                **deepcopy(row),
                "semantic_label": decision,
                "adopted_semantic_decision": decision,
                "review_status": "adopted_semantic_review",
                "message_sha256": c["message_sha256"],
            }
        )
    if (
        [row["review_id"] for row in result] != list(review)
        or counts != EXPECTED
        or len(seen_roots) != 24
        or sum(by_intent["train"].values()) != 14
        or sum(by_intent["validation"].values()) != 10
    ):
        raise ValueError("semantic adoption sample or decision counts differ")
    return {
        "scope": "user_adopted_semantic_sufficiency_overlay_no_strict_label_or_training_release",
        "adoption": {
            "user_question": USER_QUESTION,
            "user_statement": USER_STATEMENT,
            "decision_date": "2026-12-11",
            "input_sha256": {k: p[1] for k, p in PINS.items()},
            "review_sha256": REVIEW_SHA256,
        },
        "source_sha256": PINS["source"][1],
        "audit_sha256": PINS["audit"][1],
        "strict_cumulative_candidate_adoption_sha256": PINS["adopted_cumulative_v2"][1],
        "draft_sha256": PINS["draft"][1],
        "definition": deepcopy(draft["definition"]),
        "summary": {
            "adopted_semantic_rows": 24,
            "semantic_sufficient_alternatives": 14,
            "insufficient_for_full_anchor": 7,
            "remain_uncertain": 3,
            "strict_holds_total_unchanged": 112,
            "strict_not_exact_total_unchanged": 53,
            "existing_gold_references_unchanged": 222,
            "untouched_strict_hold_candidates": 88,
            "by_intent": {k: dict(v) for k, v in by_intent.items()},
            "new_strict_positive_labels": 0,
            "new_strict_negative_labels": 0,
            "training_eligible_candidates": 0,
        },
        "rows": result,
        "strict_labels_changed": False,
        "source_independence_established": False,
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
