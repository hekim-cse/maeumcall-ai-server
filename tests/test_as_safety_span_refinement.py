import json

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_refinement import (
    ARMS,
    build_request,
    candidate_scope,
    derive_ends,
    selective_agreement,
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


def test_fixed_end_prune_and_reverse():
    args = fixture(
        "기기를 접수하고, 배터리가 부풀었어요.",
        [
            "기기를 접수하고",
            "기기를 접수하고, 배터리가 부풀었어요",
            "배터리가 부풀었어요",
            "부풀었어요",
        ],
    )
    original = candidate_scope("original", *args)
    assert len(original) == 1
    rep = next(iter(original))
    assert len(original[rep]) == 3
    prune = candidate_scope("prune", *args)
    assert prune[rep] == original[rep][1:]
    assert candidate_scope("reverse", *args)[rep] == original[rep][::-1]
    for arm in ARMS:
        request = build_request(arm, *args)
        for wire, canonical in zip(
            request["schema"]["properties"][rep]["enum"][1:],
            (original[rep] if arm == "reverse" else candidate_scope(arm, *args)[rep]),
            strict=True,
        ):
            assert validate_response(arm, json.dumps({rep: wire}), *args) == {
                "spans": {rep: canonical}
            }
        assert validate_response(arm, json.dumps({rep: "NONE"}), *args) == {"spans": {rep: "NONE"}}
    start = build_request("start", *args)
    assert "S010" in start["messages"][1]["content"]
    with pytest.raises(ValidationError):
        validate_response("prune", json.dumps({rep: original[rep][0]}), *args)


def test_subordinate_negation_not_pruned():
    args = fixture(
        "배터리가 부풀지 않았어요.",
        ["배터리가 부풀지 않았어요", "부풀지 않았어요", "않았어요"],
    )
    assert candidate_scope("prune", *args) == candidate_scope("original", *args)


def test_abstention_and_foreign_end_fail_closed():
    args = fixture("기기는 정상이고, 연기가 났어요.", ["기기는 정상이고", "연기가 났어요"])
    rep = next(iter(args[-1]))
    none_args = (*args[:-1], {rep: "NONE"})
    assert build_request("start", *none_args)["schema"]["properties"][rep]["enum"] == ["NONE"]
    with pytest.raises(ValidationError):
        build_request("original", *args[:-1], {rep: "G999"})
    assert selective_agreement(
        {"a": "P1", "b": "P2", "c": "NONE"}, {"a": "P1", "b": "P3", "c": "P4"}
    ) == {"a": "P1", "b": "NONE", "c": "NONE"}
    with pytest.raises(ValidationError):
        selective_agreement({"a": "P1"}, {"b": "P1"})


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("bad", ["unknown_field", " ", " NONE "])
def test_reject_unknown_fields_and_whitespace_enum(arm, bad):
    args = fixture(
        "기기를 접수하고, 배터리가 부풀었어요.",
        ["기기를 접수하고, 배터리가 부풀었어요", "배터리가 부풀었어요"],
    )
    rep = next(iter(args[-1]))
    response = {rep: "NONE", "UNKNOWN": "NONE"} if bad == "unknown_field" else {rep: bad}
    with pytest.raises(ValidationError):
        validate_response(arm, json.dumps(response), *args)
