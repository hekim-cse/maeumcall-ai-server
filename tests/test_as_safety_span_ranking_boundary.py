import json

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_ranking_boundary import (
    ABSTENTION,
    build_request,
    finalize_boundary,
    validate_response,
)
from experiments.as_safety_staged_event_selection import (
    build_stage_request,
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
    first, second, third = groups
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), MESSAGE, lattice, LABELS, {}
    )
    state = validate_stage_response(
        2,
        json.dumps({first.id: first.id, second.id: first.id, third.id: third.id}),
        MESSAGE,
        lattice,
        LABELS,
        state,
    )
    return lattice, state, groups


def request(case, arm, step=1, partial=None):
    lattice, state, _ = case
    return build_request(arm, step, MESSAGE, lattice, LABELS, state, partial)


def advance(case, arm, payload, step=1, partial=None):
    lattice, state, _ = case
    return validate_response(
        arm, step, json.dumps(payload), MESSAGE, lattice, LABELS, state, partial
    )


def test_direct_exact_stage3_request_and_result(case):
    lattice, state, (first, second, third) = case
    baseline = build_stage_request(3, MESSAGE, lattice, LABELS, state)
    assert request(case, "direct") == baseline
    spans = {first.id: second.candidates[0].id, third.id: ABSTENTION}
    assert advance(case, "direct", spans) == {"spans": spans}


def assert_rendered_candidates(result, expected):
    """Check exact ID-to-quote associations in each visible incident bundle."""
    content = result["messages"][1]["content"]
    source = content.split("\n\n원문 후보:\n", 1)[1].split("\n\n", 1)[0]
    bundles = {}
    for line in source.splitlines():
        if line.startswith("사건 묶음 "):
            rep = line.removeprefix("사건 묶음 ").removesuffix(":")
            assert rep not in bundles
            bundles[rep] = []
        else:
            bundles[rep].extend(line.split(": ", 1)[1].split(" / "))
    assert bundles == {
        rep: [
            f"{candidate.id}={candidate.quote}"
            for group in groups
            for candidate in group.candidates
        ]
        for rep, groups in expected.items()
    }


def test_initial_arms_preserve_context_and_candidate_inventory(case):
    _, _, (first, second, third) = case
    baseline = request(case, "direct")
    for arm in ("direct", "rank", "boundary"):
        result = request(case, arm)
        assert result["messages"][0] == baseline["messages"][0]
        assert result["candidate_ids"] == baseline["candidate_ids"]
        assert result["group_ids"] == baseline["group_ids"] == (first.id, third.id)
        assert "전기포트를 접수해요." in result["messages"][1]["content"]
        assert "상태를 확인해주세요." in result["messages"][1]["content"]
        assert_rendered_candidates(result, {first.id: (first, second), third.id: (third,)})
    properties = request(case, "rank")["schema"]["properties"]
    for rep in (first.id, third.id):
        for slot in (1, 2, 3):
            assert properties[f"{rep}_R{slot}"] == baseline["schema"]["properties"][rep]
    assert request(case, "boundary")["schema"]["properties"] == {
        first.id: {"enum": [ABSTENTION, first.id, second.id]},
        third.id: {"enum": [ABSTENTION, third.id]},
    }


def ranked(case):
    _, _, (first, second, third) = case
    return {
        f"{first.id}_R1": second.candidates[0].id,
        f"{first.id}_R2": first.candidates[0].id,
        f"{first.id}_R3": ABSTENTION,
        f"{third.id}_R1": ABSTENTION,
        f"{third.id}_R2": ABSTENTION,
        f"{third.id}_R3": ABSTENTION,
    }


def test_rank_selected_top_one_and_alternatives(case):
    _, state, (first, second, third) = case
    payload = ranked(case)
    result = advance(case, "rank", payload)
    assert result == {
        "spans": {first.id: second.candidates[0].id, third.id: ABSTENTION},
        "ranks": {first.id: [second.candidates[0].id, first.candidates[0].id], third.id: []},
    }
    assert set(state) == {"semantic", "clusters"}


@pytest.mark.parametrize(
    "invalid", ["duplicate", "gap", "cross_cluster", "missing", "extra", "wrong_type"]
)
def test_rank_validation_rejects_invalid_ranking(case, invalid):
    _, _, (first, second, third) = case
    payload = ranked(case)
    match = "stage_value_invalid"
    if invalid == "duplicate":
        payload[f"{first.id}_R2"] = payload[f"{first.id}_R1"]
        match = "span_rank_duplicate"
    elif invalid == "gap":
        payload[f"{first.id}_R2"] = ABSTENTION
        payload[f"{first.id}_R3"] = first.candidates[0].id
        match = "span_rank_nontrailing_none"
    elif invalid == "cross_cluster":
        payload[f"{first.id}_R3"] = third.candidates[0].id
    elif invalid == "missing":
        del payload[f"{third.id}_R3"]
        match = "stage_fields_invalid"
    elif invalid == "extra":
        payload["G999_R1"] = ABSTENTION
        match = "stage_fields_invalid"
    else:
        payload[f"{first.id}_R1"] = True
    with pytest.raises(ValidationError, match=match):
        advance(case, "rank", payload)


@pytest.mark.parametrize("invalid", ["", " ", " \t", "candidate_trailing_space", "NONE "])
def test_rank_validation_rejects_blank_or_padded_values(case, invalid):
    _, _, (_, _, third) = case
    payload = ranked(case)
    key = f"{third.id}_R1"
    value = third.candidates[0].id + " " if invalid == "candidate_trailing_space" else invalid
    payload[key] = value
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(case, "rank", payload)


def test_boundary_end_then_start_uses_selected_group_and_context(case):
    lattice, _, (first, second, third) = case
    ends = advance(case, "boundary", {first.id: second.id, third.id: ABSTENTION})
    assert ends == {"ends": {first.id: second.id, third.id: ABSTENTION}}
    start = request(case, "boundary", 2, ends)
    candidate_ids = {c.id for c in second.candidates}
    assert start["group_ids"] == (first.id,)
    assert start["candidate_ids"] == tuple(
        c.id for c in lattice.candidates if c.id in candidate_ids
    )
    assert start["schema"]["properties"] == {
        first.id: {"enum": [ABSTENTION, *(c.id for c in second.candidates)]}
    }
    assert "전기포트를 접수해요." in start["messages"][1]["content"]
    assert "상태를 확인해주세요." in start["messages"][1]["content"]
    assert_rendered_candidates(start, {first.id: (second,)})
    assert advance(case, "boundary", {first.id: second.candidates[0].id}, 2, ends) == {
        **ends,
        "spans": {first.id: second.candidates[0].id, third.id: ABSTENTION},
    }


def test_boundary_rejects_foreign_group_candidate_or_abstained_key(case):
    _, _, (first, second, third) = case
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(case, "boundary", {first.id: third.id, third.id: ABSTENTION})
    ends = advance(case, "boundary", {first.id: second.id, third.id: ABSTENTION})
    with pytest.raises(ValidationError, match="stage_value_invalid"):
        advance(case, "boundary", {first.id: first.candidates[0].id}, 2, ends)
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        advance(
            case, "boundary", {first.id: second.candidates[0].id, third.id: ABSTENTION}, 2, ends
        )


def test_boundary_all_none_skips_start_and_explicitly_finalizes(case):
    lattice, state, (first, _, third) = case
    ends = advance(case, "boundary", {first.id: ABSTENTION, third.id: ABSTENTION})
    assert request(case, "boundary", 2, ends) is None
    assert finalize_boundary(ends, MESSAGE, lattice, LABELS, state) == {
        **ends,
        "spans": {first.id: ABSTENTION, third.id: ABSTENTION},
    }
    with pytest.raises(ValidationError, match="span_step_skipped"):
        advance(case, "boundary", {}, 2, ends)
    nonempty = advance(case, "boundary", {first.id: first.id, third.id: ABSTENTION})
    with pytest.raises(ValidationError, match="span_boundary_not_skipped"):
        finalize_boundary(nonempty, MESSAGE, lattice, LABELS, state)


def test_invalid_partial_step_and_unexpected_output_are_rejected(case):
    lattice, state, (first, second, third) = case
    with pytest.raises(ValidationError, match="span_arm_step_invalid"):
        request(case, "rank", 2)
    with pytest.raises(ValidationError, match="span_partial_invalid"):
        request(case, "rank", 1, {})
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        request(case, "boundary", 2, {"ends": {first.id: second.id}})
    with pytest.raises(ValidationError, match="duplicate_key"):
        validate_response("rank", 1, '{"a":"NONE","a":"NONE"}', MESSAGE, lattice, LABELS, state)
    with pytest.raises(ValidationError, match="stage_fields_invalid"):
        advance(case, "direct", {first.id: ABSTENTION, third.id: ABSTENTION, "extra": "NONE"})
