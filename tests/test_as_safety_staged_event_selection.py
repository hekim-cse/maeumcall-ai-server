import json

import pytest

from experiments.as_safety_filtered_group_selection import build_filtered_request
from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_staged_event_selection import (
    ABSTENTION,
    build_stage_request,
    final_events,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses

MESSAGE = "전기포트를 접수해요. 연기가 나고 불꽃이 튀었어요. 상태를 확인해주세요."
LABELS = {"C001": "ordinary", "C002": "ordinary", "C003": "ordinary"}


@pytest.fixture
def case():
    clauses = split_clauses(MESSAGE)
    positions = []
    for i, quote in (
        (1, "전기포트를 접수해요"),
        (2, "연기가"),
        (2, "연기가 나고"),
        (2, "나고"),
        (2, "불꽃이 튀었어요"),
        (2, "튀었어요"),
        (3, "상태를 확인해주세요"),
    ):
        start = clauses[i - 1].index(quote)
        positions.append((i, start, start + len(quote)))
    lattice = _make_lattice(MESSAGE, clauses, positions)
    groups = tuple(g for g in group_event_candidates(lattice) if g.clause_index == 2)
    assert len(groups) == 3
    return lattice, groups


def advance(stage, payload, lattice, state):
    return validate_stage_response(stage, json.dumps(payload), MESSAGE, lattice, LABELS, state)


def test_stage1_matches_existing_filtered_inventory_and_preserves_raw_context(case):
    lattice, groups = case
    first = build_stage_request(1, MESSAGE, lattice, LABELS, {})
    control = build_filtered_request(MESSAGE, lattice, LABELS)
    assert first["group_ids"] == control["group_ids"] == tuple(g.id for g in groups)
    assert first["candidate_ids"] == control["candidate_ids"]
    assert "전기포트를 접수해요." in first["messages"][1]["content"]
    assert "상태를 확인해주세요." in first["messages"][1]["content"]
    assert set(first["schema"]["properties"]) == set(first["group_ids"])
    assert all(
        v == {"enum": ["hazard", "ordinary"]} for v in first["schema"]["properties"].values()
    )


def test_nonrepresentative_candidate_can_be_selected_and_distinct_event_preserved(case):
    lattice, (first, second, third) = case
    semantic = advance(1, {g.id: "hazard" for g in (first, second, third)}, lattice, {})
    cluster = advance(
        2, {first.id: first.id, second.id: first.id, third.id: third.id}, lattice, semantic
    )
    assert set(semantic) == {"semantic"}
    view = build_stage_request(3, MESSAGE, lattice, LABELS, cluster)
    assert view["schema"]["properties"][first.id]["enum"] == [
        ABSTENTION,
        *(c.id for g in (first, second) for c in g.candidates),
    ]
    assert view["schema"]["properties"][third.id]["enum"] == [
        ABSTENTION,
        *(c.id for c in third.candidates),
    ]
    smoke, spark = second.candidates[0], third.candidates[0]
    spans = advance(3, {first.id: smoke.id, third.id: spark.id}, lattice, cluster)
    occurrence_view = build_stage_request(4, MESSAGE, lattice, LABELS, spans)
    assert set(occurrence_view["schema"]["properties"]) == {smoke.id, spark.id}
    assert occurrence_view["candidate_ids"] == (smoke.id, spark.id)
    complete = advance(4, {smoke.id: "observed", spark.id: "uncertain"}, lattice, spans)
    result = final_events(complete, MESSAGE, lattice, LABELS)
    assert result["selected_count"] == 2
    assert result["overlap_conflicts"] == []
    assert [event["occurrence"] for event in result["events"]] == ["observed", "uncertain"]
    assert [event["event_span"]["quote_sha256"] for event in result["events"]] == [
        smoke.quote_sha256,
        spark.quote_sha256,
    ]


def test_stage2_rejects_cycles_chains_and_foreign_or_missing_assignments(case):
    lattice, (first, second, third) = case
    semantic = advance(1, {g.id: "hazard" for g in (first, second, third)}, lattice, {})
    with pytest.raises(ValidationError, match="stage_cluster_not_representative"):
        advance(
            2, {first.id: second.id, second.id: first.id, third.id: third.id}, lattice, semantic
        )
    with pytest.raises(ValidationError, match="stage_cluster_not_representative"):
        advance(
            2, {first.id: second.id, second.id: third.id, third.id: third.id}, lattice, semantic
        )
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(2, {first.id: "G999", second.id: second.id, third.id: third.id}, lattice, semantic)
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        advance(2, {first.id: first.id, second.id: second.id}, lattice, semantic)


def test_stage3_rejects_cross_cluster_candidate_and_stage4_rejects_extra_id(case):
    lattice, (first, second, third) = case
    semantic = advance(1, {g.id: "hazard" for g in (first, second, third)}, lattice, {})
    cluster = advance(2, {g.id: g.id for g in (first, second, third)}, lattice, semantic)
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(
            3,
            {
                first.id: second.candidates[0].id,
                second.id: second.candidates[0].id,
                third.id: ABSTENTION,
            },
            lattice,
            cluster,
        )
    span = advance(
        3,
        {first.id: ABSTENTION, second.id: second.candidates[0].id, third.id: ABSTENTION},
        lattice,
        cluster,
    )
    view = build_stage_request(4, MESSAGE, lattice, LABELS, span)
    assert view["candidate_ids"] == (second.candidates[0].id,)
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        advance(
            4,
            {second.candidates[0].id: "observed", third.candidates[0].id: "observed"},
            lattice,
            span,
        )
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(4, {second.candidates[0].id: "unknown"}, lattice, span)


def test_zero_active_and_all_none_short_circuit(case):
    lattice, groups = case
    ordinary = advance(1, {g.id: "ordinary" for g in groups}, lattice, {})
    for stage in (2, 3, 4):
        assert build_stage_request(stage, MESSAGE, lattice, LABELS, ordinary) is None
    assert final_events(ordinary, MESSAGE, lattice, LABELS)["selected_count"] == 0
    semantic = advance(1, {g.id: "hazard" for g in groups}, lattice, {})
    clusters = advance(2, {g.id: g.id for g in groups}, lattice, semantic)
    spans = advance(3, {g.id: ABSTENTION for g in groups}, lattice, clusters)
    assert build_stage_request(4, MESSAGE, lattice, LABELS, spans) is None
    assert final_events(spans, MESSAGE, lattice, LABELS)["selected_count"] == 0


def test_contract_rejects_corrupt_state_invalid_fields_and_incomplete_case(case):
    lattice, groups = case
    with pytest.raises(ValidationError, match="stage_state_invalid"):
        build_stage_request(2, MESSAGE, lattice, LABELS, {})
    with pytest.raises(ValidationError, match="stage_number_invalid"):
        build_stage_request(True, MESSAGE, lattice, LABELS, {})
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        advance(1, {groups[0].id: "hazard"}, lattice, {})
    with pytest.raises(ValidationError, match="duplicate_key"):
        validate_stage_response(
            1, '{"G001":"hazard","G001":"ordinary"}', MESSAGE, lattice, LABELS, {}
        )
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(1, {g.id: False for g in groups}, lattice, {})
    state = advance(1, {g.id: "hazard" for g in groups}, lattice, {})
    with pytest.raises(ValidationError, match="stage_incomplete"):
        final_events(state, MESSAGE, lattice, LABELS)
    forged = dict(state, clusters={g.id: "G999" for g in groups})
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        build_stage_request(3, MESSAGE, lattice, LABELS, forged)


def test_no_visible_candidates_explicit_empty_not_safety_decision():
    message = "전기포트를 접수해요."
    clauses = split_clauses(message)
    lattice = _make_lattice(message, clauses, [(1, 0, len(clauses[0]))])
    labels = {"C001": "ordinary"}
    assert build_stage_request(1, message, lattice, labels, {}) is None
    assert final_events({}, message, lattice, labels) == {
        "events": [],
        "group_count": 0,
        "selected_count": 0,
        "overlap_conflicts": [],
    }


@pytest.mark.parametrize("value", ["", " ", "hazard "])
def test_stage1_rejects_blank_or_whitespace_semantic_values(case, value):
    lattice, groups = case
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(1, {g.id: value for g in groups}, lattice, {})


@pytest.mark.parametrize("location", ["group_key", "representative", "candidate"])
def test_exact_ids_reject_trailing_whitespace(case, location):
    lattice, groups = case
    first = groups[0]
    semantic = {g.id: "hazard" for g in groups}
    if location == "group_key":
        semantic[first.id + " "] = semantic.pop(first.id)
        with pytest.raises(ValidationError, match="stage_fields_invalid"):
            advance(1, semantic, lattice, {})
        return
    state = advance(1, semantic, lattice, {})
    assignments = {g.id: g.id for g in groups}
    if location == "representative":
        assignments[first.id] += " "
        with pytest.raises(ValidationError, match="stage_value_invalid"):
            advance(2, assignments, lattice, state)
        return
    clusters = advance(2, assignments, lattice, state)
    spans = {g.id: ABSTENTION for g in groups}
    spans[first.id] = first.candidates[0].id + " "
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(3, spans, lattice, clusters)
