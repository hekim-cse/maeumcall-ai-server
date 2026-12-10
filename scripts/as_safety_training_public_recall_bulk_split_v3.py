"""Successor bulk coordinate-readiness report for the adopted targeted review.

Preserve the preceding provisional allocation, all earlier labels, and all
held roots. A reviewed non-exact coordinate is not proof of no safety event.
No model, training or sealed test; the numerical group target remains only a
diagnostic on AI-authored source groups.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from copy import deepcopy

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_public_recall_bulk_split_v2 as previous
from scripts.as_safety_training_artifact_io import publish_bytes

OUTPUT = previous.DATA / "as-safety-public-recall-bulk-split.v3.json"
PINS = {
    "previous_split": (
        previous.OUTPUT,
        "930b46e8c48ec370137fff8219339fa597517a70a9eb9c190f06e8adfd091aee",
        "12a3d4ee270de3b955671fc5f551d89cff22122bd92a91d5ccafe37a4feba790",
    ),
    "targeted_draft": (
        previous.DRAFT / "targeted-contrast-review.v1.json",
        "7555d8a12250da135b6954215b7e4f6fb5e383896b469e64e99227dcd1cb0b4e",
        "e7e6ea0d0d013ab0d66c4db04ee711fc847484d6c1c0cade78f051ad96009d69",
    ),
    "cumulative_adoption": (
        previous.DATA / "as-safety-public-recall-bulk-candidate-adopted.v2.json",
        "257390f4b35db5a128ff4bb6cfbca4d7f73d304e28e85c99461b0b2fe48abff7",
        "f2197a6d391f75e672a4008812ec95587227734f970a5be0d6a08f75ae4d38cd",
    ),
}
EXPECTED_NEW = {"train": (25, 32), "validation": (7, 25)}
EXPECTED_TOTAL = {"train": (40, 69), "validation": (13, 43)}


def load_inputs():
    result = previous.load_inputs()
    for key, (path, digest, _) in PINS.items():
        if path.is_symlink():
            raise ValueError(f"bulk targeted split input symlink: {key}")
        raw = path.read_bytes()
        if previous.sha(raw) != digest:
            raise ValueError(f"bulk targeted split byte digest differs: {key}")
        result[key] = json.loads(raw)
    return result


def _verify_pins(inputs):
    pins = previous.PINS | PINS
    if set(inputs) != set(pins):
        raise ValueError("bulk targeted split input scope differs")
    for key, (_, _, digest) in pins.items():
        if previous.sha(previous.canonical(inputs[key])) != digest:
            raise ValueError(f"bulk targeted split canonical input differs: {key}")


def _targeted_labels(inputs, base, allocation, held, visible, cases, positives, earlier):
    draft = inputs["targeted_draft"]
    cumulative = inputs["cumulative_adoption"]
    prior_proposals = base["adopted_candidates"]["proposals"]
    updated = cumulative["proposals"]
    if len(prior_proposals) != 76 or len(updated) != 165 or updated[:76] != prior_proposals:
        raise ValueError("earlier bulk candidate decisions changed")
    pending = previous._keyed(draft["proposals"], "candidate_id")
    new = previous._keyed(updated[76:], "candidate_id")
    initial_ids = {p["candidate_id"] for p in prior_proposals}
    if initial_ids & set(new) or len(new) != 89 or set(pending) != set(new):
        raise ValueError("targeted review coverage or candidate ID overlap differs")
    if any(obj["training_authorized"] is not False for obj in (draft, cumulative)):
        raise ValueError("bulk targeted review not authorized for training")
    references_by_case = {}
    for cid, pos, _, _ in positives.values():
        references_by_case.setdefault(cid, set()).add(pos)
    coordinates_seen = {(cid, *pos) for cid, coords in earlier.items() for pos in coords}
    new_by_intent = {intent: [] for intent in previous.INTENTS}
    for pid, proposal in new.items():
        old = pending[pid]
        if any(
            proposal[k] != v
            for k, v in old.items()
            if k not in {"review_status", "semantic_label", "candidate_selection_eligible"}
        ):
            raise ValueError("targeted review identity differs")
        decision = proposal["adopted_decision"]
        if (
            decision not in {"not_exact", "hold"}
            or decision != old["suggested_review_decision"]
            or proposal["semantic_label"] != ("not_exact" if decision == "not_exact" else None)
            or proposal["review_status"]
            != ("adopted_not_exact" if decision == "not_exact" else "adopted_hold")
            or proposal["candidate_selection_eligible"] is not (decision == "not_exact")
            or proposal["training_eligible"] is not False
        ):
            raise ValueError("targeted adopted decision or eligibility differs")
        cid = proposal["case_id"]
        intent = proposal["assigned_intent"]
        if (
            cid in held
            or allocation.get(cid) != intent
            or proposal["root_id"] != cases[cid]["root_id"]
        ):
            raise ValueError("held or moved root candidate")
        clauses = split_clauses(cases[cid]["user_message"])
        pos = previous._coords([proposal[k] for k in ("clause_index", "start", "end")], clauses)
        ci, start, end = pos
        index = visible[cid].get(pos)
        if (
            not index
            or pid != f"{cid}-V2-P{index:03}"
            or (cid, *pos) in coordinates_seen
            or pos in references_by_case.get(cid, set())
            or proposal["quote"] != clauses[ci - 1][start:end]
        ):
            raise ValueError("targeted candidate coordinate overlaps or is not visible")
        coordinates_seen.add((cid, *pos))
        new_by_intent[intent].append(proposal)
    return new_by_intent


def build_split(inputs):
    _verify_pins(inputs)
    base = {key: inputs[key] for key in previous.PINS}
    prior = previous.build_split(base)
    if prior != inputs["previous_split"]:
        raise ValueError("predecessor bulk allocation differs")
    cases, allocation, held, visible, positives, earlier = previous._labels(base)
    targeted = _targeted_labels(inputs, base, allocation, held, visible, cases, positives, earlier)
    result = deepcopy(prior)
    result["scope"] = "bulk_targeted_candidate_selection_coordinate_readiness_provisional_only"
    result["input_sha256"] = {key: pin[1] for key, pin in (previous.PINS | PINS).items()}
    result["previous_bulk_split_v2_preserved"] = True
    result["coordinate_labels_are_exact_boundary_judgments_not_event_absence"] = True
    result["adopted_candidate_count"] = 165
    result["targeted_candidate_count"] = 89
    result["semantic_hold_count"] = 112
    result["adopted_not_exact_count"] = 53
    for intent in previous.INTENTS:
        part = result["partitions"][intent]
        old_reviewed = [
            p
            for cid, decisions in earlier.items()
            if allocation[cid] == intent
            for p in decisions.values()
        ]
        added = targeted[intent]
        new_negs = [p for p in added if p["adopted_decision"] == "not_exact"]
        new_holds = [p for p in added if p["adopted_decision"] == "hold"]
        all_reviewed = old_reviewed + added
        all_negs = [p for p in all_reviewed if p["adopted_decision"] == "not_exact"]
        all_holds = [p for p in all_reviewed if p["adopted_decision"] == "hold"]
        if (len(new_negs), len(new_holds)) != EXPECTED_NEW[intent] or (
            len(all_negs),
            len(all_holds),
        ) != EXPECTED_TOTAL[intent]:
            raise ValueError("targeted candidate label counts differ")
        counts = part["candidate_counts"]
        unknown = counts["all_visible_nonreference_coordinates"] - len(all_negs) - len(all_holds)
        if unknown < 0 or unknown != counts["unreviewed_visible_nonreference_coordinates"] - len(
            added
        ):
            raise ValueError("targeted nonreference accounting differs")
        part["candidate_selection_eligible_not_exact_ids"] = sorted(
            p["candidate_id"] for p in all_negs
        )
        part["held_candidate_ids"] = sorted(p["candidate_id"] for p in all_holds)
        part["targeted_added_not_exact_ids"] = sorted(p["candidate_id"] for p in new_negs)
        part["targeted_added_hold_ids"] = sorted(p["candidate_id"] for p in new_holds)
        counts.update(
            adopted_visible_not_exact=len(all_negs),
            adopted_hold=len(all_holds),
            unreviewed_visible_nonreference_coordinates=unknown,
            distinct_roots_with_adopted_not_exact=len({p["root_id"] for p in all_negs}),
            targeted_adopted_not_exact=len(new_negs),
            targeted_adopted_hold=len(new_holds),
        )
        # The initial and targeted reviews have different structure enums.
        # Retain their original taxonomy separately rather than conflating them.
        part["previous_not_exact_counts_by_structural_relation"] = part.pop(
            "not_exact_counts_by_structural_relation"
        )
        part["targeted_not_exact_counts_by_structural_type"] = dict(
            sorted(Counter(p["structural_type"] for p in new_negs).items())
        )
    result["readiness"]["reason"] = (
        "Shared AI provenance; admitted exact-boundary labels remain sparse and structurally sampled, not a representative or model-scored negative pool. No training release."
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(load_inputs()), ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8"
    )
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("bulk targeted split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(previous.sha(data))


if __name__ == "__main__":
    main()
