import json

import pytest

from experiments.as_safety_cross_encoder import (
    binary_metrics,
    build_pair,
    classify,
    ranking_metrics,
    validate_score,
)
from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_pointwise_collapse import _CRITERION
from experiments.as_safety_span_pointwise import candidate_scope
from experiments.as_safety_span_refinement import derive_ends
from experiments.as_safety_staged_event_selection import validate_stage_response
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture
def source():
    message = "기기를 접수하고, 배터리가 부풀었어요. 충전기에서 냄새가 났어요."
    clauses = split_clauses(message)
    quotes = (
        ("기기를 접수하고, 배터리가 부풀었어요", "배터리가 부풀었어요", "부풀었어요"),
        ("충전기에서 냄새가 났어요", "냄새가 났어요", "났어요"),
    )
    positions = [
        (i, clause.index(q), clause.index(q) + len(q))
        for i, (clause, choices) in enumerate(zip(clauses, quotes, strict=True), 1)
        for q in choices
    ]
    lattice = _make_lattice(message, clauses, positions)
    labels = {"C001": "hazard_mention", "C002": "hazard_mention"}
    groups = group_event_candidates(lattice)
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
    )
    state = validate_stage_response(
        2, json.dumps({g.id: g.id for g in groups}), message, lattice, labels, state
    )
    fixed = (message, lattice, labels, state)
    return (*fixed, derive_ends(*fixed, {g.id: g.candidates[0].id for g in groups}))


def test_pair_keeps_only_original_query_and_candidate(source):
    pids = list(next(iter(candidate_scope("pointwise", *source).values())))
    original = {c.id: c.quote for c in source[1].candidates}
    pairs = [build_pair(*source, candidate_id=pid) for pid in pids]
    assert len(set(p["query"] for p in pairs)) == 1
    query = pairs[0]["query"]
    assert _CRITERION in query
    assert "1. 기기를 접수하고, 배터리가 부풀었어요" in query
    assert "2. 충전기에서 냄새가 났어요" in query
    assert all(set(pair) == {"query", "document"} for pair in pairs)
    assert [pair["document"] for pair in pairs] == [original[pid] for pid in pids]
    assert all(pid not in query for pid in original)
    with pytest.raises(ValidationError):
        build_pair(*source, candidate_id="P999")


@pytest.mark.parametrize(
    "invalid", [True, None, "1", [1], float("nan"), float("inf"), -float("inf"), 10**1000]
)
def test_invalid_scores_fail_closed(invalid):
    with pytest.raises(ValueError):
        validate_score(invalid)
    with pytest.raises(ValueError):
        classify(invalid)


def test_threshold_inclusive_zero():
    assert classify(-0.0001) == "not_exact"
    assert classify(-0.0) == "exact"
    assert classify(0) == "exact"
    assert classify(0.0001) == "exact"


def test_metrics_keep_invalid_as_errors_and_rank_separate():
    rows = [
        {"id": "A", "is_positive": True, "score": -1, "label": "not_exact", "contract_valid": True},
        {
            "id": "A",
            "is_positive": False,
            "score": -2,
            "label": "not_exact",
            "contract_valid": True,
        },
        {"id": "B", "is_positive": True, "score": 2, "label": "exact", "contract_valid": True},
        {"id": "B", "is_positive": False, "score": 1, "label": "exact", "contract_valid": True},
        {"id": "C", "is_positive": True, "score": None, "label": None, "contract_valid": False},
        {"id": "C", "is_positive": False, "score": None, "label": None, "contract_valid": False},
        {"id": "D", "is_positive": True, "score": 1, "label": "exact", "contract_valid": True},
        {"id": "D", "is_positive": False, "score": 1, "label": "exact", "contract_valid": True},
    ]
    binary = binary_metrics(rows)
    assert binary["attempted"] == 8
    assert binary["invalid"] == 2
    assert binary["contract_valid"] == 6
    assert binary["tp"] == 2
    assert binary["fn"] == 2
    assert binary["tn"] == 1
    assert binary["fp"] == 2
    assert binary["accuracy"] == 3 / 8
    assert binary["precision"] == 0.5
    assert binary["recall"] == 0.5
    assert binary["specificity"] == 0.25
    assert binary["f1"] == 0.5
    assert binary["complete_control_correct"] == 0
    ranking = ranking_metrics(rows)
    assert ranking == {
        "correct": 2,
        "wrong": 0,
        "ties": 1,
        "invalid": 1,
        "total": 4,
        "accuracy": 0.5,
        "margin_min": 0.0,
        "margin_max": 1.0,
    }


def test_metric_edge_cases_reject_duplicates_and_incomplete_ranking():
    row = {"id": "A", "is_positive": True, "score": None, "label": None, "contract_valid": False}
    with pytest.raises(ValueError):
        binary_metrics([row, row])
    with pytest.raises(ValueError):
        ranking_metrics([row])
    with pytest.raises(ValueError):
        binary_metrics([{**row, "contract_valid": True}])
    assert binary_metrics([])["precision"] is None
    assert ranking_metrics([])["accuracy"] is None


@pytest.mark.parametrize(
    "change,error",
    [
        ({"label": "maybe"}, "valid contract lacks binary label"),
        ({"contract_valid": "true"}, "invalid contract status"),
        ({"contract_valid": 1}, "invalid contract status"),
    ],
)
def test_binary_metrics_rejects_malformed_contract_fields(change, error):
    row = {"id": "A", "is_positive": True, "score": 1, "label": "exact", "contract_valid": True}
    with pytest.raises(ValueError, match=error):
        binary_metrics([{**row, **change}])


@pytest.mark.parametrize("metric", [binary_metrics, ranking_metrics])
@pytest.mark.parametrize(
    "change,error",
    [
        ({"id": " "}, "invalid control ID"),
        ({"id": "\t\n"}, "invalid control ID"),
        ({"is_positive": "true"}, "invalid control truth"),
        ({"is_positive": 1}, "invalid control truth"),
    ],
)
def test_metrics_reject_malformed_control_fields(metric, change, error):
    row = {"id": "A", "is_positive": True, "score": 1, "label": "exact", "contract_valid": True}
    negative = {**row, "is_positive": False, "score": -1, "label": "not_exact"}
    with pytest.raises(ValueError, match=error):
        metric([{**row, **change}, negative])
