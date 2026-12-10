"""Refresh provisional TR/ND allocation after explicit ND candidate review.

This preserves the v3 utterance grouping and all historical decisions. It is
not a train/validation release, and neither training nor model evaluation runs.
"""

from __future__ import annotations

import argparse
import json
from copy import deepcopy

from scripts import as_safety_training_split_v3 as v3
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_nd_adoption import OUTPUT as ND_V2_PATH

V3_SHA256 = "8e8c35cb74439e5f357f61f3e4dc7ad654093fa6eaaca304ea779de84abb4637"
ND_V2_SHA256 = "e699341b7141aeeefe733bf6a44172d877e15bf1e053814c584f03ceb16f276d"
V3_CANONICAL_SHA256 = "99859b21d32aeeb9ab636cdd85cf3d82f0d2f94fa46b059202c0e89c15cb4b4c"
ND_V2_CANONICAL_SHA256 = "061207bdf5a086367b788a010c90f1e6ddced0bd724544c5254074eaf9a7b0a4"
OUTPUT = v3.OUTPUT.with_name("as-safety-span-training-split.v4.json")
ND_HELD_ALTERNATE = "ND17-NP01"
DECISION_FIELDS = {
    "review_status",
    "semantic_label",
    "training_eligible",
}


def _proposal_decisions(nd_v1, nd_v2):
    if len(nd_v1["cases"]) != 32 or len(nd_v2["cases"]) != 32:
        raise ValueError("ND case coverage differs")
    accepted, held = set(), set()
    prior_ids = set()
    for old_case, new_case in zip(nd_v1["cases"], nd_v2["cases"], strict=True):
        if {key: val for key, val in old_case.items() if key != "candidate_review_proposals"} != {
            key: val for key, val in new_case.items() if key != "candidate_review_proposals"
        }:
            raise ValueError("ND anchor or utterance changed")
        for old, new in zip(
            old_case["candidate_review_proposals"],
            new_case["candidate_review_proposals"],
            strict=True,
        ):
            pid = old["proposal_id"]
            if pid in prior_ids:
                raise ValueError("duplicate ND proposal ID")
            prior_ids.add(pid)
            if (
                old["review_status"] != "unreviewed"
                or old["semantic_label"] is not None
                or old["training_eligible"] is not False
            ):
                raise ValueError("prior ND candidate not pending")
            if new.keys() != old.keys() | {
                "decision_review_decision",
                "decision_review_reason",
            } or any(new.get(key) != val for key, val in old.items() if key not in DECISION_FIELDS):
                raise ValueError("ND proposal geometry or provenance changed")
            status, label, eligible = (
                new["review_status"],
                new["semantic_label"],
                new["training_eligible"],
            )
            if (
                status == "adopted"
                and label == "not_exact"
                and eligible is True
                and new["decision_review_decision"] == "not_exact"
                and new["decision_review_reason"] is None
            ):
                accepted.add(pid)
            elif (
                status == "held"
                and label is None
                and eligible is False
                and new["decision_review_decision"] == "hold"
                and isinstance(new["decision_review_reason"], str)
                and new["decision_review_reason"].strip()
            ):
                held.add(pid)
            else:
                raise ValueError("invalid reviewed ND candidate")
    absent = [
        ref["reference_id"]
        for case in nd_v2["cases"]
        for ref in case["references"]
        if ref["lattice_membership"] == "absent" and ref["training_eligible"] is False
    ]
    if absent != [v3.ABSENT_ND_REFERENCE] or ND_HELD_ALTERNATE not in held:
        raise ValueError("ND17 absent anchor or alternate hold differs")
    if len(prior_ids) != 127 or len(accepted) != 98 or len(held) != 29 or accepted & held:
        raise ValueError("ND reviewed label counts differ")
    if accepted | held != prior_ids:
        raise ValueError("ND reviewed label coverage differs")
    return accepted, held


def _update_allocation(allocation, accepted, held):
    if allocation["train"] is None or allocation["validation"] is None:
        raise ValueError("unexpected prior infeasible assignment")
    seen = set()
    for split_name in ("train", "validation"):
        partition = allocation[split_name]
        pending = set(partition["pending_nd_proposal_ids_excluded"])
        if pending & seen:
            raise ValueError("ND candidate crosses prior allocation")
        seen.update(pending)
        new_neg = sorted(pending & accepted)
        new_held = sorted(pending & held)
        if set(new_neg) | set(new_held) != pending:
            raise ValueError("ND reviewed label not allocated")
        if any(cid.split("-")[0] not in partition["case_ids"] for cid in pending):
            raise ValueError("ND candidate not in its utterance allocation")
        partition["nd_approved_negative_proposal_ids"] = new_neg
        partition["held_nd_proposal_ids_excluded"] = new_held
        partition["negative_suggestion_ids"] = sorted(
            partition["negative_suggestion_ids"] + new_neg
        )
        partition["pending_nd_proposal_ids_excluded"] = []
        counts = partition["counts"]
        counts["negatives"] = len(partition["negative_suggestion_ids"])
        counts["nd_approved_negatives"] = len(new_neg)
        counts["nd_held_excluded"] = len(new_held)
        counts["pending"] = 0
    if seen != accepted | held:
        raise ValueError("prior diagnostic allocation omitted ND candidate")
    train, val = allocation["train"], allocation["validation"]
    positives = train["positive_reference_ids"] + val["positive_reference_ids"]
    negatives = train["negative_suggestion_ids"] + val["negative_suggestion_ids"]
    if len(positives) != 305 or len(negatives) != 571 or len(set(negatives)) != len(negatives):
        raise ValueError("reviewed allocation label count differs")
    if (
        set(positives) & set(negatives)
        or held & set(negatives)
        or ND_HELD_ALTERNATE in set(positives)
        or v3.ABSENT_ND_REFERENCE in set(positives) | set(negatives)
        or train["held_suggestion_ids_excluded"] + val["held_suggestion_ids_excluded"]
        != [v3.prior.HELD_ID]
        or train["quarantined_suggestion_ids_excluded"] + val["quarantined_suggestion_ids_excluded"]
        != [v3.PENDING_QUARANTINE_ID]
        or {v3.prior.HELD_ID, v3.PENDING_QUARANTINE_ID} & set(negatives)
    ):
        raise ValueError("prior exclusion or label conflict changed")
    allocation["both_partitions_have_both_binary_labels"] = all(
        partition["counts"]["positives"] and partition["counts"]["negatives"]
        for partition in (train, val)
    )
    return allocation


def build_split(previous, nd_v1, nd_v2):
    if (
        v3._sha(v3._canonical(nd_v1)) != previous["nd_adopted_sha256_canonical_json"]
        or previous["nd_adopted_sha256"] != v3.ND_SHA256
    ):
        raise ValueError("prior ND ledger differs")
    accepted, held = _proposal_decisions(nd_v1, nd_v2)
    # Counts and geometry alone cannot detect a held/adopted decision swap or
    # forged predecessor readiness flags in direct function calls.
    for value, name, expected in (
        (previous, "v3 split", V3_CANONICAL_SHA256),
        (nd_v1, "ND v1 ledger", v3.ND_CANONICAL_SHA256),
        (nd_v2, "ND v2 ledger", ND_V2_CANONICAL_SHA256),
    ):
        v3._require_canonical(value, name, expected)
    result = deepcopy(previous)
    result["scope"] = (
        "exposed_TR244_and_ND32_reviewed_candidate_provisional_development_allocation_only"
    )
    result["historical_v3_sha256"] = V3_SHA256
    result["historical_nd_adopted_v1_sha256"] = v3.ND_SHA256
    result["nd_adopted_sha256"] = ND_V2_SHA256
    result["nd_adopted_sha256_canonical_json"] = v3._sha(v3._canonical(nd_v2))
    result["label_scope"].update(
        {
            "approved_nd_negative_labels": 98,
            "held_nd_proposals_excluded": 29,
            "unreviewed_nd_candidate_proposals_excluded": 0,
            "held_nd17_alternate_anchor": ND_HELD_ALTERNATE,
            "negative_label_definition": "not_exact_adopted_anchor_boundary_only_not_absence_of_hazard",
        }
    )
    for name in ("diagnostic_allocation", "shared_nd_batch_sensitivity"):
        _update_allocation(result[name], accepted, held)
    result["readiness"].update(
        {
            "new_nd_negatives_pending_user_review": False,
            "held_nd_proposals_require_further_review": 29,
            "split_release_status": "infeasible_for_training_and_independent_validation",
            "reason": "Additional candidate labels do not change the conservative grouping. Independent group counts, split coverage, held candidates, and the absent anchor remain unresolved.",
        }
    )
    return result


def load_inputs():
    return (
        v3._pinned(v3.OUTPUT, V3_SHA256),
        v3._pinned(v3.ND_PATH, v3.ND_SHA256),
        v3._pinned(ND_V2_PATH, ND_V2_SHA256),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("v4 provisional split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(v3._sha(data))


if __name__ == "__main__":
    main()
