import json

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_refinement import (
    build_request as refinement_request,
)
from experiments.as_safety_span_refinement import (
    candidate_scope as refinement_scope,
)
from experiments.as_safety_span_refinement import (
    derive_ends,
)
from experiments.as_safety_span_syntax_rank import (
    ARMS,
    build_request,
    candidate_scope,
    validate_response,
)
from experiments.as_safety_staged_event_selection import validate_stage_response
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses


def fixture(message, quotes):
    clauses = split_clauses(message)
    positions = [(1, message.index(q), message.index(q) + len(q)) for q in quotes]
    lattice = _make_lattice(message, clauses, positions)
    labels = {"C001": "hazard_mention"}
    groups = group_event_candidates(lattice)
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
    )
    state = validate_stage_response(
        2, json.dumps({g.id: groups[0].id for g in groups}), message, lattice, labels, state
    )
    choices = {groups[0].id: groups[-1].candidates[0].id}
    args = (message, lattice, labels, state)
    return (*args, derive_ends(*args, choices))


@pytest.fixture
def args():
    return fixture(
        "기기를 접수하고, 배터리가 부풀었어요.",
        [
            "기기를 접수하고",
            "기기를 접수하고, 배터리가 부풀었어요",
            "배터리가 부풀었어요",
            "부풀었어요",
        ],
    )


def test_stable_preference_preserves_membership_schema_and_prompt(args):
    before = refinement_scope("original", *args)
    preferred = refinement_scope("prune", *args)
    rep = next(iter(before))
    expected = preferred[rep] + tuple(pid for pid in before[rep] if pid not in preferred[rep])
    assert len(before[rep]) == 3
    assert expected != before[rep]
    ranked = candidate_scope("syntax_rank", *args)
    assert ranked == {rep: expected}
    baseline = build_request("original", *args)
    assert baseline == refinement_request("original", *args)
    assert baseline == build_request("repeat", *args)
    request = build_request("syntax_rank", *args)
    assert request == build_request("syntax_rank_repeat", *args)
    assert request["schema"] == baseline["schema"]
    assert request["candidate_ids"] == baseline["candidate_ids"]
    assert request["group_ids"] == baseline["group_ids"]
    assert request["messages"][0] == baseline["messages"][0]
    original_content = baseline["messages"][1]["content"]
    ranked_content = request["messages"][1]["content"]
    prefix, original_block = original_content.split("고정 끝 후보:\n", 1)
    new_prefix, ranked_block = ranked_content.split("고정 끝 후보:\n", 1)
    assert prefix == new_prefix
    original_candidates, criterion = original_block.split("\n\n", 1)
    ranked_candidates, new_criterion = ranked_block.split("\n\n", 1)
    assert criterion == new_criterion
    assert all(
        ranked_candidates.index(pid) < ranked_candidates.index(next_id)
        for pid, next_id in zip(expected[:-1], expected[1:], strict=True)
    )
    assert all(pid in original_candidates and pid in ranked_candidates for pid in before[rep])


@pytest.mark.parametrize("arm", ARMS)
def test_all_candidates_remain_valid_including_lower_rank(args, arm):
    original = refinement_scope("original", *args)
    scope = candidate_scope(arm, *args)
    assert scope.keys() == original.keys()
    for rep, ids in original.items():
        assert set(scope[rep]) == set(ids)
        assert len(scope[rep]) == len(ids)
        for pid in (*ids, "NONE"):
            assert validate_response(arm, json.dumps({rep: pid}), *args) == {"spans": {rep: pid}}


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("bad", ["missing_field", "unknown_field", "P999", " ", " NONE "])
def test_invalid_response_rejected(args, arm, bad):
    rep = next(iter(args[-1]))
    response = {rep: bad}
    if bad == "missing_field":
        response = {}
    elif bad == "unknown_field":
        response = {rep: "NONE", "UNKNOWN": "NONE"}
    with pytest.raises(ValidationError):
        validate_response(arm, json.dumps(response), *args)


def test_no_syntax_rejections_produce_identical_requests():
    args = fixture(
        "배터리가 부풀지 않았어요.",
        ["배터리가 부풀지 않았어요", "부풀지 않았어요", "않았어요"],
    )
    baseline = build_request("original", *args)
    assert all(build_request(arm, *args) == baseline for arm in ARMS)


def test_none_only_and_invalid_arm(args):
    rep = next(iter(args[-1]))
    none_args = (*args[:-1], {rep: "NONE"})
    for arm in ARMS:
        assert candidate_scope(arm, *none_args) == {rep: ()}
        assert build_request(arm, *none_args)["schema"]["properties"][rep]["enum"] == ["NONE"]
        assert validate_response(arm, json.dumps({rep: "NONE"}), *none_args) == {
            "spans": {rep: "NONE"}
        }
    with pytest.raises(ValidationError):
        build_request("invalid", *args)
    with pytest.raises(ValidationError):
        validate_response("invalid", "{}", *args)
