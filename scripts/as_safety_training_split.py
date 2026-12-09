"""Group-disjoint development allocation of the user-adopted TR review.

No model inference, candidate generation, training, or sealed evaluation data is
used. The assigned labels cover only specifically adopted reference/candidate
pairs, not an exhaustive event inventory. Lexical similarity links are
conservative grouping constraints, not evidence of semantic duplication or
independence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from scripts import run_as_safety_inventory_selection as prior
from scripts.as_safety_training_adoption import load_adopted

THRESHOLD_NUMERATOR = 3
THRESHOLD_DENOMINATOR = 10
VALIDATION_NUMERATOR = 1
VALIDATION_DENOMINATOR = 5
ORACLE_FAMILY = "RE/V-oracle-revision-family"
HELD_ID = "TR170-E02-HN01"
ADDITIONAL_EVENT_REVIEW_IDS = ("TR108", "TR123")
OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "evals/structured_nlu/data/ai_heldout/as-safety-span-training-split.v1.json"
)


def normalize(text):
    """Reuse the NFC + whitespace-removal definition of the previous audits."""
    if type(text) is not str:
        raise ValueError("utterance must be a string")
    value = re.sub(r"\s+", "", unicodedata.normalize("NFC", text))
    if not value:
        raise ValueError("empty normalized utterance")
    return value


def trigrams(text):
    return {text[i : i + 3] for i in range(len(text) - 2)}


def groups_for(ids, links):
    """Stable connected components, independent of edge input order."""
    parent = dict.fromkeys(ids)

    def root(item):
        while parent[item] is not None:
            item = parent[item]
        return item

    for left, right in links:
        a, b = root(left), root(right)
        if a != b:
            low, high = sorted((a, b))
            parent[high] = low
    groups = defaultdict(list)
    for item in sorted(ids):
        groups[root(item)].append(item)
    return {key: tuple(values) for key, values in sorted(groups.items())}


def _chain(groups):
    return [
        (left, right)
        for members in groups.values()
        for left, right in zip(members, members[1:], strict=False)
    ]


def source_families(case):
    """Dataset-file family; the RE and V existing revision family stays together."""
    if not case["references"]:
        raise ValueError("case lacks source provenance")
    if case["category"] == "oracle_reference":
        if any(not ref.get("original_source_file") for ref in case["references"]):
            raise ValueError("oracle provenance missing")
        return (ORACLE_FAMILY,)
    return tuple(sorted({ref["source_file"] for ref in case["references"]}))


def audit_groups(cases):
    """Compute exact duplicate, lexical-edge and allocation components."""
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids) or any(type(x) is not str or not x.strip() for x in ids):
        raise ValueError("invalid or duplicate case ID")
    normalized = {}
    exact_groups, family_groups = defaultdict(list), defaultdict(list)
    for case in sorted(cases, key=lambda case: case["id"]):
        cid = case["id"]
        normalized[cid] = normalize(case["user_message"])
        exact_groups[normalized[cid]].append(cid)
        for family in source_families(case):
            family_groups[family].append(cid)
    exact = [tuple(members) for members in exact_groups.values() if len(members) > 1]
    exact_links = _chain(exact_groups)
    grams = {cid: trigrams(text) for cid, text in normalized.items()}
    near_edges = []
    for left, right in combinations(sorted(ids), 2):
        intersection = len(grams[left] & grams[right])
        union = len(grams[left] | grams[right])
        # Integer comparisons avoid float boundary rounding. Empty sets are
        # handled solely by the exact-normalization links.
        if union and intersection * THRESHOLD_DENOMINATOR >= union * THRESHOLD_NUMERATOR:
            near_edges.append(
                {
                    "left": left,
                    "right": right,
                    "intersection": intersection,
                    "union": union,
                    "jaccard": round(intersection / union, 8),
                }
            )
    lexical_links = [*exact_links, *((e["left"], e["right"]) for e in near_edges)]
    lexical = groups_for(ids, lexical_links)
    allocation = groups_for(ids, [*lexical_links, *_chain(family_groups)])
    return {
        "normalization": "NFC_remove_all_whitespace",
        "normalized_unique_utterances": len(exact_groups),
        "normalized_exact_duplicates": [list(members) for members in exact],
        "normalized_duplicate_case_count": sum(len(members) - 1 for members in exact),
        "lexical_similarity": "set_character_trigram_Jaccard",
        "lexical_similarity_threshold": THRESHOLD_NUMERATOR / THRESHOLD_DENOMINATOR,
        "lexical_threshold_is_new_development_heuristic": True,
        "lexical_near_edges": near_edges,
        "lexical_groups": {key: list(members) for key, members in lexical.items()},
        "source_families": {
            key: sorted(set(members)) for key, members in sorted(family_groups.items())
        },
        "allocation_groups": {key: list(members) for key, members in allocation.items()},
    }


def audit_exposed_es(cases):
    """Compare against prior exposed ES only; never assign these historical cases."""
    es = prior.fixture()
    normalized_es = {case["id"]: normalize(case["user_message"]) for case in es}
    grams_es = {cid: trigrams(text) for cid, text in normalized_es.items()}
    exact, near = [], []
    for case in sorted(cases, key=lambda case: case["id"]):
        cid = case["id"]
        text = normalize(case["user_message"])
        grams = trigrams(text)
        for eid, other in sorted(normalized_es.items()):
            if text == other:
                exact.append({"case_id": cid, "exposed_es_id": eid})
            shared = len(grams & grams_es[eid])
            union = len(grams | grams_es[eid])
            if union and shared * THRESHOLD_DENOMINATOR >= union * THRESHOLD_NUMERATOR:
                near.append(
                    {
                        "case_id": cid,
                        "exposed_es_id": eid,
                        "intersection": shared,
                        "union": union,
                        "jaccard": round(shared / union, 8),
                    }
                )
    return {
        "reviewed_exposed_fixture_sha256": prior.FIXTURE_SHA,
        "excluded_historical_cases": sorted(normalized_es),
        "comparison_count": len(cases) * len(es),
        "normalized_exact_matches": exact,
        "lexical_near_edges": near,
        "historical_es_is_assigned": False,
    }


def select_validation(allocation_groups, categories):
    """Minimize 80/20 size error then category error, without label access."""
    sizes = {group: len(members) for group, members in allocation_groups.items()}
    total = sum(sizes.values())
    if total < 2 or len(sizes) < 2:
        raise ValueError("disjoint split impossible")
    category_names = sorted(set(categories.values()))
    totals = Counter(categories.values())
    target = (total * VALIDATION_NUMERATOR + VALIDATION_DENOMINATOR // 2) // VALIDATION_DENOMINATOR
    # Store distinct size/category-count states, retaining the stable smallest
    # group-ID tuple for ties. The criterion uses no event or candidate labels.
    possible = {(0, *(0 for _ in category_names)): ()}
    for group, size in sorted(sizes.items()):
        counts = Counter(categories[cid] for cid in allocation_groups[group])
        delta = (size, *(counts[name] for name in category_names))
        for state, selection in list(possible.items()):
            next_state = tuple(a + b for a, b in zip(state, delta, strict=True))
            next_selection = (*selection, group)
            if next_state not in possible or next_selection < possible[next_state]:
                possible[next_state] = next_selection
    selected = min(
        ((state, groups) for state, groups in possible.items() if 0 < state[0] < total),
        key=lambda item: (
            abs(VALIDATION_DENOMINATOR * item[0][0] - total),
            sum(
                abs(VALIDATION_DENOMINATOR * value - totals[name])
                for name, value in zip(category_names, item[0][1:], strict=True)
            ),
            item[1],
        ),
    )
    return target, selected[1]


def _partition(cases, audit, ids):
    lexical = [group for group, members in audit["lexical_groups"].items() if set(members) <= ids]
    allocation = [
        group for group, members in audit["allocation_groups"].items() if set(members) <= ids
    ]
    source_families_ = [
        group for group, members in audit["source_families"].items() if set(members) <= ids
    ]
    positives, negatives, held = [], [], []
    by_category = Counter()
    by_type = Counter()
    candidate_ids = set()
    for case in sorted(cases, key=lambda case: case["id"]):
        if case["id"] not in ids:
            continue
        if case["training_eligible"] is not True:
            raise ValueError("unapproved case")
        if (
            case["all_events_review_status"] != "not_established"
            or case["ambiguity_review_status"] != "not_established"
            or case["label_scope"] != "adopted_candidate_reference_boundary_only"
            or case["complete_inventory_training_eligible"] is not False
        ):
            raise ValueError("full event inventory was not established by this adoption")
        by_category[case["category"]] += 1
        for ref in case["references"]:
            reference_id = ref["reference_id"]
            if reference_id in candidate_ids:
                raise ValueError("duplicate reference ID")
            candidate_ids.add(reference_id)
            if ref["training_eligible"] is not True or ref["semantic_label"] != "exact":
                raise ValueError("unapproved positive")
            positives.append(reference_id)
            for suggestion in ref["boundary_suggestions"]:
                sid = suggestion["suggestion_id"]
                if sid in candidate_ids:
                    raise ValueError("duplicate suggestion ID")
                candidate_ids.add(sid)
                if sid == HELD_ID:
                    if (
                        suggestion["training_eligible"] is not False
                        or suggestion["semantic_label"] is not None
                    ):
                        raise ValueError("held candidate received label")
                    held.append(sid)
                    continue
                if (
                    suggestion["training_eligible"] is not True
                    or suggestion["semantic_label"] != "not_exact"
                ):
                    raise ValueError("unapproved negative")
                if suggestion["direction"] not in ("extended", "truncated"):
                    raise ValueError("unrecognized negative direction")
                negatives.append(sid)
                by_type[suggestion["direction"]] += 1
    return {
        "case_ids": sorted(ids),
        "full_event_inventory_established": False,
        "known_additional_event_review_case_ids": [
            cid for cid in ADDITIONAL_EVENT_REVIEW_IDS if cid in ids
        ],
        "unlisted_candidates_are_negative": False,
        "positive_reference_ids": positives,
        "negative_suggestion_ids": negatives,
        "held_suggestion_ids_excluded": held,
        "lexical_group_ids": lexical,
        "allocation_group_ids": allocation,
        "source_family_ids": source_families_,
        "counts": {
            "utterances": len(ids),
            "lexical_groups": len(lexical),
            "allocation_groups": len(allocation),
            "source_families": len(source_families_),
            "positives": len(positives),
            "negatives": len(negatives),
            "extended_negatives": by_type["extended"],
            "truncated_negatives": by_type["truncated"],
            "held_excluded": len(held),
            "category_utterances": dict(sorted(by_category.items())),
        },
    }


def build_split(adopted):
    """Return deterministic assignment manifest without duplicating message text."""
    cases = adopted["cases"]
    review_cases = tuple(sorted(case["id"] for case in cases if case["all_events_review_notes"]))
    if review_cases != ADDITIONAL_EVENT_REVIEW_IDS:
        raise ValueError("known additional event review cases differ")
    audit = audit_groups(cases)
    audit["excluded_exposed_es_comparison"] = audit_exposed_es(cases)
    target, validation_groups = select_validation(
        audit["allocation_groups"], {case["id"]: case["category"] for case in cases}
    )
    validation_ids = {
        cid for group in validation_groups for cid in audit["allocation_groups"][group]
    }
    all_ids = {case["id"] for case in cases}
    train_ids = all_ids - validation_ids
    # A normalized collision requires label reconciliation before any true
    # deduplication. The present frozen set has zero; do not silently drop data.
    if audit["normalized_duplicate_case_count"]:
        raise ValueError("normalized exact duplicate requires reconciliation")
    train = _partition(cases, audit, train_ids)
    validation = _partition(cases, audit, validation_ids)
    counts = train["counts"], validation["counts"]
    if (
        len(cases) != 244
        or sum(c["positives"] for c in counts) != 250
        or sum(c["negatives"] for c in counts) != 474
        or train["held_suggestion_ids_excluded"] + validation["held_suggestion_ids_excluded"]
        != [HELD_ID]
    ):
        raise ValueError("frozen adoption counts differ")
    if any(
        (edge["left"] in train_ids) != (edge["right"] in train_ids)
        for edge in audit["lexical_near_edges"]
    ):
        raise ValueError("lexical near edge crosses allocation")
    if any(
        not (set(group) <= train_ids or set(group) <= validation_ids)
        for group in audit["source_families"].values()
    ):
        raise ValueError("source family crosses allocation")
    readiness = {
        "proposed_train_independent_groups": 100,
        "proposed_validation_independent_groups": 30,
        "train_allocation_group_shortfall": max(0, 100 - counts[0]["allocation_groups"]),
        "train_lexical_group_shortfall": max(0, 100 - counts[0]["lexical_groups"]),
        "validation_lexical_group_shortfall": max(0, 30 - counts[1]["lexical_groups"]),
        "validation_missing_source_categories": sorted(
            set(counts[0]["category_utterances"]) - set(counts[1]["category_utterances"])
        ),
        "validation_allocation_group_shortfall": max(0, 30 - counts[1]["allocation_groups"]),
        "semantic_independence_proven": False,
        "independent_test_prepared": False,
        "training_authorized_by_this_manifest": False,
        "training_readiness_established": False,
        "full_event_inventory_established": False,
        "known_additional_event_review_case_ids": list(ADDITIONAL_EVENT_REVIEW_IDS),
        "note": "Allocation blocks and lexical groups are not verified independent semantic samples.",
    }
    return {
        "scope": "exposed_user_adopted_TR244_candidate_pair_train_validation_only",
        "label_scope": {
            "assigned_labels": "adopted_reference_and_explicit_candidate_pairs_only",
            "full_event_inventory_established": False,
            "unlisted_candidates_are_negative": False,
            "full_event_evaluation_ready": False,
            "known_additional_event_review_case_ids": list(ADDITIONAL_EVENT_REVIEW_IDS),
        },
        "adopted_sha256_canonical_json": hashlib.sha256(
            json.dumps(adopted, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "selection_policy": "nearest_20_percent_utterances_then_category_balance_no_labels_lexicographic_tie",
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
    parser.add_argument("--check", action="store_true", help="verify existing split bytes")
    args = parser.parse_args()
    output = (json.dumps(build_split(load_adopted()), ensure_ascii=False, indent=2) + "\n").encode()
    if args.check:
        if OUTPUT.read_bytes() != output:
            raise ValueError("split manifest differs")
    else:
        with OUTPUT.open("xb") as stream:
            stream.write(output)
    print(hashlib.sha256(output).hexdigest())


if __name__ == "__main__":
    main()
