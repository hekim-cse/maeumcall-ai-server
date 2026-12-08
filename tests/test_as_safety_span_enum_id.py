import json
import re

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_enum_id import (
    ARMS,
    build_request,
    candidate_metadata,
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
    message = "기기를 접수해요. 기기에서 갑자기 P999 연기가 나고 불꽃이 튀었어요. 확인해주세요."
    clauses = split_clauses(message)
    quotes = (
        "연기가",
        "기기에서 갑자기 P999 연기가 나고",
        "갑자기 P999 연기가 나고",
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


def test_factors_preserve_canonical_membership(case):
    original = build_stage_request(3, *case)
    assert build_request("original", *case) == original
    base = candidate_metadata("original", *case)
    for arm in ARMS:
        view = build_request(arm, *case)
        meta = candidate_metadata(arm, *case)
        assert view["candidate_ids"] == original["candidate_ids"]
        assert meta["group_candidate_ids"] == base["group_candidate_ids"]
        for rep, ids in meta["cluster_enum_ids"].items():
            assert set(ids) == set(base["cluster_enum_ids"][rep])
            assert view["schema"]["properties"][rep]["enum"][0] == "NONE"
        if arm != "id_shuffle":
            assert view["messages"] == original["messages"]
            assert meta["canonical_to_wire"] == base["canonical_to_wire"]
        else:
            assert meta["cluster_enum_ids"] == base["cluster_enum_ids"]
            assert meta["canonical_to_wire"] != base["canonical_to_wire"]
    reverse = candidate_metadata("enum_reverse", *case)
    assert all(
        ids == base["cluster_enum_ids"][rep][::-1]
        for rep, ids in reverse["cluster_enum_ids"].items()
    )
    assert candidate_metadata("id_shuffle", *case) == candidate_metadata("id_shuffle", *case)


@pytest.mark.parametrize("arm", ARMS)
def test_all_candidate_ids_roundtrip(case, arm):
    meta = candidate_metadata(arm, *case)
    for rep, ids in meta["cluster_enum_ids"].items():
        for pid in ids:
            payload = dict.fromkeys(meta["cluster_enum_ids"], "NONE")
            payload[rep] = meta["canonical_to_wire"][pid]
            out = validate_response(arm, json.dumps(payload), *case)
            assert out["spans"][rep] == pid


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("bad", ["P999", " ", "", "extra"])
def test_invalid_response_rejected(case, arm, bad):
    view = build_request(arm, *case)
    payload = dict.fromkeys(view["schema"]["properties"], "NONE")
    if bad == "extra":
        payload["UNKNOWN"] = "NONE"
    else:
        payload[next(iter(payload))] = bad
    with pytest.raises(ValidationError):
        validate_response(arm, json.dumps(payload), *case)


def test_id_shuffle_prompt_visible_quotes_decode_to_original(case):
    original = build_request("original", *case)
    shuffled = build_request("id_shuffle", *case)
    original_text = original["messages"][1]["content"]
    shuffled_text = shuffled["messages"][1]["content"]
    original_header, original_candidates = original_text.split("원문 후보:\n", 1)
    shuffled_header, shuffled_candidates = shuffled_text.split("원문 후보:\n", 1)
    assert original_header == shuffled_header
    assert "P999" in shuffled_header

    def displayed_candidates(source):
        result = {}
        rep = None
        for line in source.split("\n\n", 1)[0].splitlines():
            if line.startswith("사건 묶음 "):
                rep = line.removeprefix("사건 묶음 ").removesuffix(":")
            else:
                group, options = line.split("]: ", 1)
                for option in options.split(" / "):
                    wire, quote = option.split("=", 1)
                    assert re.fullmatch(r"P[0-9]+", wire)
                    result[(rep, group, quote)] = wire
        return result

    original_ids = displayed_candidates(original_candidates)
    shuffled_ids = displayed_candidates(shuffled_candidates)
    assert original_ids.keys() == shuffled_ids.keys()
    assert any("P999" in quote for _, _, quote in shuffled_ids)
    assert any(original_ids[key] != shuffled_ids[key] for key in original_ids)
    for key, wire in shuffled_ids.items():
        rep = key[0]
        response = dict.fromkeys(shuffled["schema"]["properties"], "NONE")
        response[rep] = wire
        assert wire in shuffled["schema"]["properties"][rep]["enum"]
        assert (
            validate_response("id_shuffle", json.dumps(response), *case)["spans"][rep]
            == (original_ids[key])
        )
