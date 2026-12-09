"""Versioned allocation for separately reviewed additional event references.

Keep v1 untouched; no model, semantic independence claim, or sealed test read.
Only explicit candidate labels are allocated. Quarantined and held labels are not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter

from scripts import as_safety_training_semantic_audit as semantic
from scripts import as_safety_training_split as v1
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_inventory import load_inventory_adopted

OUTPUT = v1.OUTPUT.with_name("as-safety-span-training-split.v2.json")
V1_SHA256 = "2815575b725d20516b737a51afc2fdc6a562a6f82fd46de8415108e4fe89da56"
SEMANTIC_SHA256 = "d325a3a7dbf20772ebcfef5ecac6900929bcc13a9ff67f92c71e3bb77e7730c8"


def _semantic_audit():
    data = semantic.OUTPUT.read_bytes()
    if hashlib.sha256(data).hexdigest() != SEMANTIC_SHA256:
        raise ValueError("semantic audit differs")
    return json.loads(data)


def _previous():
    data = v1.OUTPUT.read_bytes()
    if hashlib.sha256(data).hexdigest() != V1_SHA256:
        raise ValueError("historical split differs")
    return json.loads(data)


def _partition(cases, audit, ids):
    positive, negative, held, quarantined = [], [], [], []
    categories, directions = Counter(), Counter()
    seen = set()
    for case in cases:
        if case["id"] not in ids:
            continue
        if (
            case["training_eligible"] is not True
            or case["all_events_review_status"] != "not_established"
            or case["ambiguity_review_status"] != "not_established"
            or case["label_scope"] != "adopted_candidate_reference_boundary_only"
            or case["complete_inventory_training_eligible"] is not False
        ):
            raise ValueError("candidate-only ledger scope differs")
        categories[case["category"]] += 1
        for ref in case["references"]:
            rid = ref["reference_id"]
            if (
                rid in seen
                or ref["training_eligible"] is not True
                or ref["semantic_label"] != "exact"
            ):
                raise ValueError("invalid positive")
            seen.add(rid)
            positive.append(rid)
            for candidate in ref["boundary_suggestions"]:
                sid = candidate["suggestion_id"]
                if sid in seen:
                    raise ValueError("duplicate candidate ID")
                seen.add(sid)
                direction = candidate.get("direction")
                if direction not in ("extended", "truncated"):
                    raise ValueError("invalid candidate direction")
                status = candidate["review_status"]
                if sid == v1.HELD_ID or status in ("held", "quarantined"):
                    if (
                        candidate["training_eligible"] is not False
                        or candidate["semantic_label"] is not None
                        or (status == "held") != (sid == v1.HELD_ID)
                    ):
                        raise ValueError("excluded candidate label differs")
                    (held if status == "held" else quarantined).append(sid)
                    continue
                if (
                    status != "adopted"
                    or candidate["training_eligible"] is not True
                    or candidate["semantic_label"] != "not_exact"
                ):
                    raise ValueError("invalid negative")
                negative.append(sid)
                directions[direction] += 1

    def group_ids(name):
        return [key for key, members in audit[name].items() if set(members) <= ids]

    lexical = group_ids("lexical_groups")
    allocation = group_ids("allocation_groups")
    families = group_ids("source_families")
    return {
        "case_ids": sorted(ids),
        "positive_reference_ids": sorted(positive),
        "negative_suggestion_ids": sorted(negative),
        "held_suggestion_ids_excluded": sorted(held),
        "quarantined_suggestion_ids_excluded": sorted(quarantined),
        "lexical_group_ids": lexical,
        "allocation_group_ids": allocation,
        "source_family_ids": families,
        "full_event_inventory_established": False,
        "unlisted_candidates_are_negative": False,
        "counts": {
            "utterances": len(ids),
            "positives": len(positive),
            "negatives": len(negative),
            "held_excluded": len(held),
            "quarantined_excluded": len(quarantined),
            "extended_negatives": directions["extended"],
            "truncated_negatives": directions["truncated"],
            "lexical_groups": len(lexical),
            "allocation_groups": len(allocation),
            "source_families": len(families),
            "category_utterances": dict(sorted(categories.items())),
        },
    }


def build_split(adopted, previous, semantic_audit):
    cases = sorted(adopted["cases"], key=lambda c: c["id"])
    ids = {c["id"] for c in cases}
    if len(cases) != 244 or ids != {f"TR{i:03}" for i in range(1, 245)}:
        raise ValueError("unexpected adopted cases")
    # Supplemental review provenance is an annotation source, not a new
    # utterance source. Keep the historical source families intact.
    original_cases = [
        {
            **case,
            "references": [
                ref
                for ref in case["references"]
                if ref["source_annotation_status"] != "user_adopted_supplement"
            ],
        }
        for case in cases
    ]
    audit = v1.audit_groups(original_cases)
    old_audit = previous["audit"]
    if audit != {key: old_audit[key] for key in audit}:
        raise ValueError("utterance grouping changed from v1")
    audit["excluded_exposed_es_comparison"] = old_audit["excluded_exposed_es_comparison"]
    train_ids = set(previous["train"]["case_ids"])
    validation_ids = set(previous["validation"]["case_ids"])
    if train_ids & validation_ids or train_ids | validation_ids != ids:
        raise ValueError("historical allocation invalid")
    audit["historical_allocation_groups"] = audit["allocation_groups"]
    families = semantic_audit["manually_reviewed_shared_contrast_families"]
    links = v1._chain(audit["historical_allocation_groups"])
    for family in families:
        members = sorted(family["train"] + family["validation"])
        if not set(members) <= ids:
            raise ValueError("unexpected semantic family ID")
        links.extend(zip(members, members[1:], strict=False))
    audit["manually_reviewed_shared_contrast_families"] = families
    audit["allocation_groups"] = {
        key: list(members) for key, members in v1.groups_for(ids, links).items()
    }
    if audit["allocation_groups"] != semantic_audit["proposed_conservative_allocation_groups"]:
        raise ValueError("semantic allocation constraints differ")
    target, selected = v1.select_validation(
        audit["allocation_groups"], {case["id"]: case["category"] for case in cases}
    )
    new_val_ids = {cid for group in selected for cid in audit["allocation_groups"][group]}
    audit["changed_partition_case_ids"] = sorted(validation_ids ^ new_val_ids)
    audit["semantic_template_reallocation_summary"] = semantic_audit["proposed_reallocation"]
    validation_ids = new_val_ids
    train_ids = ids - validation_ids
    train = _partition(cases, audit, train_ids)
    validation = _partition(cases, audit, validation_ids)
    counts = train["counts"], validation["counts"]
    summary = adopted["summary"]
    for field, count_key in (
        ("adopted_positive", "positives"),
        ("adopted_negative", "negatives"),
        ("held_suggestions", "held_excluded"),
        ("quarantined_suggestions", "quarantined_excluded"),
    ):
        if summary[field] != sum(c[count_key] for c in counts):
            raise ValueError(f"adoption count differs: {field}")
    if train["held_suggestion_ids_excluded"] + validation["held_suggestion_ids_excluded"] != [
        v1.HELD_ID
    ]:
        raise ValueError("held candidate missing")
    for name in ("lexical_groups", "source_families", "allocation_groups"):
        if any(
            not (set(group) <= train_ids or set(group) <= validation_ids)
            for group in audit[name].values()
        ):
            raise ValueError("group crosses allocation")
    all_candidate_ids = [
        cid
        for partition in (train, validation)
        for key in (
            "positive_reference_ids",
            "negative_suggestion_ids",
            "held_suggestion_ids_excluded",
            "quarantined_suggestion_ids_excluded",
        )
        for cid in partition[key]
    ]
    if len(all_candidate_ids) != len(set(all_candidate_ids)):
        raise ValueError("candidate appears in multiple partitions or label sets")
    readiness = dict(previous["readiness"])
    readiness.pop("known_additional_event_review_case_ids", None)
    readiness.update(
        {
            "train_allocation_group_shortfall": max(0, 100 - counts[0]["allocation_groups"]),
            "validation_allocation_group_shortfall": max(0, 30 - counts[1]["allocation_groups"]),
            "train_lexical_group_shortfall": max(0, 100 - counts[0]["lexical_groups"]),
            "validation_lexical_group_shortfall": max(0, 30 - counts[1]["lexical_groups"]),
            "validation_missing_source_categories": sorted(
                set(counts[0]["category_utterances"]) - set(counts[1]["category_utterances"])
            ),
            "full_event_inventory_established": False,
            "known_additional_event_review_case_ids": adopted["adoption"][
                "unresolved_inventory_review_case_ids"
            ],
            "semantic_template_audit_independence_established": False,
            "note": "Only explicitly reviewed contrast families were grouped. Remaining semantic overlap is possible; this development allocation cannot meet the independent group readiness targets.",
        }
    )
    return {
        "scope": "exposed_user_adopted_TR244_candidate_pair_train_validation_v2_only",
        "label_scope": {
            "assigned_labels": "adopted_reference_and_explicit_candidate_pairs_only",
            "full_event_inventory_established": False,
            "unlisted_candidates_are_negative": False,
            "full_event_evaluation_ready": False,
        },
        "adopted_sha256_canonical_json": hashlib.sha256(
            json.dumps(adopted, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "historical_split_sha256": V1_SHA256,
        "semantic_audit_sha256": SEMANTIC_SHA256,
        "selection_policy": "merge_v1_groups_with_reviewed_contrast_families_then_nearest_20_percent_and_category_balance_no_labels",
        "validation_target_utterances": target,
        "audit": audit,
        "train": train,
        "validation": validation,
        "readiness": readiness,
        "training_executed": False,
        "sealed_data_used": False,
        "semantic_dedup_deletions": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = (
        json.dumps(
            build_split(load_inventory_adopted(), _previous(), _semantic_audit()),
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    ).encode()
    if args.check:
        if OUTPUT.read_bytes() != output:
            raise ValueError("v2 split differs")
    else:
        publish_bytes(OUTPUT, output)
    print(hashlib.sha256(output).hexdigest())


if __name__ == "__main__":
    main()
