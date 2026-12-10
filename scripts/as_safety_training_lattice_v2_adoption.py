"""Adopt reviewed v2 additions and record recovered existing anchor availability.

The immutable supplemental ledger never rewrites the three exposed source
ledgers. It records only expressly reviewed candidate-boundary labels and
availability of five already-approved references in the fixed 111 lattice.
No new event inventory, training authorization, model call or sealed-data use.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

from experiments.as_safety_v2.quotes import split_clauses
from scripts import audit_as_safety_event_lattice_v2 as audit
from scripts.as_safety_training_adoption import DATA, ROOT
from scripts.as_safety_training_artifact_io import publish_bytes

DRAFT = ROOT / "evals/structured_nlu/drafts/as-safety-event-lattice-v2-candidate-review.v1.json"
DRAFT_SHA256 = "d6bc3fa16fa9ed8e29a4828d587dc071de0b9111e12351134d8606cc2216cd67"
REVIEW = ROOT / "docs/portfolio/nlu_safety_span_lattice_v2_candidate_review.md"
REVIEW_SHA256 = "ea975e2cbb6540e765a7058ed0dbf73279660aa0bf0f798ac121a5e2fc2e8211"
AUDIT_SHA256 = "93f3409293b6d82892deb9d6861d64dc46892577d5f3a2b913e77404e5514857"
OUTPUT = DATA / "as-safety-event-lattice-v2-candidate-adopted.v1.json"
USER_STATEMENT = (
    "음성 235개·보류 69개 전부 제안대로 채택 ㄱㄱ. 기존 정답 유지하고 Hard Negative Mining 기반 학습 데이터 갱신, "
    "의미 중복·라벨 충돌·분할 독립성 검증부터 README·노션 기록, PR 리뷰·CI·병합까지 한 번에 진행해줘. "
    "서브 에이전트도 활용하고!!"
)
COUNTS = {"not_exact": 235, "hold": 69}
DATASET_COUNTS = {
    "TR": {"not_exact": 112, "hold": 16},
    "ND": {"not_exact": 75, "hold": 8},
    "ACQ": {"not_exact": 48, "hold": 45},
}
RECOVERED_IDS = ("ND17-E01", "AT05-E01", "AT10-E01", "AT11-E02", "AV03-E01")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pinned(path, digest):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("lattice review input must not be a symlink")
    data = path.read_bytes()
    if _sha(data) != digest:
        raise ValueError(f"lattice review input hash differs: {path.name}")
    return data


def _review_rows(text):
    rows, recovered = {}, {}
    for line in text.splitlines():
        if re.match(r"^\| (TR\d{3}|ND\d{2}|A[TV]\d{2})-LV2-P\d{3} \|", line):
            cells = [part.strip() for part in line[1:-1].split("|")]
            if not line.endswith("|") or len(cells) != 6 or not all(cells):
                raise ValueError("candidate review table row differs")
            rid, coords, quoted, relation, decision, reason = cells
            position = re.fullmatch(r"(\d+)절 (\d+)–(\d+)", coords)
            quote = re.fullmatch(r"`([^`]+)`", quoted)
            if (
                rid in rows
                or not position
                or not quote
                or not quote[1].strip()
                or decision not in COUNTS
            ):
                raise ValueError("candidate review table geometry or decision differs")
            rows[rid] = {
                "position": tuple(int(value) for value in position.groups()),
                "quote": quote[1],
                "decision": decision,
                "reason": reason,
                "relation": relation,
            }
        elif any(line.startswith(f"| {rid} |") for rid in RECOVERED_IDS):
            cells = [part.strip() for part in line[1:-1].split("|")]
            if not line.endswith("|") or len(cells) != 4 or not all(cells):
                raise ValueError("recovered reference table row differs")
            rid, cid, coords, quoted = cells
            position = re.fullmatch(r"(\d+)절 (\d+)–(\d+)", coords)
            quote = re.fullmatch(r"`([^`]+)`", quoted)
            if rid in recovered or not re.fullmatch(r"P\d{3}", cid) or not position or not quote:
                raise ValueError("recovered reference table geometry differs")
            recovered[rid] = {
                "candidate_id": cid,
                "position": tuple(int(value) for value in position.groups()),
                "quote": quote[1],
            }
    if (
        Counter(row["decision"] for row in rows.values()) != COUNTS
        or tuple(recovered) != RECOVERED_IDS
    ):
        raise ValueError("review table coverage differs")
    return rows, recovered


def _pos(row):
    return row["clause_index"], row["start"], row["end"]


def _anchor(row, clauses):
    index, start, end = key = _pos(row)
    if (
        any(type(v) is not int for v in key)
        or not 1 <= index <= len(clauses)
        or not 0 <= start < end <= len(clauses[index - 1])
        or row["quote"] != clauses[index - 1][start:end]
        or not row["quote"].strip()
        or row.get("quote_sha256", _sha(row["quote"].encode("utf-8")))
        != _sha(row["quote"].encode("utf-8"))
    ):
        raise ValueError("lattice adoption literal coordinate differs")
    return key


def _relation(candidate, previous):
    if candidate[0] != previous[0] or candidate[1] >= previous[2] or previous[1] >= candidate[2]:
        return None
    if candidate == previous:
        raise ValueError("new candidate exactly matches previous reviewed coordinate")
    if candidate[1] <= previous[1] and candidate[2] >= previous[2]:
        return "strict_superset"
    if candidate[1] >= previous[1] and candidate[2] <= previous[2]:
        return "strict_subset"
    return "partial_overlap"


def _check_overlaps(candidate, reviewed, unresolved):
    pos = _pos(candidate)
    refs, other = [], []
    for label, rid, old, _ in reviewed:
        relation = _relation(pos, old)
        if relation is None:
            continue
        if label == "positive_reference":
            refs.append({"reference_id": rid, "coordinate_relation": relation})
        else:
            other.append(
                {"reviewed_id": rid, "label_scope": label, "coordinate_relation": relation}
            )
    notes = []
    for note in unresolved:
        old = _pos(note)
        # A previous unresolved inventory note may exactly match the new span,
        # but is not an adopted candidate label. Preserve the ambiguity.
        if pos[0] == old[0] and pos[1] < old[2] and old[1] < pos[2]:
            notes.append(
                {k: note[k] for k in ("quote", "clause_index", "start", "end", "decision")}
            )
    if (
        candidate["overlapping_references"] != refs
        or candidate["overlapping_other_reviewed_coordinates"] != other
        or candidate["overlapping_unresolved_inventory_review_spans"] != notes
    ):
        raise ValueError("new candidate overlap provenance differs")
    required_hold = bool(
        refs or notes or any(item["label_scope"] in ("held", "quarantined") for item in other)
    )
    if required_hold != (candidate["proposed_decision"] == "hold"):
        raise ValueError("overlapping unresolved candidate must remain held")
    display = [f"{row['reference_id']}:{row['coordinate_relation']}" for row in refs]
    display.extend(
        f"{row['reviewed_id']}:{row['label_scope']}"
        for row in other
        if row["label_scope"] in ("held", "quarantined")
    )
    if notes:
        display.append("이전 미확정 구절")
    return ", ".join(display) if display else "겹침 없음"


def _build(draft, review_rows, recovered_rows, snapshot, datasets):
    # Build into a private copy so failed validation can be retried with the same input.
    draft = deepcopy(draft)
    if (
        draft["scope"]
        != "exposed_development_only_unreviewed_lattice_v2_appended_coordinate_candidates"
        or draft["snapshot_sha256"] != audit.SNAPSHOT_SHA256
        or draft["audit_sha256"] != AUDIT_SHA256
        or draft["input_ledger_sha256"] != audit.INPUT_HASHES
        or draft["condition_id"] != "111"
        or draft["baseline_condition_id"] != "000"
        or any(
            draft[field] is not False
            for field in (
                "user_review_completed",
                "training_authorized",
                "training_executed",
                "model_executed",
                "sealed_data_used",
                "service_changed",
            )
        )
    ):
        raise ValueError("unexpected lattice draft scope")
    draft_cases = {case["case_id"]: case for case in draft["cases"]}
    if len(draft_cases) != 44 or len(draft["cases"]) != 44:
        raise ValueError("reviewed candidate case coverage differs")
    recovered_index = {
        row["reference_id"]: row
        for row in draft["existing_positive_reference_coordinates_excluded"]
    }
    if (
        tuple(recovered_index) != RECOVERED_IDS
        or len(draft["existing_positive_reference_coordinates_excluded"]) != 5
    ):
        raise ValueError("recovered predecessor reference IDs differ")
    recovered = []
    seen = set()
    seen_cases = []
    dataset_counts = {name: Counter() for name in datasets}
    for name in audit.INPUTS:
        for case, frozen in zip(datasets[name], snapshot["cases"][name], strict=True):
            cid = audit._context_id(case)
            clauses = split_clauses(case["user_message"])
            base = [tuple(pos) for pos in frozen["baseline_generated"]]
            appended = [tuple(pos) for pos in frozen["condition_appended_coordinates"]["111"]]
            all_positions = base + appended
            reviewed = audit._reviewed_rows(case)
            by_position = {pos: (label, rid, history) for label, rid, pos, history in reviewed}
            expected_candidates = []
            for index, pos in enumerate(appended, len(base) + 1):
                candidate_id = f"P{index:03}"
                if index > audit.MAX_CANDIDATES:
                    raise ValueError("new review coordinate outside visible budget")
                if pos in by_position:
                    label, rid, history = by_position[pos]
                    prior = next(
                        (ref for ref in case["references"] if ref["reference_id"] == rid), None
                    )
                    row = recovered_index.get(rid)
                    if (
                        label != "positive_reference"
                        or history != "absent"
                        or prior is None
                        or prior["training_eligible"] is not False
                        or row is None
                        or row["case_id"] != cid
                        or row["candidate_id"] != candidate_id
                        or _anchor(row, clauses) != pos
                        or recovered_rows[rid]
                        != {"candidate_id": candidate_id, "position": pos, "quote": row["quote"]}
                    ):
                        raise ValueError("recovered original positive differs")
                    recovered.append(
                        {
                            **row,
                            "dataset": name,
                            "quote_sha256": prior["quote_sha256"],
                            "existing_semantic_label": prior["semantic_label"],
                            "existing_label_preserved": True,
                            "previous_lattice_membership": history,
                            "candidate_lattice_membership_v2": "visible",
                            "prior_candidate_selection_eligible": prior["training_eligible"],
                            "candidate_selection_eligible": True,
                            "new_semantic_label_added": False,
                        }
                    )
                else:
                    expected_candidates.append((candidate_id, pos))
            if not expected_candidates:
                if cid in draft_cases:
                    raise ValueError("draft case has no new review coordinates")
                continue
            seen_cases.append(cid)
            current = draft_cases[cid]
            anchors = [
                {
                    key: row[key]
                    for key in (
                        "reference_id",
                        "clause_index",
                        "start",
                        "end",
                        "quote",
                        "quote_sha256",
                        "semantic_label",
                        "lattice_membership",
                    )
                }
                for row in case["references"]
            ]
            if (
                current["dataset"] != name
                or current["user_message"] != case["user_message"]
                or current["message_sha256"] != case["message_sha256"]
                or current["existing_reference_anchors"] != anchors
                or current["complete_event_inventory_established"] is not False
            ):
                raise ValueError("candidate draft source case differs")
            unresolved = [
                note
                for note in case.get("all_events_review_notes", [])
                if note.get("decision") == "held_boundary_review"
            ]
            for candidate, (candidate_id, expected_pos) in zip(
                current["candidates"], expected_candidates, strict=True
            ):
                rid = f"{cid}-LV2-{candidate_id}"
                if (
                    rid in seen
                    or rid != candidate["review_id"]
                    or candidate["candidate_id"] != candidate_id
                    or _anchor(candidate, clauses) != expected_pos
                    or candidate["geometry_presence"] != "visible"
                    or candidate["review_status"] != "unreviewed"
                    or candidate["semantic_label"] is not None
                    or candidate["training_eligible"] is not False
                ):
                    raise ValueError("candidate draft identity or label state differs")
                display = _check_overlaps(candidate, reviewed, unresolved)
                decision = candidate["proposed_decision"]
                if review_rows.get(rid) != {
                    "position": expected_pos,
                    "quote": candidate["quote"],
                    "decision": decision,
                    "reason": candidate["reason"],
                    "relation": display,
                }:
                    raise ValueError("approved candidate review table literal differs")
                if all_positions[int(candidate_id[1:]) - 1] != expected_pos:
                    raise ValueError("condition candidate order differs")
                candidate.update(
                    review_status="adopted" if decision == "not_exact" else "held",
                    semantic_label="not_exact" if decision == "not_exact" else None,
                    training_eligible=decision == "not_exact",
                    candidate_selection_eligible=decision == "not_exact",
                    adopted_decision=decision,
                )
                seen.add(rid)
                dataset_counts[name][decision] += 1
    if (
        seen != set(review_rows)
        or seen_cases != [case["case_id"] for case in draft["cases"]]
        or tuple(row["reference_id"] for row in recovered) != RECOVERED_IDS
        or dataset_counts != DATASET_COUNTS
    ):
        raise ValueError("lattice adoption totals or groups differ")
    result = draft
    result["scope"] = "exposed_development_only_reviewed_lattice_v2_candidate_adoption_supplement"
    result["user_review_completed"] = True
    result["adoption"] = {
        "previous_draft_path": DRAFT.relative_to(ROOT).as_posix(),
        "previous_draft_sha256": DRAFT_SHA256,
        "review_path": REVIEW.relative_to(ROOT).as_posix(),
        "review_sha256": REVIEW_SHA256,
        "user_statement": USER_STATEMENT,
        "label_scope": "explicit_exact_candidate_boundary_labels_only",
        "candidate_selection_eligibility_is_not_training_authorization": True,
        "negative_label_means_no_hazard": False,
        "unlisted_candidates_are_negative": False,
        "complete_event_inventory_established": False,
        "source_ledgers_changed": False,
        "new_positive_labels": 0,
    }
    result["historical_draft_summary"] = result["summary"]
    result["summary"] = {
        **result["summary"],
        "unreviewed_new_candidates": 0,
        "reviewed_new_candidates": len(seen),
        "approved_new_negative_count": COUNTS["not_exact"],
        "held_new_candidate_count": COUNTS["hold"],
        "recovered_existing_positive_reference_availability_count": len(recovered),
        "approved_new_positive_count": 0,
    }
    result["recovered_positive_reference_availability"] = recovered
    return result


def load_adopted(draft_path=DRAFT, review_path=REVIEW):
    draft = json.loads(_pinned(draft_path, DRAFT_SHA256))
    review, recovered = _review_rows(_pinned(review_path, REVIEW_SHA256).decode("utf-8"))
    snapshot = json.loads(_pinned(audit.SNAPSHOT, audit.SNAPSHOT_SHA256))
    datasets = audit.load_cases()
    # Reproduce the frozen audit and ensure its committed bytes are identical.
    if _pinned(audit.OUTPUT, AUDIT_SHA256) != audit.output_bytes(audit.replay(snapshot, datasets)):
        raise ValueError("frozen audit reproduction differs")
    return _build(draft, review, recovered, snapshot, datasets)


def adoption_bytes(result=None):
    return (
        json.dumps(load_adopted() if result is None else result, ensure_ascii=False, indent=2)
        + "\n"
    ).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = load_adopted()
    data = adoption_bytes(result)
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("adopted lattice supplement differs")
    else:
        publish_bytes(OUTPUT, data)
    print(json.dumps({"sha256": _sha(data), **result["summary"]}))


if __name__ == "__main__":
    main()
