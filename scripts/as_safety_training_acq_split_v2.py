"""Refresh the acquisition-pilot diagnostic split after candidate review.

Keep all source/context groups, preassigned case IDs, and absent references
unchanged. Adopt only the reviewed not_exact proposals; held candidates are not
negatives. The independent training/validation gate remains closed.
"""

from __future__ import annotations

import argparse
import json
from copy import deepcopy

from scripts import as_safety_training_acq_split as v1
from scripts.as_safety_training_artifact_io import publish_bytes

PREVIOUS_SHA256 = "f4f4a69a2b2e5ea822126fc3258621ba6227193bbd1b0c61de9c59b96301368a"
PREVIOUS_CANONICAL_SHA256 = "49c27d0bb78997611009bed85f40932ff3516fea8ecce8566b2478374d4081d1"
ADOPTED_V2 = v1.ADOPTED.with_name("as-safety-span-acquisition-pilot-adopted.v2.json")
ADOPTED_V2_SHA256 = "af85dfface26988327990d43137006b7bf1053b52d52e59c00f25a10231b5df0"
ADOPTED_V2_CANONICAL_SHA256 = "b86097e5ed1889a2ec0141589972d1f4480d3def5d89942de437da13d75290b5"
OUTPUT = v1.OUTPUT.with_name("as-safety-span-acquisition-pilot-split.v2.json")
DECISION_FIELDS = {"review_status", "semantic_label", "training_eligible"}
REVIEW_FIELDS = {"decision_review_decision", "decision_review_reason"}


def _require_canonical(value, digest, name):
    if v1._sha(v1._canonical(value)) != digest:
        raise ValueError(f"canonical pilot input differs: {name}")


def _reviewed_by_case(old, new):
    if len(old["cases"]) != 24 or len(new["cases"]) != 24:
        raise ValueError("pilot case coverage differs")
    reviewed = {}
    seen = set()
    for case, revised in zip(old["cases"], new["cases"], strict=True):
        cid = case["record_id"]
        if cid in reviewed:
            raise ValueError("duplicate pilot case ID")
        if {k: val for k, val in case.items() if k != "candidate_review_proposals"} != {
            k: val for k, val in revised.items() if k != "candidate_review_proposals"
        }:
            raise ValueError("pilot source or anchor changed")
        accepted, held = [], []
        for prior, current in zip(
            case["candidate_review_proposals"], revised["candidate_review_proposals"], strict=True
        ):
            pid = prior["proposal_id"]
            if pid in seen:
                raise ValueError("duplicate pilot proposal ID")
            seen.add(pid)
            if (
                prior["review_status"] != "unreviewed"
                or prior["semantic_label"] is not None
                or prior["training_eligible"] is not False
            ):
                raise ValueError("pilot predecessor candidate not pending")
            if current.keys() != prior.keys() | REVIEW_FIELDS or any(
                current[k] != val for k, val in prior.items() if k not in DECISION_FIELDS
            ):
                raise ValueError("pilot candidate geometry or provenance changed")
            decision = current["decision_review_decision"]
            reason = current["decision_review_reason"]
            if (
                decision != prior["review_judgment_proposal"]
                or not isinstance(reason, str)
                or not reason.strip()
                or reason != prior["review_judgment_reason"]
            ):
                raise ValueError("pilot reviewed decision differs from adopted proposal")
            if (
                decision == "not_exact"
                and current["review_status"] == "adopted"
                and current["semantic_label"] == "not_exact"
                and current["training_eligible"] is True
            ):
                accepted.append(pid)
            elif (
                decision == "hold"
                and current["review_status"] == "held"
                and current["semantic_label"] is None
                and current["training_eligible"] is False
            ):
                held.append(pid)
            else:
                raise ValueError("invalid reviewed pilot candidate")
        reviewed[cid] = {"approved": accepted, "held": held}
    if (
        set(reviewed) != v1.EXPECTED_IDS
        or len(seen) != 95
        or sum(len(row["approved"]) for row in reviewed.values()) != 59
        or sum(len(row["held"]) for row in reviewed.values()) != 36
    ):
        raise ValueError("pilot reviewed candidate coverage differs")
    return reviewed


def _update_partition(partition, reviewed, expected_ids):
    ids = set(partition["case_ids"])
    if ids != expected_ids or len(ids) != len(partition["case_ids"]):
        raise ValueError("pilot preassigned case IDs differ")
    approved = sorted(pid for cid in ids for pid in reviewed[cid]["approved"])
    held = sorted(pid for cid in ids for pid in reviewed[cid]["held"])
    pending = set(partition["pending_candidate_proposal_ids_excluded"])
    if set(approved) & set(held) or set(approved) | set(held) != pending:
        raise ValueError("pilot reviewed candidate partition differs")
    if any(pid.split("-")[0] not in ids for pid in pending):
        raise ValueError("pilot candidate crosses case partition")
    if pending & (
        set(partition["visible_positive_reference_ids"])
        | set(partition["absent_positive_reference_ids_excluded"])
    ):
        raise ValueError("pilot positive and proposal IDs overlap")
    if partition["approved_negative_candidate_ids"]:
        raise ValueError("pilot predecessor already had reviewed negatives")
    partition["pending_candidate_proposal_ids_excluded"] = []
    partition["approved_negative_candidate_ids"] = approved
    partition["held_candidate_proposal_ids_excluded"] = held
    counts = partition["counts"]
    counts["pending_candidate_proposals"] = 0
    counts["unreviewed_judgment_proposal_counts"] = {}
    counts["approved_negative_candidates"] = len(approved)
    counts["held_candidate_proposals_excluded"] = len(held)
    return partition


def build_split(previous, old, new):
    if previous["adopted_sha256"] != v1.ADOPTED_SHA256 or previous[
        "adopted_sha256_canonical_json"
    ] != v1._sha(v1._canonical(old)):
        raise ValueError("pilot predecessor ledger differs")
    reviewed = _reviewed_by_case(old, new)
    # Preserve even structurally plausible but unauthorized direct substitutions.
    for value, digest, name in (
        (previous, PREVIOUS_CANONICAL_SHA256, "v1 split"),
        (old, v1.ADOPTED_CANONICAL_SHA256, "v1 ledger"),
        (new, ADOPTED_V2_CANONICAL_SHA256, "v2 ledger"),
    ):
        _require_canonical(value, digest, name)
    result = deepcopy(previous)
    result["scope"] = "acquisition_pilot_preassigned_reviewed_candidate_diagnostic_allocation_only"
    result["historical_split_v1_sha256"] = PREVIOUS_SHA256
    result["historical_adopted_v1_sha256"] = v1.ADOPTED_SHA256
    result["adopted_sha256"] = ADOPTED_V2_SHA256
    result["adopted_sha256_canonical_json"] = v1._sha(v1._canonical(new))
    result["label_scope"].update(
        {
            "approved_negative_candidates": 59,
            "held_candidate_proposals_excluded": 36,
            "unreviewed_judgment_proposal_counts": {},
            "negative_label_definition": "not_exact_adopted_anchor_boundary_only_not_absence_of_hazard",
        }
    )
    train = _update_partition(result["train"], reviewed, v1.TRAIN_IDS)
    validation = _update_partition(result["validation"], reviewed, v1.VAL_IDS)
    if (
        train["counts"]["approved_negative_candidates"] != 40
        or train["counts"]["held_candidate_proposals_excluded"] != 23
        or validation["counts"]["approved_negative_candidates"] != 19
        or validation["counts"]["held_candidate_proposals_excluded"] != 13
        or train["counts"]["visible_positive_anchors"] != 11
        or validation["counts"]["visible_positive_anchors"] != 5
        or set(
            train["absent_positive_reference_ids_excluded"]
            + validation["absent_positive_reference_ids_excluded"]
        )
        != v1.ABSENT_REFS
    ):
        raise ValueError("pilot review partition counts differ")
    result["readiness"].update(
        {
            "pending_candidate_review": False,
            "held_candidate_proposals_require_further_review": 36,
            "training_validation_release": False,
            "reason": "Explicit candidate labels do not change the three actual AI authoring contexts, the shared-AI family sensitivity, the absent anchors, or independent group shortfalls.",
        }
    )
    return result


def load_inputs():
    draft, old = v1.load_inputs()
    previous = v1._pinned(v1.OUTPUT, PREVIOUS_SHA256)
    # Verify predecessor source/context files and frozen grouping as well.
    if v1.build_split(draft, old) != previous:
        raise ValueError("pilot predecessor artifact differs")
    return previous, old, v1._pinned(ADOPTED_V2, ADOPTED_V2_SHA256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("pilot v2 split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(v1._sha(data))


if __name__ == "__main__":
    main()
