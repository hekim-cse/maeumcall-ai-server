import json

import pytest
from kiwipiepy import Kiwi

from scripts.run_as_safety_inventory_selection import (
    coverage,
    evaluate_prediction,
    fixture,
    gold_items,
    request,
    span_key,
    summarize,
)


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def test_coverage_selection_and_abstention_are_separate(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "target", kiwi)
    gold = gold_items(case, "target")[0][0]
    correct_id = next(c.id for c in lattice.candidates if (c.clause_index, c.start, c.end) == gold)
    hit = evaluate_prediction(
        case, "target", lattice, json.dumps({"target_id": correct_id}), "stop"
    )
    miss = evaluate_prediction(case, "target", lattice, '{"target_id":null}', "stop")
    invalid = evaluate_prediction(case, "target", lattice, '{"target_id":"BAD"}', "stop")
    covered = coverage(case, "target", lattice)
    assert hit["span_correct"] == 1 and hit["complete_exact"]
    assert miss["contract_valid"] and miss["abstained"] and not miss["complete_exact"]
    assert not invalid["contract_valid"] and invalid["span_correct"] == 0
    summary = summarize([covered], [miss])
    assert summary["included"] == 1
    assert summary["included_but_not_selected"] == 1
    assert summary["span_correct"] == 0


def test_occurrence_and_span_scoring_are_separate(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "events", kiwi)
    gold, label = gold_items(case, "events")[0]
    correct_id = next(c.id for c in lattice.candidates if (c.clause_index, c.start, c.end) == gold)
    alternate = "uncertain" if label != "uncertain" else "observed"
    raw = json.dumps(
        {"events": [{"event_id": correct_id, "occurrence": alternate}], "overflow": False}
    )
    row = evaluate_prediction(case, "events", lattice, raw, "stop")
    assert row["span_correct"] == 1
    assert row["occurrence_correct"] == 0
    assert not row["complete_exact"]


def test_transport_failure_counts_as_attempt_not_absence(kiwi):
    case = fixture()[0]
    lattice, _, _ = request(case, "target", kiwi)
    row = evaluate_prediction(case, "target", lattice, None, "transport_error", "timeout")
    summary = summarize([coverage(case, "target", lattice)], [row])
    assert not row["contract_valid"]
    assert row["error"] == "transport:timeout"
    assert summary["attempted_cases"] == 1
    assert summary["attempted_included"] == 1
    assert not summary["complete"]


def test_exact_offsets_not_just_text():
    assert span_key({"clause_index": 1, "start": 0, "end": 3}) != span_key(
        {"clause_index": 1, "start": 4, "end": 7}
    )
