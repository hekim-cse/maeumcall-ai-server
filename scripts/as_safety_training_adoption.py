"""Record explicit user adoption of a single pinned, exposed development draft.

The historical draft remains unchanged. Adoption is not a model training result,
proof of independent utterances, or authorization to read sealed evaluation data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.as_safety_v2.json_contract import parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from scripts.as_safety_training_review_sources import extract_sources

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/structured_nlu/data/ai_heldout"
DRAFT_PATH = DATA / "as-safety-span-training-review-draft.v1.json"
ADOPTED_PATH = DATA / "as-safety-span-training-review-adopted.v1.json"
DRAFT_SHA256 = "066f5344bd0273dacfb470fd2b2d81cce85a7953999d305ea1a0a6c30d13ac6e"
HELD_ID = "TR170-E02-HN01"
LABEL_SCOPE = "adopted_candidate_reference_boundary_only"
UNVERIFIED_INVENTORY = "not_established"
INVENTORY_REVIEW_NOTES = {
    "TR108": [
        {
            "description": "Potential additional event mention: 연기가 났어요",
            "review_status": "unresolved_not_adopted",
            "semantic_label": None,
            "training_eligible": False,
        }
    ],
    "TR123": [
        {
            "description": "Potential additional event mention: 짧은 불꽃이 튀었습니다",
            "review_status": "unresolved_not_adopted",
            "semantic_label": None,
            "training_eligible": False,
        }
    ],
}
USER_STATEMENT = (
    "244건 전부 채택 ㄱㄱ. TR170-E02-HN01은 별도 보류하고, "
    "중복 감사부터 학습·검증 데이터 분할, README·노션 기록, PR 리뷰·CI·병합까지 "
    "한 번에 진행해줘. 기존 서비스 모델은 유지하고."
)


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _fields(obj, expected, name):
    if type(obj) is not dict or obj.keys() != set(expected):
        raise ValueError(f"{name}: fields differ")


def _anchor(row, clauses):
    clause, start, end = (row[k] for k in ("clause_index", "start", "end"))
    if (
        any(type(v) is not int for v in (clause, start, end))
        or not 1 <= clause <= len(clauses)
        or not 0 <= start < end <= len(clauses[clause - 1])
        or row["quote"] != clauses[clause - 1][start:end]
        or row["quote_sha256"] != _sha(row["quote"])
    ):
        raise ValueError("draft anchor differs")
    return clause, start, end


def _approve(draft, extracted):
    _fields(
        draft,
        ("source_manifest", "cases", "scope", "kiwi_version", "candidate_policy", "summary"),
        "draft",
    )
    if (
        draft["scope"] != "exposed_development_training_review_draft_only"
        or draft["source_manifest"] != extracted["source_manifest"]
        or len(draft["source_manifest"]) != 24
        or len(draft["cases"]) != 244
        or len(extracted["cases"]) != 244
    ):
        raise ValueError("unexpected source scope")
    approved = []
    counts = Counter()
    for index, (case, source) in enumerate(zip(draft["cases"], extracted["cases"], strict=True), 1):
        _fields(
            case,
            (*source, "lattice", "all_events_review_status", "ambiguity_review_status"),
            "case",
        )
        if (
            case["id"] != f"TR{index:03}"
            or any(case[k] != source[k] for k in source if k != "references")
            or any(
                case[k] != "unreviewed"
                for k in ("review_status", "all_events_review_status", "ambiguity_review_status")
            )
            or case["message_sha256"] != _sha(case["user_message"])
        ):
            raise ValueError("unexpected case or review status")
        clauses = split_clauses(case["user_message"])
        ref_keys = {}
        for ref_index, ref in enumerate(case["references"], 1):
            if ref["reference_id"] != f"{case['id']}-E{ref_index:02}":
                raise ValueError("unexpected reference identity")
            key = _anchor(ref, clauses)
            if key in ref_keys:
                raise ValueError("duplicate positive span")
            ref_keys[key] = ref["reference_id"]
        references = []
        suggestions_seen = set()
        for ref, original in zip(case["references"], source["references"], strict=True):
            _fields(
                ref,
                (
                    *original,
                    "reference_id",
                    "lattice_membership",
                    "boundary_review_status",
                    "boundary_suggestions",
                ),
                "reference",
            )
            if (
                any(ref[k] != original[k] for k in original)
                or ref["status"] != "reference_only"
                or ref["boundary_review_status"] != "unreviewed"
                or ref["lattice_membership"] != "visible"
                or not 1 <= len(ref["boundary_suggestions"]) <= 2
            ):
                raise ValueError("unexpected reference status")
            counts["positive"] += 1
            ref_key = _anchor(ref, clauses)
            suggestions = []
            directions = set()
            for suggestion in ref["boundary_suggestions"]:
                _fields(
                    suggestion,
                    (
                        "id",
                        "clause_index",
                        "start",
                        "end",
                        "quote",
                        "quote_sha256",
                        "suggestion_id",
                        "direction",
                        "structural_start_delta",
                        "overlapping_reference_ids",
                        "review_status",
                        "semantic_label",
                    ),
                    "suggestion",
                )
                key = _anchor(suggestion, clauses)
                delta = key[1] - ref_key[1]
                direction = "extended" if delta < 0 else "truncated"
                expected_id = f"{ref['reference_id']}-HN{'01' if delta < 0 else '02'}"
                if (
                    key in ref_keys
                    or key in suggestions_seen
                    or key[0] != ref_key[0]
                    or key[2] != ref_key[2]
                    or not delta
                    or suggestion["structural_start_delta"] != delta
                    or suggestion["direction"] != direction
                    or direction in directions
                    or suggestion["suggestion_id"] != expected_id
                    or suggestion["review_status"] != "unreviewed"
                    or suggestion["semantic_label"] is not None
                ):
                    raise ValueError("unexpected suggestion geometry or status")
                directions.add(direction)
                suggestions_seen.add(key)
                overlaps = [
                    rid
                    for other, rid in ref_keys.items()
                    if other != ref_key
                    and key[0] == other[0]
                    and key[1] < other[2]
                    and other[1] < key[2]
                ]
                held = expected_id == HELD_ID
                if suggestion["overlapping_reference_ids"] != overlaps or bool(overlaps) != held:
                    raise ValueError("unexpected multi-event ambiguity")
                counts["held" if held else "negative"] += 1
                suggestions.append(
                    {
                        **suggestion,
                        "review_status": "held" if held else "adopted",
                        "semantic_label": None if held else "not_exact",
                        "training_eligible": not held,
                    }
                )
            references.append(
                {
                    **ref,
                    "source_annotation_status": "reference_only",
                    "status": "adopted",
                    "boundary_review_status": "adopted",
                    "semantic_label": "exact",
                    "training_eligible": True,
                    "boundary_suggestions": suggestions,
                }
            )
        approved.append(
            {
                **case,
                "references": references,
                "review_status": "adopted",
                "all_events_review_status": UNVERIFIED_INVENTORY,
                "ambiguity_review_status": UNVERIFIED_INVENTORY,
                "label_scope": LABEL_SCOPE,
                "complete_inventory_training_eligible": False,
                "all_events_review_notes": [
                    dict(note) for note in INVENTORY_REVIEW_NOTES.get(case["id"], [])
                ],
                "training_eligible": True,
            }
        )
    if counts != {"positive": 250, "negative": 474, "held": 1}:
        raise ValueError("unexpected adoption totals")
    return {
        "scope": "exposed_development_adopted_training_candidates_only",
        "source_manifest": draft["source_manifest"],
        "adoption": {
            "draft_path": DRAFT_PATH.relative_to(ROOT).as_posix(),
            "draft_sha256": DRAFT_SHA256,
            "review_date": "2026-12-09",
            "reviewer": "user",
            "user_statement": USER_STATEMENT,
            "provenance": "ai_authored_user_adopted_from_exposed_development_references",
            "held_suggestion_ids": [HELD_ID],
            "label_scope": LABEL_SCOPE,
            "training_eligible_definition": "explicitly adopted candidate label may enter deduplication and grouping only; does not establish complete event inventories or inclusion in a training split",
            "complete_inventories_established": 0,
            "complete_inventory_training_eligible": False,
            "unresolved_inventory_review_case_ids": sorted(INVENTORY_REVIEW_NOTES),
            "training_executed": False,
            "split_executed": False,
            "sealed_data_used": False,
            "service_model_changed": False,
        },
        "summary": {
            **draft["summary"],
            "adopted_cases": 244,
            "complete_inventories_established": 0,
            "adopted_positive": 250,
            "adopted_negative": 474,
            "held_suggestions": 1,
        },
        "cases": approved,
    }


def load_adopted(draft_path=DRAFT_PATH):
    """Reconstruct the immutable adoption ledger and revalidate exposed source provenance."""
    draft_path = Path(draft_path)
    if draft_path.is_symlink():
        raise ValueError("draft must not be a symlink")
    raw = draft_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DRAFT_SHA256:
        raise ValueError("draft SHA-256 differs from explicitly adopted draft")
    return _approve(parse_model_json(raw.decode("utf-8")), extract_sources())


def adoption_bytes(result=None):
    """Serialize a deterministic, reproducible adoption snapshot."""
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
        if ADOPTED_PATH.read_bytes() != data:
            raise ValueError("adoption ledger differs")
    else:
        with ADOPTED_PATH.open("xb") as stream:
            stream.write(data)
    print(json.dumps({"sha256": hashlib.sha256(data).hexdigest(), **result["summary"]}))


if __name__ == "__main__":
    main()
