"""Source-only contract and factorial isolation regressions; no model calls."""

import copy
import json

import pytest

from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.sparse_event_selection import (
    build_gate_request,
    build_selection_request,
    decode_gate,
    decode_selection,
)
from experiments.as_safety_v2.staged_grouping import group_candidates

MESSAGE = "연기가 났어요. 문이 닫혔어요. 불꽃이 튀었어요. 액체가 샜어요."


@pytest.fixture()
def lattice():
    return _make_lattice(
        MESSAGE,
        split_clauses(MESSAGE),
        [(1, 0, 7), (1, 4, 7), (1, 0, 3), (2, 0, 7), (3, 0, 7), (4, 0, 6), (1, 0, 5)],
    )


def _json(*ids, decision="select", occurrence="observed"):
    return json.dumps(
        {
            "decision": decision,
            "events": [{"event_id": pid, "occurrence": occurrence} for pid in ids],
        }
    )


def _positions(lattice, *ids):
    lookup = {candidate.id: candidate for candidate in lattice.candidates}
    return [[lookup[pid].clause_index, lookup[pid].start, lookup[pid].end] for pid in ids]


def test_gate_includes_all_group_ids_and_concrete_nonoccurring_mentions(lattice):
    messages, schema = build_gate_request(MESSAGE, lattice)
    groups = group_candidates(lattice)
    assert schema["required"] == [group.id for group in groups]
    assert schema["additionalProperties"] is False
    content = messages[1]["content"]
    assert "부정한 경우" in content and "가정하거나 이미 해결된" in content
    assert "ordinary처럼 제외하지" in content
    for group in groups:
        assert schema["properties"][group.id]["enum"] == ["event", "ordinary", "abstain"]
        assert content.count(f"{group.id} [중첩 후보 묶음]") == 1
        for candidate in group.candidates:
            assert content.count(f"{candidate.id} [") == 1


def test_gate_strict_reordering_is_semantically_irrelevant(lattice):
    groups = group_candidates(lattice)
    labels = dict(
        zip((group.id for group in groups), ("event", "ordinary", "abstain") * 3, strict=False)
    )
    response = decode_gate(json.dumps(dict(reversed(list(labels.items())))), MESSAGE, lattice)
    assert response == {"status": "ok", "decisions": labels}
    assert list(response["decisions"]) == list(labels)


@pytest.mark.parametrize("value", ["no_event", "", " ", 1, None, True, "EVENT"])
def test_gate_rejects_nonstrict_label(lattice, value):
    payload = dict.fromkeys((g.id for g in group_candidates(lattice)), "ordinary")
    payload[next(iter(payload))] = value
    assert decode_gate(json.dumps(payload), MESSAGE, lattice) == {
        "status": "gate_decision_invalid",
        "decisions": {},
    }


def test_gate_rejects_missing_extra_duplicate_and_nonfinite(lattice):
    payload = dict.fromkeys((g.id for g in group_candidates(lattice)), "ordinary")
    first = next(iter(payload))
    missing = copy.deepcopy(payload)
    del missing[first]
    for invalid in (missing, {**payload, "unexpected": "ordinary"}):
        assert decode_gate(json.dumps(invalid), MESSAGE, lattice)["status"] == "gate_fields_invalid"
    raw = '{"' + first + '":"ordinary",' + json.dumps(payload)[1:]
    assert decode_gate(raw, MESSAGE, lattice)["status"] == "duplicate_key"
    raw = json.dumps(payload).replace('"ordinary"', "1e400", 1)
    assert decode_gate(raw, MESSAGE, lattice)["status"] == "nonfinite_number"


@pytest.mark.parametrize("filtered", [False, True])
def test_factorial_ceiling_changes_only_max_items(lattice, filtered):
    groups = group_candidates(lattice)
    retained = [group.id for group in groups[1:]] if filtered else None
    a_messages, a_schema = build_selection_request(MESSAGE, lattice, allowed_groups=retained)
    b_messages, b_schema = build_selection_request(
        MESSAGE, lattice, allowed_groups=retained, capped=True
    )
    assert a_messages == b_messages
    assert a_schema["properties"]["events"]["maxItems"] > 3
    assert b_schema["properties"]["events"]["maxItems"] == 3
    a_schema["properties"]["events"]["maxItems"] = 3
    assert a_schema == b_schema


def test_filter_changes_inventory_not_ids_order_or_source_context(lattice):
    groups = group_candidates(lattice)
    retained = (groups[-1], groups[0])
    request, schema = build_selection_request(
        MESSAGE, lattice, allowed_groups=[g.id for g in retained]
    )
    assert (
        request
        == build_selection_request(MESSAGE, lattice, allowed_groups=[groups[0].id, groups[-1].id])[
            0
        ]
    )
    assert schema["properties"]["events"]["items"]["properties"]["event_id"]["enum"] == [
        c.id for g in (groups[0], groups[-1]) for c in g.candidates
    ]
    assert "문이 닫혔어요" in request[1]["content"]  # Source context remains verbatim.
    assert groups[1].id + " [" not in request[1]["content"]
    assert set(schema["required"]) == {"decision", "events"}
    capped = build_selection_request(
        MESSAGE, lattice, allowed_groups=[g.id for g in retained], capped=True
    )
    assert capped == (request, schema)  # The bound is vacuous with fewer than 3 groups.


@pytest.mark.parametrize("retained", [[], ["G999"], ["G001", "G001"], "G001", [None]])
def test_invalid_group_subset_is_not_silently_normalized(lattice, retained):
    with pytest.raises(ValueError):
        build_selection_request(MESSAGE, lattice, allowed_groups=retained)
    with pytest.raises(ValueError):
        decode_selection(_json(decision="no_event"), MESSAGE, lattice, allowed_groups=retained)


@pytest.mark.parametrize("occurrence", ["observed", "uncertain", "nonoccurring"])
def test_valid_selected_occurrence_is_preserved(lattice, occurrence):
    response = decode_selection(_json("P001", occurrence=occurrence), MESSAGE, lattice, capped=True)
    assert response == {
        "status": "ok",
        "selection_valid": True,
        "decision": "select",
        "raw_coordinates": _positions(lattice, "P001"),
        "predictions": [
            dict(
                zip(("clause_index", "start", "end"), _positions(lattice, "P001")[0], strict=True),
                occurrence=occurrence,
            )
        ],
        "abstained": False,
    }


@pytest.mark.parametrize("decision", ["no_event", "abstain"])
def test_explicit_empty_decisions_are_distinct(lattice, decision):
    response = decode_selection(_json(decision=decision), MESSAGE, lattice)
    assert response == {
        "status": "ok",
        "selection_valid": True,
        "decision": decision,
        "raw_coordinates": [],
        "predictions": [],
        "abstained": decision == "abstain",
    }


def test_uncapped_excess_keeps_raw_but_is_common_rejected(lattice):
    ids = ("P001", "P004", "P005", "P006")
    raw = _json(*ids)
    uncapped = decode_selection(raw, MESSAGE, lattice)
    capped = decode_selection(raw, MESSAGE, lattice, capped=True)
    assert uncapped["selection_valid"] and uncapped["decision"] == "select"
    assert uncapped["status"] == "events_invalid"
    assert not capped["selection_valid"] and capped["decision"] is None
    assert capped["status"] == "selection_count_invalid"
    for response in (uncapped, capped):
        assert response["raw_coordinates"] == _positions(lattice, *ids)
        assert response["predictions"] == []
        assert response["abstained"] is None


def test_overlap_across_groups_rejected_by_common_contract(lattice):
    # P001 is a wider span; P003 overlaps it geometrically but falls into a distinct group.
    group_ids = {c.id: g.id for g in group_candidates(lattice) for c in g.candidates}
    assert group_ids["P001"] != group_ids["P003"]
    ids = ("P003", "P001")  # same start, narrower first, valid sparse order
    response = decode_selection(_json(*ids), MESSAGE, lattice)
    assert response["status"] == "event_order_invalid"
    assert response["selection_valid"] is True
    assert response["decision"] == "select"
    assert response["raw_coordinates"] == _positions(lattice, *ids)
    assert response["predictions"] == []
    assert response["abstained"] is None


def test_group_duplication_and_wrong_order_never_repaired(lattice):
    group_ids = {c.id: g.id for g in group_candidates(lattice) for c in g.candidates}
    group = next(g for g in group_candidates(lattice) if len(g.candidates) > 1)
    ids = tuple(c.id for c in group.candidates[:2])
    assert group_ids[ids[0]] == group_ids[ids[1]]
    for requested, status in (
        (ids, "selection_group_duplicate"),
        (("P001", "P001"), "selection_group_duplicate"),
        (("P004", "P001"), "selection_order_invalid"),
    ):
        response = decode_selection(_json(*requested), MESSAGE, lattice)
        assert response["status"] == status
        assert response["raw_coordinates"] == _positions(lattice, *requested)
        assert response["selection_valid"] is False
        assert response["decision"] is None
        assert response["predictions"] == []


def test_gated_out_candidate_is_not_approved_or_erased_from_raw_diagnostic(lattice):
    groups = group_candidates(lattice)
    denied_id = groups[-1].candidates[0].id
    response = decode_selection(
        _json(denied_id), MESSAGE, lattice, allowed_groups=[group.id for group in groups[:-1]]
    )
    assert response["status"] == "candidate_group_excluded"
    assert response["raw_coordinates"] == _positions(lattice, denied_id)
    assert response["selection_valid"] is False
    assert response["predictions"] == []


@pytest.mark.parametrize(
    "raw,status",
    [
        (_json(decision="select"), "selection_decision_conflict"),
        (_json("P001", decision="abstain"), "selection_decision_conflict"),
        (_json("P001", decision="no_event"), "selection_decision_conflict"),
        (_json(decision=" "), "selection_decision_invalid"),
        (_json("P001", occurrence=" "), "occurrence_invalid"),
        (_json("P001", occurrence="reported"), "occurrence_invalid"),
        (
            '{"decision":"select","events":[{"event_id":"P001","occurrence":"observed","extra":true}]}',
            "event_fields_invalid",
        ),
        (_json("P999"), "candidate_id_invalid"),
        ('{"decision":"no_event","events":[],"extra":false}', "selection_fields_invalid"),
        ('{"decision":"no_event","events":1e400}', "nonfinite_number"),
        ('{"decision":"no_event","decision":"abstain","events":[]}', "duplicate_key"),
        (" \t\n", "invalid_json"),
    ],
)
def test_selection_failure_is_neither_abstention_nor_prediction(lattice, raw, status):
    response = decode_selection(raw, MESSAGE, lattice)
    assert response["status"] == status
    assert response["predictions"] == []
    assert response["selection_valid"] is False
    assert response["decision"] is None
    assert response["abstained"] is None
