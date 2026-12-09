"""Offline inventory of exposed ES boundary-pair opportunities (not training data).

Only the hash-pinned ES development fixture and its existing recorded model
candidate scope are used. Structural nonmatches are proposals for human
review, not independent semantic negative labels. No sealed data or model
calls are used and no utterance or candidate text is emitted.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import build_event_lattice
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_pointwise as pointwise

COUNT_FIELDS = (
    "candidate_count",
    "gold_count",
    "included_gold_count",
    "nonexact_count",
    "group_count",
    "positive_group_count",
    "positive_pair_group_count",
    "gold_absent_group_count",
    "gold_absent_candidate_count",
    "same_end_pair_count",
    "extended_pair_count",
    "truncated_pair_count",
    "same_end_unique_nonexact_count",
    "cross_gold_overlap_pair_count",
)


def _group_by_end(candidates):
    groups = defaultdict(list)
    for candidate in candidates:
        groups[(candidate.clause_index, candidate.end)].append(candidate)
    return tuple(groups.values())


def summarize_case(case_id, gold_keys, groups):
    """Count exact anchors and same-group/same-end boundary alternatives."""
    gold = set(gold_keys)
    if len(gold) != len(gold_keys):
        raise ValueError("duplicate gold event anchor")
    counts = Counter(dict.fromkeys(COUNT_FIELDS, 0))
    counts["gold_count"] = len(gold)
    included = set()
    candidates_seen = set()
    alternatives = set()
    for group in groups:
        keys = [prior.candidate_key(candidate) for candidate in group]
        if not keys or len(keys) != len(set(keys)) or candidates_seen.intersection(keys):
            raise ValueError("candidate groups overlap or are empty")
        candidates_seen.update(keys)
        positives = set(keys).intersection(gold)
        nonexact = set(keys).difference(gold)
        included.update(positives)
        counts["candidate_count"] += len(keys)
        counts["group_count"] += 1
        counts["nonexact_count"] += len(nonexact)
        if positives:
            counts["positive_group_count"] += 1
        else:
            counts["gold_absent_group_count"] += 1
            counts["gold_absent_candidate_count"] += len(keys)
        has_pair = False
        for positive in positives:
            for negative in nonexact:
                if negative[0] != positive[0] or negative[2] != positive[2]:
                    continue
                has_pair = True
                alternatives.add(negative)
                counts["same_end_pair_count"] += 1
                direction = "extended" if negative[1] < positive[1] else "truncated"
                counts[f"{direction}_pair_count"] += 1
                if any(
                    negative[0] == other[0] and negative[1] < other[2] and other[1] < negative[2]
                    for other in gold - {positive}
                ):
                    counts["cross_gold_overlap_pair_count"] += 1
        counts["positive_pair_group_count"] += int(has_pair)
    counts["included_gold_count"] = len(included)
    counts["same_end_unique_nonexact_count"] = len(alternatives)
    return {"id": case_id, **counts}


def _summarize_rows(rows):
    ids = [row["id"] for row in rows]
    if tuple(ids) != prior.CASE_IDS:
        raise ValueError("unexpected ES audit case order")
    return {
        "utterance_count": len(rows),
        **{name: sum(row[name] for row in rows) for name in COUNT_FIELDS},
        "utterances_with_gold": sum(bool(row["included_gold_count"]) for row in rows),
        "utterances_with_pairs": sum(bool(row["positive_pair_group_count"]) for row in rows),
        "gold_missing_utterance_ids": [
            row["id"] for row in rows if row["included_gold_count"] < row["gold_count"]
        ],
        "no_gold_candidate_utterance_ids": [
            row["id"] for row in rows if not row["included_gold_count"]
        ],
        "cases": rows,
    }


def audit_raw():
    """Rebuild the gold-independent raw visible candidate lattice."""
    kiwi = Kiwi()
    rows = []
    generated = 0
    for case in prior.fixture():
        lattice = build_event_lattice(case["user_message"], kiwi)
        generated += len(lattice.generated)
        rows.append(
            summarize_case(
                case["id"],
                [key for key, _ in prior.gold_items(case, "events")],
                _group_by_end(lattice.candidates),
            )
        )
    return {
        "scope": "raw_visible_lattice_grouped_by_clause_and_end",
        "generated_candidate_count": generated,
        **_summarize_rows(rows),
    }


def audit_fixed(gate_directory, staged_directory, enum_directory):
    """Reconstruct the historical fixed-end scope via the pinned #165 runner."""
    rows = []
    for item in pointwise.items_for(gate_directory, staged_directory, enum_directory):
        case, arm, lattice, _, _, _ = item
        if arm != "pointwise":
            continue
        scope = pointwise._scope(*item)
        by_id = {candidate.id: candidate for candidate in lattice.candidates}
        rows.append(
            summarize_case(
                case["id"],
                [key for key, _ in prior.gold_items(case, "events")],
                tuple(tuple(by_id[pid] for pid in ids) for ids in scope.values()),
            )
        )
    return {
        "scope": "historical_model_dependent_fixed_end_scope",
        "pointwise_protocol_sha256": prior.sha(pointwise.PROTOCOL),
        **_summarize_rows(rows),
    }


def audit_training_readiness(gate_directory=None, staged_directory=None, enum_directory=None):
    directories = (gate_directory, staged_directory, enum_directory)
    if any(path is not None for path in directories) and not all(
        path is not None for path in directories
    ):
        raise ValueError("fixed-scope audit requires all three evidence directories")
    return {
        "scope": "exposed_ES_development_only_structural_pair_inventory",
        "reviewed_fixture_sha256": prior.FIXTURE_SHA,
        "raw_lattice": audit_raw(),
        "fixed_scope": audit_fixed(*directories) if gate_directory is not None else None,
        "policy": {
            "exact_anchor_is_reviewed": True,
            "structural_nonmatch_is_semantic_rejection": False,
            "semantic_negative_review_required": True,
            "gold_absent_group_auto_negative": False,
            "training_executed": False,
            "sealed_data_used": False,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate-directory", type=Path)
    parser.add_argument("--staged-directory", type=Path)
    parser.add_argument("--enum-directory", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            audit_training_readiness(
                args.gate_directory, args.staged_directory, args.enum_directory
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
