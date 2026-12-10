"""Provisional grouping of exposed TR244 and user-adopted ND32 anchors.

No model training or sealed evaluation read. Unreviewed ND negatives and
no-anchor controls do not create negative labels. Grouping is diagnostic only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from itertools import combinations

from scripts import as_safety_training_nd_semantic_audit as nd_semantic
from scripts import as_safety_training_split as prior
from scripts import as_safety_training_split_v2 as v2
from scripts.as_safety_training_artifact_io import publish_bytes
from scripts.as_safety_training_inventory import OUTPUT as TR_PATH
from scripts.as_safety_training_nd_review import OUTPUT as ND_PATH

TR_SHA256 = "8a48c4fe59d4af5e91a32287bd458fc476069f1c32048c1f4e2f9b91ee4bb842"
V2_SHA256 = "f0f9d285d47a397abbcd4e90ec336eee9cd682180d6cc3b50b10d83d09548b0d"
SEMANTIC_SHA256 = "8e72dc49cd0db874b93dcab85c757033a19836eadac0db5bec4164a437fc14f0"
ND_SHA256 = "02148e2397802f6577d0945a479c88958021b850054d40e27bcace9ca325a960"
# File SHA-256 protects CLI inputs. Canonical JSON pins protect direct callers
# that supply already-parsed records or mutate a loaded object before use.
TR_CANONICAL_SHA256 = "29c0a156efd2d982bf868901aaa6ee7a3c141974ab3ff65ccbe3111c05763d4c"
ND_CANONICAL_SHA256 = "b0ab84af72ee540607c0c2edc788f63efe2d74814afd345af5b94e91216fb3e3"
V2_CANONICAL_SHA256 = "7c75868b9b37320adb15ad9a4e3745c1f43a74c563652337674926d54d5e2ddf"
SEMANTIC_CANONICAL_SHA256 = "2a01ec4271f81c6e801f1cb3576451191f8400aa74a48e9b926ebab960ac74fb"
OUTPUT = v2.OUTPUT.with_name("as-safety-span-training-split.v3.json")
TR_IDS = {f"TR{i:03}" for i in range(1, 245)}
ND_IDS = {f"ND{i:02}" for i in range(1, 33)}
ABSENT_ND_REFERENCE = "ND17-E01"
PENDING_QUARANTINE_ID = "TR179-E01-HN01"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _require_canonical(value, name, expected):
    if _sha(_canonical(value)) != expected:
        raise ValueError(f"canonical pinned input differs: {name}")


def _pinned(path, digest):
    if path.is_symlink():
        raise ValueError("pinned input differs: symlink")
    data = path.read_bytes()
    if _sha(data) != digest:
        raise ValueError("pinned input differs")
    return json.loads(data)


def _lexical_audit(cases):
    normalized = {case["id"]: prior.normalize(case["user_message"]) for case in cases}
    ids = sorted(normalized)
    grams = {cid: prior.trigrams(normalized[cid]) for cid in ids}
    exact, near = [], []
    for left, right in combinations(ids, 2):
        if normalized[left] == normalized[right]:
            exact.append((left, right))
        intersection = len(grams[left] & grams[right])
        union = len(grams[left] | grams[right])
        if union and intersection * 10 >= union * 3:
            near.append(
                {
                    "left": left,
                    "right": right,
                    "intersection": intersection,
                    "union": union,
                    "jaccard": round(intersection / union, 8),
                }
            )
    links = [*exact, *((edge["left"], edge["right"]) for edge in near)]
    groups = {k: list(v) for k, v in prior.groups_for(ids, links).items()}
    return {
        "normalization": "NFC_remove_all_whitespace",
        "lexical_similarity": "set_character_trigram_Jaccard",
        "threshold": 0.30,
        "comparison_count": len(ids) * (len(ids) - 1) // 2,
        "exact_pairs": exact,
        "near_edges": near,
        "lexical_groups": groups,
    }, links


def _case_labels(tr, nd, previous):
    labels = {}
    for case in tr:
        cid = case["id"]
        if cid in labels:
            raise ValueError("duplicate case ID")
        labels[cid] = {
            "positives": [],
            "negatives": [],
            "held": [],
            "quarantined": [],
            "absent": [],
            "pending": [],
            "no_anchor_control": False,
        }
        for ref in case["references"]:
            if ref["semantic_label"] != "exact" or ref["training_eligible"] is not True:
                raise ValueError("invalid historical positive")
            labels[cid]["positives"].append(ref["reference_id"])
            for proposal in ref["boundary_suggestions"]:
                label, status, eligible = (
                    proposal["semantic_label"],
                    proposal["review_status"],
                    proposal["training_eligible"],
                )
                pid = proposal["suggestion_id"]
                if status == "adopted" and label == "not_exact" and eligible is True:
                    key = "negatives"
                elif status in ("held", "quarantined") and label is None and eligible is False:
                    key = status
                else:
                    raise ValueError("invalid historical candidate")
                labels[cid][key].append(pid)
    for kind, field in (
        ("positives", "positive_reference_ids"),
        ("negatives", "negative_suggestion_ids"),
        ("held", "held_suggestion_ids_excluded"),
        ("quarantined", "quarantined_suggestion_ids_excluded"),
    ):
        collected = sorted(pid for case in labels.values() for pid in case[kind])
        prior_ids = sorted(
            pid for partition in ("train", "validation") for pid in previous[partition][field]
        )
        if collected != prior_ids:
            raise ValueError("historical candidate IDs differ")
    for case in nd:
        cid = case["id"]
        if cid in labels:
            raise ValueError("duplicate case ID")
        if (
            case["review_status"] != "adopted"
            or case["complete_event_inventory_established"] is not False
        ):
            raise ValueError("unreviewed ND case")
        labels[cid] = {
            "positives": [],
            "negatives": [],
            "held": [],
            "quarantined": [],
            "absent": [],
            "pending": [],
            "no_anchor_control": case["risk_mention_status"] == "none",
        }
        if case["risk_mention_status"] not in ("none", "anchors_adopted") or labels[cid][
            "no_anchor_control"
        ] != (not case["references"]):
            raise ValueError("ND no-anchor status differs")
        for ref in case["references"]:
            rid = ref["reference_id"]
            if ref["semantic_label"] != "exact":
                raise ValueError("unapproved ND anchor")
            if ref["lattice_membership"] == "visible" and ref["training_eligible"] is True:
                labels[cid]["positives"].append(rid)
            elif (
                rid == ABSENT_ND_REFERENCE
                and ref["lattice_membership"] == "absent"
                and ref["training_eligible"] is False
            ):
                labels[cid]["absent"].append(rid)
            else:
                raise ValueError("ND anchor eligibility differs")
        for proposal in case["candidate_review_proposals"]:
            if (
                proposal["review_status"] != "unreviewed"
                or proposal["semantic_label"] is not None
                or proposal["training_eligible"] is not False
            ):
                raise ValueError("ND candidate is not yet reviewed")
            labels[cid]["pending"].append(proposal["proposal_id"])
    all_candidate_ids = [
        pid
        for case in labels.values()
        for key in ("positives", "negatives", "held", "quarantined", "absent", "pending")
        for pid in case[key]
    ]
    if len(set(all_candidate_ids)) != len(all_candidate_ids):
        raise ValueError("duplicate candidate ID")
    counts = Counter(
        {
            key: sum(len(case[key]) for case in labels.values())
            for key in ("positives", "negatives", "held", "quarantined", "absent", "pending")
        }
    )
    if (
        any(
            counts[k] != n
            for k, n in (
                ("positives", 305),
                ("negatives", 473),
                ("held", 1),
                ("quarantined", 1),
                ("absent", 1),
            )
        )
        or sum(case["no_anchor_control"] for case in labels.values()) != 6
    ):
        raise ValueError("adopted candidate counts differ")
    if [pid for c in labels.values() for pid in c["held"]] != [prior.HELD_ID] or [
        pid for c in labels.values() for pid in c["quarantined"]
    ] != [PENDING_QUARANTINE_ID]:
        raise ValueError("historical exclusions differ")
    return labels


def _summarize(ids, groups, labels, categories):
    selected = sorted(ids)
    fields = {
        "positive_reference_ids": "positives",
        "negative_suggestion_ids": "negatives",
        "held_suggestion_ids_excluded": "held",
        "quarantined_suggestion_ids_excluded": "quarantined",
        "absent_nd_reference_ids_excluded": "absent",
        "pending_nd_proposal_ids_excluded": "pending",
    }
    summary = {
        key: sorted(pid for cid in selected for pid in labels[cid][source])
        for key, source in fields.items()
    }
    summary.update(
        {
            "case_ids": selected,
            "allocation_group_ids": [key for key, members in groups.items() if set(members) <= ids],
            "no_anchor_control_ids": [cid for cid in selected if labels[cid]["no_anchor_control"]],
        }
    )
    summary["counts"] = {
        "utterances": len(ids),
        "allocation_groups": len(summary["allocation_group_ids"]),
        "category_utterances": dict(sorted(Counter(categories[cid] for cid in ids).items())),
        "historical_utterances": len(ids & TR_IDS),
        "nd_utterances": len(ids & ND_IDS),
        "nd_assignable_positive_anchors": sum(
            len(labels[cid]["positives"]) for cid in ids & ND_IDS
        ),
        **{source: len(summary[key]) for key, source in fields.items()},
        "no_anchor_controls": len(summary["no_anchor_control_ids"]),
    }
    return summary


def _allocate(groups, labels, categories):
    """Choose partitions using utterance size and category only, then test viability."""
    if len(groups) < 2:
        return {
            "status": "infeasible_single_allocation_group",
            "validation_target_utterances": 55,
            "train": None,
            "validation": None,
            "both_partitions_have_both_binary_labels": False,
            "usable_for_training_or_validation": False,
            "training_ready": False,
            "unassigned_case_ids": sorted(categories),
        }
    target, selected = prior.select_validation(groups, categories)
    val_ids = {cid for group in selected for cid in groups[group]}
    train_ids = categories.keys() - val_ids
    train = _summarize(train_ids, groups, labels, categories)
    val = _summarize(val_ids, groups, labels, categories)
    usable = all(p["counts"]["positives"] and p["counts"]["negatives"] for p in (train, val))
    return {
        "status": "diagnostic_allocation_only"
        if usable
        else "diagnostic_allocation_missing_binary_class",
        "nearest_target_selected_without_labels": True,
        "largest_conservative_group_utterances": max(map(len, groups.values())),
        "validation_target_utterances": target,
        "train": train,
        "validation": val,
        "both_partitions_have_both_binary_labels": usable,
        "usable_for_training_or_validation": False,
        "validation_target_shortfall_utterances": max(0, target - val["counts"]["utterances"]),
        "validation_fraction": round(val["counts"]["utterances"] / len(categories), 8),
        "training_ready": False,
        "train_allocation_group_shortfall": max(0, 100 - train["counts"]["allocation_groups"]),
        "validation_allocation_group_shortfall": max(0, 30 - val["counts"]["allocation_groups"]),
        "train_missing_categories": sorted(
            set(categories.values()) - set(train["counts"]["category_utterances"])
        ),
        "validation_missing_categories": sorted(
            set(categories.values()) - set(val["counts"]["category_utterances"])
        ),
        "unassigned_case_ids": [],
    }


def build_split(tr_adopted, nd_adopted, previous, semantic):
    tr, nd = tr_adopted["cases"], nd_adopted["cases"]
    if (
        len(tr) != 244
        or {c["id"] for c in tr} != TR_IDS
        or len(nd) != 32
        or {c["id"] for c in nd} != ND_IDS
    ):
        raise ValueError("unexpected case coverage")
    if _sha(_canonical(tr_adopted)) != previous["adopted_sha256_canonical_json"]:
        raise ValueError("historical labels differ from v2 split")
    cases = tr + nd
    ids = TR_IDS | ND_IDS
    categories = {c["id"]: c["category"] for c in cases}
    labels = _case_labels(tr, nd, previous)
    audit, lexical_links = _lexical_audit(cases)
    if audit["exact_pairs"]:
        raise ValueError("exact normalized duplicate requires label reconciliation")
    historical_groups = previous["audit"]["allocation_groups"]
    links = [*lexical_links, *prior._chain(historical_groups)]
    # Additional conservative semantic links come from reviewed contrast designs,
    # not all template flags. The shared batch sensitivity is reported separately.
    if semantic["input_sha256"][v2.OUTPUT.name] != V2_SHA256:
        raise ValueError("semantic source allocation differs")
    if (
        semantic["input_sha256"]["nlu_safety_span_new_independent_training_review.md"]
        != nd_adopted["adoption"]["review_sha256"]
    ):
        raise ValueError("semantic ND review source differs")
    declared_nd_pairs = {}
    for case in nd:
        declared_nd_pairs.setdefault(case["pair_family"], []).append(case["id"])
    if sorted(
        sorted(members) for members in declared_nd_pairs.values() if len(members) > 1
    ) != sorted(sorted(members) for members in semantic["intentional_nd_design_pairs"]):
        raise ValueError("ND intentional design pairs differ")
    families = [
        *(
            {"family": f"intentional_pair_{i:02}", "members": pair}
            for i, pair in enumerate(semantic["intentional_nd_design_pairs"], 1)
        ),
        *(
            {"family": row["family"], "members": row["case_ids"]}
            for row in semantic["manual_cross_design_families"]
        ),
    ]
    for family in families:
        members = sorted(family["members"])
        if (
            len(members) < 2
            or len(set(members)) != len(members)
            or not set(members) <= ids
            or not set(members) & ND_IDS
        ):
            raise ValueError("invalid reviewed family")
        links.extend(zip(members, members[1:], strict=False))
    groups = {k: list(v) for k, v in prior.groups_for(ids, links).items()}
    # The Python audit function returns tuple members; JSON replay returns
    # lists with identical IDs and order. Normalize container representation.
    semantic_groups = {key: list(members) for key, members in semantic["allocation_groups"].items()}
    if groups != semantic_groups:
        raise ValueError("semantic allocation groups differ")
    batch_links = [*links, *zip(sorted(ND_IDS), sorted(ND_IDS)[1:], strict=False)]
    batch_groups = {k: list(v) for k, v in prior.groups_for(ids, batch_links).items()}
    pending_count = sum(len(row["pending"]) for row in labels.values())
    if pending_count != nd_adopted["summary"]["unreviewed_distinct_candidate_proposals"]:
        raise ValueError("pending ND proposal count differs")
    # Explicit field checks above provide useful errors. The canonical pins
    # also reject structurally valid substitutions that alter frozen lineage.
    for value, name, expected in (
        (tr_adopted, "TR ledger", TR_CANONICAL_SHA256),
        (nd_adopted, "ND ledger", ND_CANONICAL_SHA256),
        (previous, "v2 split", V2_CANONICAL_SHA256),
        (semantic, "ND semantic audit", SEMANTIC_CANONICAL_SHA256),
    ):
        _require_canonical(value, name, expected)
    diagnostic = _allocate(groups, labels, categories)
    batch = _allocate(batch_groups, labels, categories)
    return {
        "scope": "exposed_TR244_and_ND32_adopted_anchor_provisional_development_allocation_only",
        "historical_v2_sha256": V2_SHA256,
        "historical_tr_adopted_sha256": TR_SHA256,
        "nd_adopted_sha256": ND_SHA256,
        "nd_adopted_sha256_canonical_json": _sha(_canonical(nd_adopted)),
        "semantic_audit_sha256": SEMANTIC_SHA256,
        "semantic_audit_sha256_canonical_json": _sha(_canonical(semantic)),
        "label_scope": {
            "approved_nd_anchor_labels": 27,
            "assignable_nd_anchor_labels": 26,
            "absent_nd_anchor_excluded": ABSENT_ND_REFERENCE,
            "approved_nd_negative_labels": 0,
            "unreviewed_nd_candidate_proposals_excluded": pending_count,
            "unlisted_candidates_are_negative": False,
            "full_event_inventory_established": False,
            "no_anchor_controls_are_binary_negatives": False,
        },
        "audit": {
            **audit,
            "historical_allocation_groups": historical_groups,
            "reviewed_families": families,
            "allocation_groups": groups,
            "shared_nd_batch_sensitivity_groups": batch_groups,
            "all_nd_cases_share_ai_generation_batch": True,
            "semantic_independence_proven": False,
            "semantic_dedup_deletions": 0,
            "nd_to_tr": semantic["nd_to_tr"],
            "nd_within": semantic["nd_within"],
        },
        "diagnostic_allocation": diagnostic,
        "shared_nd_batch_sensitivity": batch,
        "readiness": {
            "target_train_independent_groups": 100,
            "target_validation_independent_groups": 30,
            "semantic_independence_proven": False,
            "independent_test_prepared": False,
            "training_ready": False,
            "training_authorized": False,
            "split_release_status": "infeasible_for_training_and_independent_validation",
            "reason": "Conservative grouping links most utterances into one component; residual overlap, missing label coverage and independent group counts remain unresolved.",
            "new_nd_negatives_pending_user_review": True,
            "complete_event_inventory_established": False,
        },
        "training_executed": False,
        "sealed_data_used": False,
        "service_model_changed": False,
    }


def load_inputs():
    return (
        _pinned(TR_PATH, TR_SHA256),
        _pinned(ND_PATH, ND_SHA256),
        _pinned(v2.OUTPUT, V2_SHA256),
        _pinned(nd_semantic.OUTPUT, SEMANTIC_SHA256),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = (json.dumps(build_split(*load_inputs()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.is_symlink() or OUTPUT.read_bytes() != data:
            raise ValueError("provisional split differs")
    else:
        publish_bytes(OUTPUT, data)
    print(_sha(data))


if __name__ == "__main__":
    main()
