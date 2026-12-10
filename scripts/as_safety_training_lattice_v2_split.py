"""Refresh separate development allocation views for v2 candidate geometry.

Keep TR/ND v4 and ACQ v2 lineage groups immutable. The additional approved
boundary labels and recovered existing references are candidate availability,
not new independent utterances, and never a training release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from copy import deepcopy

from scripts import audit_as_safety_event_lattice_v2 as lattice
from scripts.as_safety_training_artifact_io import publish_bytes

TRND_SPLIT = lattice.DATA / "as-safety-span-training-split.v4.json"
ACQ_SPLIT = lattice.DATA / "as-safety-span-acquisition-pilot-split.v2.json"
ADOPTED = lattice.DATA / "as-safety-event-lattice-v2-candidate-adopted.v1.json"
LABEL_AUDIT = lattice.RESULTS / "as-safety-event-lattice-v2-label-audit-development.v1.json"
OUTPUT = lattice.DATA / "as-safety-span-training-lattice-v2-split.v1.json"
PINS = {
    "TRND": (
        TRND_SPLIT,
        "6c5d481072defdae35e700d6acaaa19cb624582131b387fa77278f5e710ebd89",
        "e149e97f337e6ff34b6b64b992c61344ab2522f9683bc90c6d6ffeb766bdf974",
    ),
    "ACQ": (
        ACQ_SPLIT,
        "883deb29eaec0815a8f83c3bf8ba17cf53b83ae4ce4706c6241582a186bbae0d",
        "c0d12eeb5532907f43c9e62f82216fdb36e9125d5b27c3f6da3939a07c413dad",
    ),
    "adopted": (
        ADOPTED,
        "ce000e0ad1c283d765ae6d628129dd43ce2097fe20bb65bf4d3b9f002e7a5bbc",
        "db485950715aee06b07480cb201cf3ed3dce4f036fd3641fb813d1f1bcfa5817",
    ),
    "label_audit": (
        LABEL_AUDIT,
        "b57967d9b048f6ef405b6c998243e5bb068198372194a77cae526f8a6c41b0d8",
        "3c582a0834fb37cb532d24d4e5762ff46089bbb0fafc8d7687ab0552ac586c13",
    ),
}
TRND_IDS = set(lattice.CASE_IDS["TR"]) | set(lattice.CASE_IDS["ND"])
ACQ_IDS = set(lattice.CASE_IDS["ACQ"])
RECOVERED = {"ND17-E01", "AT05-E01", "AT10-E01", "AT11-E02", "AV03-E01"}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _require_pins(values):
    for name, value in values.items():
        if _sha(_canonical(value)) != PINS[name][2]:
            raise ValueError(f"canonical lattice v2 split input differs: {name}")


def _reviewed_candidates(adopted):
    """Keep IDs associated with their original utterance and exact coordinate."""
    if (
        adopted["snapshot_sha256"] != lattice.SNAPSHOT_SHA256
        or adopted["input_ledger_sha256"] != lattice.INPUT_HASHES
        or adopted["user_review_completed"] is not True
        or adopted["training_authorized"] is not False
        or adopted["sealed_data_used"] is not False
    ):
        raise ValueError("reviewed v2 adoption scope differs")
    negative, held, coords, prior_ids = {}, {}, set(), set()
    for case in adopted["cases"]:
        cid = case["case_id"]
        if cid in prior_ids or cid not in TRND_IDS | ACQ_IDS:
            raise ValueError("duplicate or unknown reviewed case")
        prior_ids.add(cid)
        if cid not in lattice.CASE_IDS[case["dataset"]]:
            raise ValueError("reviewed source dataset differs")
        clauses = lattice.split_clauses(case["user_message"])
        if case["message_sha256"] != _sha(case["user_message"].encode("utf-8")):
            raise ValueError("reviewed source message hash differs")
        for proposal in case["candidates"]:
            rid = proposal["review_id"]
            pos = (proposal["clause_index"], proposal["start"], proposal["end"])
            index, start, end = pos
            if (
                not rid.startswith(cid + "-LV2-")
                or rid != f"{cid}-LV2-{proposal['candidate_id']}"
                or rid in negative
                or rid in held
                or (cid, *pos) in coords
                or any(type(value) is not int for value in pos)
                or not 1 <= index <= len(clauses)
                or not 0 <= start < end <= len(clauses[index - 1])
                or clauses[index - 1][start:end] != proposal["quote"]
                or _sha(proposal["quote"].encode("utf-8")) != proposal["quote_sha256"]
                or proposal["geometry_presence"] != "visible"
            ):
                raise ValueError("invalid reviewed v2 coordinate or ID")
            coords.add((cid, *pos))
            decision = proposal["adopted_decision"]
            if decision != proposal["proposed_decision"]:
                raise ValueError("adopted v2 decision differs from reviewed proposal")
            if (
                decision == "not_exact"
                and proposal["review_status"] == "adopted"
                and proposal["semantic_label"] == "not_exact"
                and proposal["training_eligible"] is True
                and proposal["candidate_selection_eligible"] is True
            ):
                negative[rid] = cid
            elif (
                decision == "hold"
                and proposal["review_status"] == "held"
                and proposal["semantic_label"] is None
                and proposal["training_eligible"] is False
                and proposal["candidate_selection_eligible"] is False
            ):
                held[rid] = cid
            else:
                raise ValueError("invalid reviewed v2 label")
    if len(prior_ids) != 44 or len(negative) != 235 or len(held) != 69 or len(coords) != 304:
        raise ValueError("reviewed v2 case or label counts differ")
    recovered = {}
    for row in adopted["existing_positive_reference_coordinates_excluded"]:
        rid = row["reference_id"]
        cid = row["case_id"]
        if rid in recovered or not rid.startswith(cid + "-") or cid not in TRND_IDS | ACQ_IDS:
            raise ValueError("invalid recovered reference ID")
        if (cid, row["clause_index"], row["start"], row["end"]) in coords:
            raise ValueError("recovered reference also appears as a new label")
        recovered[rid] = cid
    if set(recovered) != RECOVERED:
        raise ValueError("recovered reference coverage differs")
    availability = adopted["recovered_positive_reference_availability"]
    originals = {
        row["reference_id"]: row
        for row in adopted["existing_positive_reference_coordinates_excluded"]
    }
    if len(availability) != 5 or {row["reference_id"] for row in availability} != RECOVERED:
        raise ValueError("recovered availability coverage differs")
    for row in availability:
        if (
            any(row[key] != value for key, value in originals[row["reference_id"]].items())
            or row["existing_semantic_label"] != "exact"
            or row["existing_label_preserved"] is not True
            or row["previous_lattice_membership"] != "absent"
            or row["candidate_lattice_membership_v2"] != "visible"
            or row["prior_candidate_selection_eligible"] is not False
            or row["candidate_selection_eligible"] is not True
            or row["new_semantic_label_added"] is not False
        ):
            raise ValueError("recovered reference label or visibility differs")
    return negative, held, recovered


def _alias_rows(label_audit, reviewed):
    negative, held, _ = reviewed
    rows = {}
    approved = set()
    for row in label_audit["punctuation_aliases"]:
        rid = row["new_review_id"]
        cid = row["case_id"]
        decision = row["user_accepted_decision"]
        if (
            rid in rows
            or (negative if decision == "not_exact" else held if decision == "hold" else {}).get(
                rid
            )
            != cid
            or (
                row["prior_reviewed_id"] is not None
                and not row["prior_reviewed_id"].startswith(cid + "-")
            )
        ):
            raise ValueError("punctuation alias case or decision differs")
        rows[rid] = row
        if (
            row["prior_semantic_label"] == "not_exact"
            and row["prior_review_status"] == "adopted"
            and decision == "not_exact"
        ):
            approved.add(rid)
    if (
        len(rows) != 136
        or len(approved) != 20
        or approved != set(label_audit["approved_negative_aliases_to_prior_approved_negative"])
        or label_audit["new_exact_coordinate_collision_with_prior_reviewed_label"] != 0
        or label_audit["snapshot_sha256"] != lattice.SNAPSHOT_SHA256
    ):
        raise ValueError("punctuation alias audit differs")
    return rows, approved


def _partition(old, ids, reviewed, aliases, kind):
    if kind == "TRND":
        original_positive = old["positive_reference_ids"]
        original_negative = old["negative_suggestion_ids"]
        original_held = old["held_suggestion_ids_excluded"] + old["held_nd_proposal_ids_excluded"]
        original_quarantine = old["quarantined_suggestion_ids_excluded"]
        original_absent = old["absent_nd_reference_ids_excluded"]
        controls = old["no_anchor_control_ids"]
    else:
        original_positive = old["visible_positive_reference_ids"]
        original_negative = old["approved_negative_candidate_ids"]
        original_held = old["held_candidate_proposal_ids_excluded"]
        original_quarantine = []
        original_absent = old["absent_positive_reference_ids_excluded"]
        controls = old["no_event_control_case_ids"]
    negative, held, recovered = reviewed
    new_negative = sorted(rid for rid, cid in negative.items() if cid in ids)
    new_held = sorted(rid for rid, cid in held.items() if cid in ids)
    recovered_ids = sorted(rid for rid, cid in recovered.items() if cid in ids)
    if set(recovered_ids) != set(original_absent):
        raise ValueError("recovered IDs differ from historical absent references")
    positives = sorted(original_positive + recovered_ids)
    negatives = sorted(original_negative + new_negative)
    all_held = sorted(original_held + new_held)
    all_sets = [positives, negatives, all_held, original_quarantine]
    if any(len(set(values)) != len(values) for values in all_sets) or len(
        set().union(*map(set, all_sets))
    ) != sum(map(len, all_sets)):
        raise ValueError("overlapping v2 allocation candidate identity")
    if any(rid.split("-")[0] not in ids for values in all_sets for rid in values):
        raise ValueError("candidate crosses utterance allocation")
    alias_rows, approved_aliases = aliases
    partition_aliases = sorted(rid for rid, row in alias_rows.items() if row["case_id"] in ids)
    for rid in partition_aliases:
        row = alias_rows[rid]
        if row["prior_reviewed_id"] is not None:
            if (
                row["prior_review_status"] == "adopted"
                and row["prior_reviewed_id"] not in original_negative
            ):
                raise ValueError("approved punctuation twin not in same prior partition")
            if (
                row["prior_review_status"] == "held"
                and row["prior_reviewed_id"] not in original_held
            ):
                raise ValueError("held punctuation twin not in same prior partition")
    alias_negative = sorted(rid for rid in new_negative if rid in approved_aliases)
    # Punctuation twins retain labels/IDs; a conservative alternative count
    # avoids counting a duplicated prior negative twice. No training recipe is
    # prescribed, and other semantic overlap may remain.
    dedup_sensitivity = sorted(set(negatives) - set(alias_negative))
    return {
        "case_ids": sorted(ids),
        "allocation_group_ids": old["allocation_group_ids"].copy(),
        "prior_visible_positive_reference_ids": sorted(original_positive),
        "prior_absent_reference_ids_preserved": sorted(original_absent),
        "recovered_reference_ids_now_v2_visible": recovered_ids,
        "positive_reference_ids_v2_visible": positives,
        "prior_approved_negative_ids": sorted(original_negative),
        "new_approved_negative_ids": new_negative,
        "approved_negative_ids_v2": negatives,
        "prior_held_ids_excluded": sorted(original_held),
        "new_held_ids_excluded": new_held,
        "held_ids_excluded": all_held,
        "quarantined_ids_excluded": sorted(original_quarantine),
        "new_punctuation_alias_ids": partition_aliases,
        "new_approved_negative_punctuation_alias_ids": alias_negative,
        "approved_negative_ids_punctuation_alias_sensitivity": dedup_sensitivity,
        "no_event_control_case_ids": sorted(controls),
        "counts": {
            "utterances": len(ids),
            "allocation_groups": len(old["allocation_group_ids"]),
            "prior_visible_positive_references": len(original_positive),
            "recovered_positive_references_now_visible": len(recovered_ids),
            "positive_references_v2_visible": len(positives),
            "prior_approved_negatives": len(original_negative),
            "new_approved_negatives": len(new_negative),
            "approved_negatives_v2": len(negatives),
            "prior_held_excluded": len(original_held),
            "new_held_excluded": len(new_held),
            "held_excluded": len(all_held),
            "quarantined_excluded": len(original_quarantine),
            "new_punctuation_aliases": len(partition_aliases),
            "new_approved_negative_punctuation_aliases": len(alias_negative),
            "approved_negatives_punctuation_alias_sensitivity": len(dedup_sensitivity),
            "no_event_controls": len(controls),
        },
    }


def _allocation(old, group_map, scope_ids, reviewed, aliases, kind, lexical_edges=()):
    train = set(old["train"]["case_ids"])
    validation = set(old["validation"]["case_ids"])
    if train & validation or train | validation != scope_ids:
        raise ValueError("historical allocation case coverage differs")
    within_edges = [edge for edge in lexical_edges if {edge["left"], edge["right"]} <= scope_ids]
    if any((edge["left"] in train) != (edge["right"] in train) for edge in within_edges):
        raise ValueError("lexical near edge crosses partition")
    declared = [cid for members in group_map.values() for cid in members]
    if set(declared) != scope_ids or len(declared) != len(scope_ids):
        raise ValueError("historical allocation group coverage differs")
    if any(
        not (set(members) <= train or set(members) <= validation) for members in group_map.values()
    ):
        raise ValueError("historical allocation group crosses partition")
    for name, ids in (("train", train), ("validation", validation)):
        expected = {gid for gid, members in group_map.items() if set(members) <= ids}
        if set(old[name]["allocation_group_ids"]) != expected:
            raise ValueError("historical allocation group membership differs")
    t = _partition(old["train"], train, reviewed, aliases, kind)
    v = _partition(old["validation"], validation, reviewed, aliases, kind)
    for field, lookup in (
        ("new_approved_negative_ids", reviewed[0]),
        ("new_held_ids_excluded", reviewed[1]),
        ("recovered_reference_ids_now_v2_visible", reviewed[2]),
    ):
        a, b = set(t[field]), set(v[field])
        if a & b or a | b != {rid for rid, cid in lookup.items() if cid in scope_ids}:
            raise ValueError("new candidate allocation coverage differs")
    return {
        "scope": "preserved_historical_diagnostic_allocation_only",
        "allocation_groups": deepcopy(group_map),
        "cross_partition_group_ids": [],
        "lexical_near_edges_within_source_scope": len(within_edges),
        "cross_partition_lexical_near_edges": 0,
        "train": t,
        "validation": v,
        "independent_training_validation_release": False,
    }


def build_split(trnd, acq, adopted, label_audit):
    reviewed = _reviewed_candidates(adopted)
    # The successor never changes source lineage or authenticates new
    # independent groups by counting candidate-boundary variants.
    if (
        trnd["historical_tr_adopted_sha256"] != lattice.INPUT_HASHES["TR"]
        or trnd["nd_adopted_sha256"] != lattice.INPUT_HASHES["ND"]
        or acq["adopted_sha256"] != lattice.INPUT_HASHES["ACQ"]
    ):
        raise ValueError("historical source ledger lineage differs")
    aliases = _alias_rows(label_audit, reviewed)
    lexical = label_audit["exposed_utterance_lexical_audit"]
    lexical_edges = lexical["lexical_near_edges"]
    if (
        lexical["comparison_count"] != 44850
        or lexical["exact_normalized_pairs"]
        or len(lexical_edges) != 116
        or any(not {edge["left"], edge["right"]} <= TRND_IDS | ACQ_IDS for edge in lexical_edges)
    ):
        raise ValueError("exposed utterance lexical audit differs")
    _require_pins({"TRND": trnd, "ACQ": acq, "adopted": adopted, "label_audit": label_audit})
    trnd_diagnostic = _allocation(
        trnd["diagnostic_allocation"],
        trnd["audit"]["allocation_groups"],
        TRND_IDS,
        reviewed,
        aliases,
        "TRND",
        lexical_edges,
    )
    trnd_batch = _allocation(
        trnd["shared_nd_batch_sensitivity"],
        trnd["audit"]["shared_nd_batch_sensitivity_groups"],
        TRND_IDS,
        reviewed,
        aliases,
        "TRND",
        lexical_edges,
    )
    acq_allocation = _allocation(
        acq,
        acq["hard_provenance_audit"]["allocation_groups"],
        ACQ_IDS,
        reviewed,
        aliases,
        "ACQ",
        lexical_edges,
    )
    # Aggregate counts report data-scope membership only. ACQ and TR/ND are
    # intentionally NOT combined into a joint training/validation partition.
    totals = Counter()
    for alloc in (trnd_diagnostic, acq_allocation):
        for partition in ("train", "validation"):
            for field, num in alloc[partition]["counts"].items():
                if field != "allocation_groups":
                    totals[field] += num
    if (
        totals["positive_references_v2_visible"] != 326
        or totals["approved_negatives_v2"] != 865
        or totals["held_excluded"] != 135
        or totals["quarantined_excluded"] != 1
        or totals["approved_negatives_punctuation_alias_sensitivity"] != 845
        or totals["new_punctuation_aliases"] != 136
    ):
        raise ValueError("v2 source-scope totals differ")
    return {
        "scope": "exposed_development_separate_historical_allocation_views_lattice_v2_only",
        "input_sha256": {name: data[1] for name, data in PINS.items()},
        "geometry_snapshot_sha256": lattice.SNAPSHOT_SHA256,
        "aggregate_counts_are_not_combined_training_split": True,
        "aggregate_candidate_label_counts": dict(sorted(totals.items())),
        "exposed_utterance_lexical_audit_summary": {
            "comparison_count": lexical["comparison_count"],
            "normalized_exact_pairs": len(lexical["exact_normalized_pairs"]),
            "lexical_near_edges": len(lexical_edges),
            "cross_TR_ND_vs_ACQ_lexical_near_edges": sum(
                (edge["left"] in TRND_IDS) != (edge["right"] in TRND_IDS) for edge in lexical_edges
            ),
            "semantic_independence_established": False,
        },
        "candidate_scope": {
            "new_exact_labels": 0,
            "recovered_existing_positive_reference_availability": 5,
            "new_approved_not_exact_boundary_labels": 235,
            "new_held_candidates_excluded": 69,
            "exact_new_coordinate_collisions": 0,
            "new_punctuation_aliases_to_prior_baseline_coordinates": 136,
            "new_approved_negative_punctuation_aliases_to_prior_approved_negative": 20,
            "punctuation_alias_sensitivity_excludes_new_duplicate_only": True,
            "semantic_deduplication_established": False,
            "unlisted_candidates_are_negative": False,
            "complete_event_inventory_established": False,
        },
        "TR_ND": {
            "prior_split_sha256": PINS["TRND"][1],
            "diagnostic": trnd_diagnostic,
            "shared_nd_batch_sensitivity": trnd_batch,
            "prior_readiness": deepcopy(trnd["readiness"]),
        },
        "ACQ": {
            "prior_split_sha256": PINS["ACQ"][1],
            "preassigned": acq_allocation,
            "common_ai_generation_family_sensitivity": deepcopy(
                acq["semantic_stress"]["common_ai_generation_family_sensitivity"]
            ),
            "common_ai_family_has_feasible_disjoint_split": acq["semantic_stress"][
                "common_ai_family_has_feasible_disjoint_split"
            ],
            "prior_readiness": deepcopy(acq["readiness"]),
        },
        "readiness": {
            "training_validation_release": False,
            "training_authorized": False,
            "independent_test_prepared": False,
            "semantic_independence_established": False,
            "reason": "Candidate coverage and review do not change the inherited case/root/authoring-context groups, missing independent samples, or shared AI source uncertainty.",
        },
        "training_executed": False,
        "model_invoked": False,
        "sealed_data_used": False,
        "service_changed": False,
    }


def load_inputs():
    return tuple(json.loads(lattice._pinned(path, digest)) for path, digest, _ in PINS.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("lattice v2 split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
