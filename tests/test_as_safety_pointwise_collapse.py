import json

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_pointwise_collapse import (
    ARMS,
    BINARY_LABELS,
    CONTRASTIVE_LABELS,
    build_request,
    candidate_scope,
    validate_response,
)
from experiments.as_safety_span_pointwise import LABELS
from experiments.as_safety_span_pointwise import build_request as pointwise_request
from experiments.as_safety_span_refinement import derive_ends
from experiments.as_safety_staged_event_selection import validate_stage_response
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture
def args():
    message = "기기를 접수하고, 배터리가 부풀었어요. 충전기에서 냄새가 났어요."
    clauses = split_clauses(message)
    quotes = (
        (
            "기기를 접수하고",
            "기기를 접수하고, 배터리가 부풀었어요",
            "배터리가 부풀었어요",
            "부풀었어요",
        ),
        ("충전기에서 냄새가 났어요", "냄새가 났어요", "났어요"),
    )
    positions = [
        (i, clause.index(quote), clause.index(quote) + len(quote))
        for i, (clause, choices) in enumerate(zip(clauses, quotes, strict=True), 1)
        for quote in choices
    ]
    lattice = _make_lattice(message, clauses, positions)
    labels = {"C001": "hazard_mention", "C002": "hazard_mention"}
    groups = group_event_candidates(lattice)
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
    )
    first = groups[0].id
    second = groups[-1].id
    state = validate_stage_response(
        2,
        json.dumps({g.id: first if g.clause_index == 1 else second for g in groups}),
        message,
        lattice,
        labels,
        state,
    )
    choices = {first: groups[1].candidates[0].id, second: groups[-1].candidates[0].id}
    fixed = (message, lattice, labels, state)
    return (*fixed, derive_ends(*fixed, choices))


def test_scope_and_baseline_enum_only(args):
    scope = candidate_scope("baseline", *args)
    for arm in ARMS:
        assert candidate_scope(arm, *args) == scope
    for group in scope.values():
        for pid in group:
            original = pointwise_request("pointwise", *args, candidate_id=pid)
            assert build_request("baseline", *args, candidate_ids=(pid,)) == original
            reverse = build_request("enum_reverse", *args, candidate_ids=(pid,))
            assert reverse == {
                **original,
                "schema": {
                    **original["schema"],
                    "properties": {"label": {"enum": list(reversed(LABELS))}},
                },
            }


def test_binary_and_contrastive_exact_source_order(args):
    scope = candidate_scope("baseline", *args)
    rep, ids = next(iter(scope.items()))
    a, b = ids[:2]
    byid = {c.id: c for c in args[1].candidates}
    binary = build_request("binary", *args, candidate_ids=(a,))
    assert binary["schema"]["properties"]["label"]["enum"] == list(BINARY_LABELS)
    assert binary["candidate_ids"] == (a,)
    assert binary["group_ids"] == (rep,)
    for pair in ((a, b), (b, a)):
        view = build_request("contrastive", *args, candidate_ids=pair)
        assert view["schema"]["properties"]["label"]["enum"] == list(CONTRASTIVE_LABELS)
        assert view["candidate_ids"] == pair
        assert view["group_ids"] == (rep,)
        prompt = view["messages"][1]["content"]
        for position, candidate_id in zip(("A", "B"), pair, strict=True):
            c = byid[candidate_id]
            assert (
                f"후보 {position} [문장 {c.clause_index}, 시작 {c.start}, 끝 {c.end}]:\n{c.quote}"
                in prompt
            )
        assert all(pid not in prompt for pid in byid)


@pytest.mark.parametrize("arm", ARMS)
def test_each_label_and_invalid_response(args, arm):
    ids = next(iter(candidate_scope(arm, *args).values()))
    pair = ids[:2] if arm == "contrastive" else ids[:1]
    schema = build_request(arm, *args, candidate_ids=pair)["schema"]
    for label in schema["properties"]["label"]["enum"]:
        assert validate_response(arm, json.dumps({"label": label}), *args, candidate_ids=pair) == {
            "label": label
        }
    for raw in (
        "{}",
        '{"label":" exact "}',
        '{"label":" "}',
        '{"label":"exact","extra":0}',
        '{"label":null}',
        '{"label":false}',
        '{"label":"exact","label":"exact"}',
        "[]",
        "",
    ):
        with pytest.raises(ValidationError):
            validate_response(arm, raw, *args, candidate_ids=pair)


def test_malformed_scope_and_cross_group_pair(args):
    first, second = tuple(candidate_scope("baseline", *args).values())
    for arm, pair in (
        ("unknown", first[:1]),
        ("baseline", first[:2]),
        ("enum_reverse", ()),
        ("binary", ("P999",)),
        ("binary", [first[0]]),
        ("contrastive", (first[0], first[0])),
        ("contrastive", (first[0], second[0])),
        ("contrastive", first[:1]),
    ):
        with pytest.raises(ValidationError):
            build_request(arm, *args, candidate_ids=pair)
        with pytest.raises(ValidationError):
            validate_response(arm, '{"label":"exact"}', *args, candidate_ids=pair)
