import json

from experiments.as_safety_grouped_event_selection import group_event_candidates
from scripts.run_as_safety_grouped_event_selection import grouped_coverage, requests, score
from scripts.run_as_safety_inventory_selection import gold_items


def test_grouped_selection_preserves_gold_coverage():
    rows = [grouped_coverage(case, lattice) for case, lattice, _, _ in requests()]
    assert sum(row["included"] for row in rows) == 22
    assert sum(row["group_count"] for row in rows) == 111
    assert not any(row["gold_endpoint_collision"] for row in rows)


def test_grouped_scoring_counts_selection_and_abstention_separately():
    case, lattice, _, _ = next(requests())
    groups = group_event_candidates(lattice)
    gold_span, occurrence = gold_items(case, "events")[0]
    answer = dict.fromkeys(group.id for group in groups)
    for group in groups:
        for candidate in group.candidates:
            if (candidate.clause_index, candidate.start, candidate.end) == gold_span:
                answer[group.id] = f"{candidate.id}:{occurrence}"
    result = score(case, lattice, json.dumps(answer), "stop")
    assert result["complete_exact"] and result["span_correct"] == 1
    result = score(case, lattice, json.dumps(dict.fromkeys(answer)), "stop")
    assert result["contract_valid"] and result["abstained"] and not result["complete_exact"]
