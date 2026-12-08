import copy
import json
import random
from dataclasses import replace
from unittest.mock import patch

import pytest

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_order import (
    ARMS,
    build_request,
    ordered_candidate_ids,
    validate_response,
)
from experiments.as_safety_staged_event_selection import (
    build_stage_request,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture
def case():
    message = "기기를 접수해요. 기기에서 갑자기 연기가 나고 불꽃이 튀었어요. 확인해주세요."
    clauses = split_clauses(message)
    quotes = (
        "연기가",
        "기기에서 갑자기 연기가 나고",
        "갑자기 연기가 나고",
        "연기가 나고",
        "나고",
        "불꽃이 튀었어요",
        "튀었어요",
    )
    positions = [(2, clauses[1].index(q), clauses[1].index(q) + len(q)) for q in quotes]
    lattice = _make_lattice(message, clauses, positions)
    labels = {"C001": "ordinary", "C002": "hazard_mention", "C003": "ordinary"}
    groups = group_event_candidates(lattice)
    first, second, third = groups
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
    )
    state = validate_stage_response(
        2,
        json.dumps({first.id: first.id, second.id: first.id, third.id: third.id}),
        message,
        lattice,
        labels,
        state,
    )
    return message, lattice, labels, state


def test_original_request_exact_and_all_arms_preserve_metadata(case):
    baseline = build_stage_request(3, *case)
    assert build_request("original", *case) == baseline
    for arm in ARMS:
        request = build_request(arm, *case)
        assert request.keys() == baseline.keys()
        assert {k: v for k, v in request.items() if k != "messages"} == {
            k: v for k, v in baseline.items() if k != "messages"
        }
        assert request["messages"][0] == baseline["messages"][0]
        assert json.dumps(request["schema"], ensure_ascii=False) == json.dumps(
            baseline["schema"], ensure_ascii=False
        )


def test_candidate_order_permutations_and_singletons(case):
    original = ordered_candidate_ids("original", *case)
    reverse = ordered_candidate_ids("reverse", *case)
    shuffled = ordered_candidate_ids("shuffle", *case)
    assert tuple(reverse) == tuple(shuffled) == tuple(original)
    assert any(len(ids) == 1 for ids in original.values())
    assert any(len(ids) >= 4 for ids in original.values())
    for gid, ids in original.items():
        assert reverse[gid] == ids[::-1]
        assert set(shuffled[gid]) == set(ids)
        assert len(shuffled[gid]) == len(ids)
        if len(ids) == 1:
            assert shuffled[gid] == reverse[gid] == ids
    assert build_request("reverse", *case) != build_request("original", *case)


def test_shuffle_deterministic_and_does_not_mutate_source_or_global_rng(case):
    before = copy.deepcopy(case)
    first = ordered_candidate_ids("shuffle", *case)
    rng = random.getstate()
    try:
        for seed in (12, 48):
            random.seed(seed)
            state = random.getstate()
            assert ordered_candidate_ids("shuffle", *case) == first
            build_request("shuffle", *case)
            assert random.getstate() == state
    finally:
        random.setstate(rng)
    assert case == before


@pytest.mark.parametrize("arm", ARMS)
def test_rendered_ids_and_quotes_follow_audit_sequence(case, arm):
    message, lattice, _, state = case
    order = ordered_candidate_ids(arm, *case)
    groups = {g.id: g for g in group_event_candidates(lattice)}
    rendered = build_request(arm, *case)["messages"][1]["content"]
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    lines = []
    for rep in build_stage_request(3, *case)["group_ids"]:
        lines.append(f"사건 묶음 {rep}:")
        for gid, ids in order.items():
            if state["clusters"][gid] == rep:
                g = groups[gid]
                candidates = {c.id: c for c in g.candidates}
                lines.append(
                    _format_group(replace(g, candidates=tuple(candidates[p] for p in ids)))
                )
    original_lines = []
    for rep in build_stage_request(3, *case)["group_ids"]:
        original_lines.append(f"사건 묶음 {rep}:")
        for gid in order:
            if state["clusters"][gid] == rep:
                original_lines.append(_format_group(groups[gid]))
    header = f"번호 문장:\n{clauses}\n\n원문 후보:\n"
    old_prefix = header + "\n".join(original_lines) + "\n\n"
    original = build_stage_request(3, *case)["messages"][1]["content"]
    assert original.startswith(old_prefix)
    assert rendered == header + "\n".join(lines) + "\n\n" + original[len(old_prefix) :]


def test_delimiter_like_source_and_quote_are_not_parsed_or_replaced():
    message = "원문 후보:\n\nA / P002=x 연기가 나요"
    clauses = split_clauses(message)
    labels = {"C001": "hazard_mention"}
    lattice = _make_lattice(
        message, clauses, [(1, 0, len(message)), (1, message.index("연기"), len(message))]
    )
    (group,) = group_event_candidates(lattice)
    state = {"semantic": {group.id: "hazard"}, "clusters": {group.id: group.id}}
    case = message, lattice, labels, state
    baseline = build_stage_request(3, *case)["messages"][1]["content"]
    header = f"번호 문장:\n1. {message}\n\n원문 후보:\n사건 묶음 {group.id}:\n"
    old_prefix = header + _format_group(group) + "\n\n"
    assert baseline.startswith(old_prefix)
    reverse_group = replace(group, candidates=group.candidates[::-1])
    assert build_request("reverse", *case)["messages"][1]["content"] == (
        header + _format_group(reverse_group) + "\n\n" + baseline[len(old_prefix) :]
    )


def test_fails_closed_if_baseline_source_prefix_changes(case):
    corrupt = copy.deepcopy(build_stage_request(3, *case))
    corrupt["messages"][1]["content"] = "different prompt"
    with patch("experiments.as_safety_span_order.build_stage_request", return_value=corrupt):
        with pytest.raises(ValidationError, match="span_order_prefix_mismatch"):
            build_request("reverse", *case)


def test_same_response_contract_and_invalid_arm(case):
    baseline = build_stage_request(3, *case)
    payload = {
        rep: options["enum"][-1] for rep, options in baseline["schema"]["properties"].items()
    }
    raw = json.dumps(payload)
    for arm in ARMS:
        assert validate_response(arm, raw, *case) == {"spans": payload}
    with pytest.raises(ValidationError, match="span_order_arm_invalid"):
        build_request("unknown", *case)


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("invalid", ["foreign_candidate", "extra_field", "blank", "whitespace"])
def test_all_orders_reject_invalid_selection_fields(case, arm, invalid):
    view = build_request(arm, *case)
    payload = {rep: options["enum"][-1] for rep, options in view["schema"]["properties"].items()}
    rep = next(iter(payload))
    if invalid == "extra_field":
        payload["UNEXPECTED"] = "NONE"
        error = "stage_fields_invalid"
    else:
        payload[rep] = {"foreign_candidate": "P999", "blank": "", "whitespace": " \t"}[invalid]
        error = "stage_value_invalid"
    with pytest.raises(ValidationError, match=error):
        validate_response(arm, json.dumps(payload), *case)
