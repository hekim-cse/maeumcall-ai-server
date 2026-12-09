"""Record the adopted 54-case inventory supplement without changing v1 labels.

Only explicit anchors become positive candidates. Overlapping prior negatives
are quarantined conservatively; no unlisted candidate becomes a negative.
Neither the supplement nor quarantine establishes complete event inventories.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import kiwipiepy
from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import build_event_lattice
from experiments.as_safety_v2.json_contract import parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_adoption import ADOPTED_PATH, DATA, ROOT, _anchor, _sha
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_review_candidates import KIWI_VERSION
from scripts.as_safety_training_review_sources import (
    ALLOWED_SOURCES,
    CONTRAST_SOURCES,
    _read_source,
    _source_path,
)

V1_SHA256 = "fb057cd77d8a2b7c93fc4df7ca3c39f56a1c519dc39723f2aa25dc8ae0a621c5"
REVIEW_PATH = ROOT / "docs/portfolio/nlu_safety_span_inventory_missing_review.md"
REVIEW_SHA256 = "86c6245ed42552a6a2fd4c757417c6b4e9c8eb341e62b4c050dd67b5be2525b1"
OUTPUT = DATA / "as-safety-span-training-review-adopted.v2.json"
USER_STATEMENT = (
    "54건 전부 제안대로 채택 ㄱㄱ. 기존 음성 라벨 충돌 검사하고 의미적 중복·독립성 검증, "
    "데이터 분할 갱신부터 README·노션 기록, PR 리뷰·CI·병합까지 서브 에이전트 활용해서 한 번에 진행해줘."
)
DECISIONS = {
    "A": "additional_observed_anchor",
    "B": "additional_nonoccurring_anchor",
    "D": "same_event_auxiliary_only",
}
EXPECTED_COUNTS = {
    "additional_observed_anchor": 21,
    "additional_nonoccurring_anchor": 8,
    "held_boundary_review": 7,
    "excluded_boundary_review": 12,
    "same_event_auxiliary_only": 6,
}
SEPARATION_CAVEATS = {"TR137", "TR241"}
UNRESOLVED_SOURCE_CAVEATS = {"TR058"}


def _pinned(path, sha):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("pinned input must not be a symlink")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("pinned input SHA-256 differs")
    return raw.decode("utf-8")


def _review_rows(markdown):
    section = None
    rows = []
    for line in markdown.splitlines():
        if match := re.match(r"^## ([ABCD])\. ", line):
            section = match[1]
        elif line.startswith("## "):
            section = None
        if section is None or not re.match(r"^\| TR\d{3} \|", line):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != (6 if section == "C" else 5):
            raise ValueError("review columns differ")
        cid, old, new, coords, reason = cells[:5]
        previous = re.fullmatch(r"(\d+)절 `(.+)`", old)
        candidate = re.fullmatch(r"(\d+)절 `(.+)`", new)
        offsets = re.fullmatch(r"(\d+)–(\d+)", coords)
        if not all((previous, candidate, offsets)):
            raise ValueError("review coordinate syntax differs")
        if not previous[2].strip() or not candidate[2].strip() or not reason.strip():
            raise ValueError("blank required review value")
        if section == "C":
            decisions = {"보류": "held_boundary_review", "제외": "excluded_boundary_review"}
            if cells[5] not in decisions:
                raise ValueError("unknown boundary review decision")
            decision = decisions[cells[5]]
        else:
            decision = DECISIONS[section]
        rows.append(
            {
                "case_id": cid,
                "section": section,
                "previous_clause_index": int(previous[1]),
                "previous_quote": previous[2],
                "clause_index": int(candidate[1]),
                "quote": candidate[2],
                "quote_sha256": _sha(candidate[2]),
                "start": int(offsets[1]),
                "end": int(offsets[2]),
                "reason": reason,
                "decision": decision,
            }
        )
    if len(rows) != 54 or len({r["case_id"] for r in rows}) != 54:
        raise ValueError("review ID coverage differs")
    if Counter(r["decision"] for r in rows) != EXPECTED_COUNTS:
        raise ValueError("review decisions differ")
    return rows


def _overlap(a, b):
    return a[0] == b[0] and a[1] < b[2] and b[1] < a[2]


def _utterance_source(prior, message):
    """Resolve only an allowlisted pinned source containing the full utterance."""
    path = prior.get("original_source_file", prior["source_file"])
    source_id = prior.get("original_source_id", prior["source_id"])
    names = [name for name in ALLOWED_SOURCES if _source_path(name) == path]
    if len(names) != 1:
        raise ValueError("utterance source outside explicit development allowlist")
    name = names[0]
    matches = [row for row in _read_source(name) if row["id"] == source_id]
    message_field = "utterance" if name in CONTRAST_SOURCES else "user_message"
    if len(matches) != 1 or matches[0].get(message_field) != message:
        raise ValueError("utterance source does not contain the full adopted message")
    return path, source_id


def _build(v1, rows):
    cases = {case["id"]: case for case in v1["cases"]}
    if len(cases) != 244 or v1["summary"]["adopted_positive"] != 250:
        raise ValueError("v1 inventory count differs")
    if kiwipiepy.__version__ != KIWI_VERSION:
        raise ValueError("canonical Kiwi version differs")
    kiwi = Kiwi()
    quarantine = []
    new_membership = Counter()
    for row in rows:
        case = cases[row["case_id"]]
        clauses = split_clauses(case["user_message"])
        key = _anchor(row, clauses)
        refs = case["references"]
        previous = [
            ref
            for ref in refs
            if ref["clause_index"] == row["previous_clause_index"]
            and ref["quote"] == row["previous_quote"]
        ]
        if len(previous) != 1:
            raise ValueError("previous reference is ambiguous")
        if any(_overlap(_anchor(ref, clauses), key) for ref in refs):
            raise ValueError("supplement overlaps existing positive")
        prior = previous[0]
        is_positive = row["section"] in ("A", "B")
        note = {
            **row,
            "previous_reference_id": prior["reference_id"],
            "review_status": "user_adopted_supplement_decision",
            "semantic_label": "exact" if is_positive else None,
            "training_eligible": is_positive,
            "complete_event_inventory_established": False,
            "event_separation_caveat": case["id"] in SEPARATION_CAVEATS,
            "source_or_temporal_attachment_caveat": case["id"] in UNRESOLVED_SOURCE_CAVEATS,
        }
        if case["id"] in ("TR108", "TR123"):
            # Old unresolved annotations are not silently promoted. Record the
            # resolution in the successor ledger while preserving v1 on disk.
            case["historical_inventory_review_notes"] = case["all_events_review_notes"]
        case["all_events_review_notes"] = [note]
        for ref in refs:
            for candidate in ref["boundary_suggestions"]:
                if not _overlap(_anchor(candidate, clauses), key):
                    continue
                if candidate["review_status"] != "adopted":
                    continue
                conflict = {
                    "suggestion_id": candidate["suggestion_id"],
                    "review_case_id": case["id"],
                    "review_decision": row["decision"],
                    "overlap": "exact" if _anchor(candidate, clauses) == key else "partial",
                    "prior_semantic_label": candidate["semantic_label"],
                }
                candidate.update(
                    review_status="quarantined",
                    semantic_label=None,
                    training_eligible=False,
                    inventory_overlap_conflict=conflict,
                )
                quarantine.append(conflict)
        if is_positive:
            lattice = build_event_lattice(case["user_message"], kiwi)
            if (
                len(lattice.candidates) != case["lattice"]["visible_count"]
                or len(lattice.generated) != case["lattice"]["generated_count"]
                or lattice.truncated != case["lattice"]["budget_truncated"]
            ):
                raise ValueError("canonical lattice differs from v1")
            visible = {(c.clause_index, c.start, c.end) for c in lattice.candidates}
            generated = {(c.clause_index, c.start, c.end) for c in lattice.generated}
            membership = (
                "visible" if key in visible else "generated_only" if key in generated else "absent"
            )
            new_membership[membership] += 1
            utterance_file, utterance_id = _utterance_source(prior, case["user_message"])
            ref = {
                "utterance_source_file": utterance_file,
                "utterance_source_id": utterance_id,
                "source_file": REVIEW_PATH.relative_to(ROOT).as_posix(),
                "source_id": case["id"],
            }
            ref.update(
                {
                    **{
                        k: row[k] for k in ("clause_index", "start", "end", "quote", "quote_sha256")
                    },
                    "source_field": "inventory_supplement_review",
                    "source_provenance_note": "source_file and source_id identify this reviewed label; utterance_source_file and utterance_source_id identify original utterance provenance",
                    "source_annotation_status": "user_adopted_supplement",
                    "inventory_review_path": REVIEW_PATH.relative_to(ROOT).as_posix(),
                    "inventory_review_sha256": REVIEW_SHA256,
                    "inventory_review_decision": row["decision"],
                    "event_occurrence_proposal": "observed"
                    if row["section"] == "A"
                    else "nonoccurring",
                    "event_separation_caveat": note["event_separation_caveat"],
                    "source_or_temporal_attachment_caveat": note[
                        "source_or_temporal_attachment_caveat"
                    ],
                    "reference_id": f"{case['id']}-E{len(refs) + 1:02}",
                    "status": "adopted",
                    "lattice_membership": membership,
                    "boundary_review_status": "adopted",
                    "semantic_label": "exact",
                    "training_eligible": True,
                    "boundary_suggestions": [],
                }
            )
            refs.append(ref)
            note["additional_reference_id"] = ref["reference_id"]
    counts = Counter()
    for case in cases.values():
        for ref in case["references"]:
            counts["positive"] += 1
            for candidate in ref["boundary_suggestions"]:
                counts[candidate["review_status"]] += 1
    if (
        counts["positive"] != 279
        or counts["held"] != 1
        or counts["adopted"] + counts["quarantined"] != 474
    ):
        raise ValueError("supplement label count differs")
    v1["scope"] = "exposed_development_adopted_training_candidates_with_inventory_supplement_only"
    v1["adoption"].update(
        {
            "inventory_supplement": {
                "previous_adoption_path": ADOPTED_PATH.relative_to(ROOT).as_posix(),
                "previous_adoption_sha256": V1_SHA256,
                "review_path": REVIEW_PATH.relative_to(ROOT).as_posix(),
                "review_sha256": REVIEW_SHA256,
                "user_statement": USER_STATEMENT,
                "review_decision_counts": EXPECTED_COUNTS,
                "new_reference_anchors": 29,
                "new_negative_labels": 0,
                "new_reference_lattice_membership_rechecked": True,
                "kiwi_version": KIWI_VERSION,
                "complete_inventories_established": 0,
                "unlisted_candidates_are_negative": False,
                "separation_caveat_case_ids": sorted(SEPARATION_CAVEATS),
            },
            "unresolved_inventory_review_case_ids": sorted(
                {r["case_id"] for r in rows if r["decision"] == "held_boundary_review"}
                | SEPARATION_CAVEATS
                | UNRESOLVED_SOURCE_CAVEATS
            ),
            "quarantined_suggestion_ids": sorted(item["suggestion_id"] for item in quarantine),
        }
    )
    v1["historical_v1_summary"] = v1["summary"]
    v1["summary"] = {
        "adopted_cases": 244,
        "complete_inventories_established": 0,
        "prior_adopted_positive": 250,
        "additional_adopted_positive": 29,
        "adopted_positive": counts["positive"],
        "adopted_negative": counts["adopted"],
        "held_suggestions": counts["held"],
        "quarantined_suggestions": counts["quarantined"],
        "reviewed_supplement_cases": len(rows),
        "additional_reference_visible": new_membership["visible"],
        "additional_reference_generated_only": new_membership["generated_only"],
        "additional_reference_absent": new_membership["absent"],
        "reference_visible": v1["historical_v1_summary"]["reference_visible"]
        + new_membership["visible"],
        "reference_generated_only": v1["historical_v1_summary"]["reference_generated_only"]
        + new_membership["generated_only"],
        "reference_absent": v1["historical_v1_summary"]["reference_absent"]
        + new_membership["absent"],
    }
    v1["inventory_negative_overlap_audit"] = quarantine
    return v1


def load_inventory_adopted(v1_path=ADOPTED_PATH, review_path=REVIEW_PATH):
    v1 = parse_model_json(_pinned(v1_path, V1_SHA256))
    rows = _review_rows(_pinned(review_path, REVIEW_SHA256))
    return _build(v1, rows)


def inventory_bytes(result=None):
    return (
        json.dumps(
            load_inventory_adopted() if result is None else result, ensure_ascii=False, indent=2
        )
        + "\n"
    ).encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = load_inventory_adopted()
    data = inventory_bytes(result)
    if args.check:
        if OUTPUT.read_bytes() != data:
            raise ValueError("inventory adoption differs")
    else:
        publish_bytes(OUTPUT, data)
    print(json.dumps({"sha256": hashlib.sha256(data).hexdigest(), **result["summary"]}))


if __name__ == "__main__":
    main()
