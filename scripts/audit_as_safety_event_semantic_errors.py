"""Aggregate-only diagnosis of the attested exposed ES filtered-pair v2 run.

This replays the frozen run before independently resolving its raw group choices to
source coordinates. It does not expose quotations, candidate IDs or gold labels.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_v4.contract import OCCURRENCES
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior

REFERENCE = (
    prior.ROOT / "evals/structured_nlu/results/as-safety-filtered-event-pair-development.v2.json"
)
REFERENCE_SHA = "c9c11f49efbd3b8663b6e14e123ca565853aa7845fce534eecee4d0bc366f07c"

COUNT_FIELDS = (
    "cases",
    "groups",
    "candidates",
    "expected_events",
    "gold_candidates_visible",
    "gold_end_groups",
    "nongold_end_groups",
    "null_groups",
    "selected_groups",
    "selected_gold_end_groups",
    "missed_gold_end_groups",
    "selected_nongold_end_groups",
    "rejected_nongold_end_groups",
    "start_overreach",
    "start_underreach",
    "exact_span",
    "gold_end_occurrence_correct",
    "span_occurrence_correct",
    "selected_observed",
    "selected_uncertain",
    "selected_nonoccurring",
    "selected_longest",
    "selected_shortest",
    "selected_multi_option_groups",
    "selected_multi_option_longest",
    "selected_multi_option_shortest",
)


def _read_pinned(path: Path, expected: str) -> dict:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("pinned evidence differs")
    return json.loads(raw)


def diagnose(groups, payload, gold_items):
    """Count end-group decisions separately from start and occurrence errors.

    Gold end positions must be unique within each clause for the diagnosis.
    A missing gold end is kept distinct from a visible gold group abstention.
    'Longest' refers to the span's coordinate length, not its lexical content.
    """
    gold = dict(gold_items)
    by_end = {(c, end): (start, label) for (c, start, end), label in gold_items}
    if len(gold) != len(gold_items) or len(by_end) != len(gold_items):
        raise ValueError("gold event boundaries ambiguous")
    visible_ends = {(g.clause_index, g.end) for g in groups}
    if len(visible_ends) != len(groups) or len({g.id for g in groups}) != len(groups):
        raise ValueError("group boundaries ambiguous")
    if type(payload) is not dict or set(payload) != {g.id for g in groups}:
        raise ValueError("group keys differ")

    count = Counter(dict.fromkeys(COUNT_FIELDS, 0))
    count["cases"] = 1
    count["expected_events"] = len(gold)
    count["groups"] = len(groups)
    for group in groups:
        candidates = {c.id: c for c in group.candidates}
        if not candidates or len(candidates) != len(group.candidates):
            raise ValueError("candidate group invalid")
        if any(
            (c.clause_index, c.end) != (group.clause_index, group.end) for c in candidates.values()
        ):
            raise ValueError("candidate boundary differs")
        count["candidates"] += len(candidates)
        count["gold_candidates_visible"] += sum(
            (c.clause_index, c.start, c.end) in gold for c in candidates.values()
        )
        expected = by_end.get((group.clause_index, group.end))
        count["gold_end_groups" if expected else "nongold_end_groups"] += 1

        value = payload[group.id]
        if value is None:
            count["null_groups"] += 1
            count["missed_gold_end_groups" if expected else "rejected_nongold_end_groups"] += 1
            continue
        if type(value) is not str or value.count(":") != 1:
            raise ValueError("selection invalid")
        candidate_id, occurrence = value.split(":")
        if candidate_id not in candidates or occurrence not in OCCURRENCES:
            raise ValueError("selection differs")
        candidate = candidates[candidate_id]
        count["selected_groups"] += 1
        count[f"selected_{occurrence}"] += 1
        longest = candidate.start == min(c.start for c in candidates.values())
        shortest = candidate.start == max(c.start for c in candidates.values())
        count["selected_longest"] += longest
        count["selected_shortest"] += shortest
        if len(candidates) > 1:
            count["selected_multi_option_groups"] += 1
            count["selected_multi_option_longest"] += longest
            count["selected_multi_option_shortest"] += shortest

        if expected is None:
            count["selected_nongold_end_groups"] += 1
            continue
        count["selected_gold_end_groups"] += 1
        start, label = expected
        count["gold_end_occurrence_correct"] += occurrence == label
        if candidate.start < start:
            count["start_overreach"] += 1
        elif candidate.start > start:
            count["start_underreach"] += 1
        else:
            count["exact_span"] += 1
            count["span_occurrence_correct"] += occurrence == label
    return dict(count)


def audit(directory: Path, gate_directory: Path) -> dict:
    """Require the complete published v2 run; interrupted/unpinned input fails."""
    reference = _read_pinned(REFERENCE, REFERENCE_SHA)
    replayed = v2.replay(directory, gate_directory)
    summary = reference["summary"]
    if (
        reference != replayed
        or summary["complete"] is not True
        or summary["attempted_calls"] != 40
        or summary["valid_paired_cases"] != 20
    ):
        raise ValueError("complete published replay required")
    by_call = {(r["id"], r["arm"]): r for r in replayed["rows"]}
    counts = {arm: Counter(dict.fromkeys(COUNT_FIELDS, 0)) for arm in v1.ARMS}
    seen = set()
    for case, arm, lattice, _, view in v1.requests(gate_directory):
        key = (case["id"], arm)
        if key not in by_call or key in seen:
            raise ValueError("call inventory differs")
        seen.add(key)
        row = by_call[key]
        evidence = _read_pinned(directory / f"{v1.call_id(case, arm)}.json", row["raw_sha256"])
        groups = tuple(g for g in group_event_candidates(lattice) if g.id in view["group_ids"])
        stats = diagnose(groups, json.loads(evidence["raw"]), prior.gold_items(case, "events"))
        for independent, original in (
            ("groups", "group_count"),
            ("candidates", "candidate_count"),
            ("expected_events", "expected"),
            ("gold_candidates_visible", "included"),
            ("selected_groups", "selected"),
            ("exact_span", "span_correct"),
            ("span_occurrence_correct", "span_occurrence_correct"),
        ):
            if stats[independent] != row[original]:
                raise ValueError("independent counts differ from replay")
        counts[arm].update(stats)
    if seen != set(by_call) or any(c["cases"] != 20 for c in counts.values()):
        raise ValueError("call inventory incomplete")
    return {
        "scope": "exposed_ES_v2_semantic_error_diagnosis_not_new_model_calls",
        "reference_result_sha256": REFERENCE_SHA,
        "reference_protocol_sha256": reference["protocol_sha256"],
        "replay_verified": True,
        "arms": {arm: dict(count) for arm, count in counts.items()},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-directory", type=Path, required=True)
    parser.add_argument("--gate-directory", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.raw_directory, args.gate_directory), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
