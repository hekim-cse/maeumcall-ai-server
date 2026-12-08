import json

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_pointwise import (
    LABELS,
    aggregate,
    build_request,
    candidate_scope,
    validate_response,
)
from experiments.as_safety_span_refinement import (
    build_request as refinement_request,
)
from experiments.as_safety_span_refinement import (
    derive_ends,
)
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


def test_pointwise_scope_matches_original_without_candidate_list(args):
    original = build_request("original", *args)
    assert original == refinement_request("original", *args)
    scope = candidate_scope("pointwise", *args)
    assert scope == candidate_scope("original", *args)
    candidates = {c.id: c for c in args[1].candidates}
    requests = []
    for rep, ids in scope.items():
        assert len(ids) == 3
        for pid in ids:
            request = build_request("pointwise", *args, candidate_id=pid)
            candidate = candidates[pid]
            assert request["candidate_ids"] == (pid,)
            assert request["group_ids"] == (rep,)
            assert request["schema"] == {
                "type": "object",
                "properties": {"label": {"enum": list(LABELS)}},
                "required": ["label"],
                "additionalProperties": False,
            }
            content = request["messages"][1]["content"]
            context, single = content.split("\n\n판별할 구절 ", 1)
            assert context == (
                "번호 문장:\n1. 기기를 접수하고, 배터리가 부풀었어요.\n2. 충전기에서 냄새가 났어요."
            )
            prompt = single.split("\n\n", 1)[0]
            assert prompt == (
                f"[문장 {candidate.clause_index}, 시작 {candidate.start}, 끝 {candidate.end}]:\n"
                f"{candidate.quote}"
            )
            assert all(other_id not in content for other_id in candidates)
            requests.append(content)
    assert len(set(requests)) == 6


@pytest.mark.parametrize("label", LABELS)
def test_each_label_validated(args, label):
    first = next(iter(candidate_scope("pointwise", *args).values()))[0]
    assert validate_response(
        "pointwise", json.dumps({"label": label}), *args, candidate_id=first
    ) == {"label": label}


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '{"label":"exact","extra":"x"}',
        '{"label":" exact "}',
        '{"label":" "}',
        '{"label":"NONE"}',
        '{"label":"EXACT"}',
        '{"label":true}',
        '{"label":1}',
        '{"label":null}',
        '{"label":["exact"]}',
        '{"label":"exact","label":"exact"}',
        '[{"label":"exact"}]',
        "",
    ],
)
def test_invalid_model_response_rejected(args, raw):
    first = next(iter(candidate_scope("pointwise", *args).values()))[0]
    with pytest.raises(ValidationError):
        validate_response("pointwise", raw, *args, candidate_id=first)


def test_unique_exact_only_tie_and_none_abstain(args):
    scope = candidate_scope("pointwise", *args)
    a, b = tuple(scope)
    labels = {pid: "incomplete" for ids in scope.values() for pid in ids}
    labels[scope[a][1]] = "exact"
    assert aggregate(*args, labels) == {"spans": {a: scope[a][1], b: "NONE"}}
    labels[scope[b][0]] = "exact"
    labels[scope[b][1]] = "exact"
    assert aggregate(*args, labels) == {"spans": {a: scope[a][1], b: "NONE"}}
    labels[scope[a][2]] = "exact"
    labels[scope[b][1]] = "uncertain"
    assert aggregate(*args, labels) == {"spans": {a: "NONE", b: scope[b][0]}}


@pytest.mark.parametrize("bad", ["missing", "extra", "space", "wrong_type"])
def test_aggregate_requires_all_candidates_and_strict_labels(args, bad):
    scope = candidate_scope("pointwise", *args)
    labels = {pid: "not_event" for ids in scope.values() for pid in ids}
    first = next(iter(labels))
    if bad == "missing":
        labels.pop(first)
    elif bad == "extra":
        labels["P999"] = "exact"
    elif bad == "space":
        labels[first] = " exact "
    else:
        labels[first] = None
    with pytest.raises(ValidationError):
        aggregate(*args, labels)


def test_bad_candidate_and_arm_rejected(args):
    scope = candidate_scope("pointwise", *args)
    ids = {pid for values in scope.values() for pid in values}
    out_of_scope = next(c.id for c in args[1].candidates if c.id not in ids)
    for candidate in (None, "P999", out_of_scope, 3, " ", f" {next(iter(ids))} "):
        with pytest.raises(ValidationError):
            build_request("pointwise", *args, candidate_id=candidate)
        with pytest.raises(ValidationError):
            validate_response("pointwise", '{"label":"exact"}', *args, candidate_id=candidate)
    with pytest.raises(ValidationError):
        build_request("original", *args, candidate_id=next(iter(ids)))
    with pytest.raises(ValidationError):
        build_request("invalid", *args)
    with pytest.raises(ValidationError):
        validate_response("invalid", "{}", *args)
    with pytest.raises(ValidationError):
        candidate_scope("invalid", *args)


def test_empty_fixed_end_requires_no_label(args):
    scope = candidate_scope("pointwise", *args)
    empty = (*args[:-1], dict.fromkeys(scope, "NONE"))
    assert candidate_scope("pointwise", *empty) == dict.fromkeys(scope, ())
    assert aggregate(*empty, {}) == {"spans": dict.fromkeys(scope, "NONE")}
    with pytest.raises(ValidationError):
        aggregate(*empty, {"P001": "exact"})
