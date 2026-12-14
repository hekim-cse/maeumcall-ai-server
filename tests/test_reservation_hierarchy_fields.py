"""Offline tests for HB fixed proposals, prompt equivalence and strict hierarchy composition."""

import hashlib
import json
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint.hierarchy_fields import (
    compose_hierarchy_decisions,
    fixed_proposals,
    hierarchy_messages,
    hierarchy_schema,
    parse_hierarchy_decisions,
    singleton_proposals,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals/release_dialogue/reservation_hierarchy_reviewed.v1.json"


@pytest.fixture
def dataset():
    return json.loads(DATA.read_bytes())


@pytest.fixture
def mixed(dataset):
    return next(case for case in dataset["cases"] if case["id"] == "HB04")


def _messages(case, stage, proposals=None):
    return hierarchy_messages(
        case["scenario"] + "_extraction",
        case["prior"]["conversation_state"],
        case["prior"]["fields"],
        case["user_message"],
        fixed_proposals(case) if proposals is None else proposals,
        stage,
    )


def test_frozen_review_and_complete_original_draft(dataset):
    approval = dataset["approval"]
    assert approval["status"] == "user_adopted_all_16"
    review = ROOT / dataset["source_review_path"]
    assert hashlib.sha256(review.read_bytes()).hexdigest() == dataset["source_review_sha256"]
    # The approval and seed-only enrichment must not silently rewrite even one
    # original case, proposal, expectation, or draft summary entry.
    cases = deepcopy(dataset["cases"])
    for case in cases:
        assert case["approval_status"] == "user_adopted"
        case["approval_status"] = "draft_unreviewed"
        prior = case["prior"]
        assert prior["fields"].pop("selected_time") is None
        assert prior.pop("intent") == "reservation"
        assert prior.pop("user_action") == "continue_collecting"
        assert prior.pop("availability_fields") == {
            "availability_status": None,
            "availability_reason": None,
            "available_time": None,
            "alternative_times": [],
            "availability_message_hint": None,
            "reservation_confirmed": None,
        }
    reconstructed = (
        json.dumps(
            {
                "status": dataset["draft_status"],
                "summary": dataset["summary"],
                "cases": cases,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")
    assert hashlib.sha256(reconstructed).hexdigest() == approval["draft_sha256"]


def test_review_inventory_paired_and_mixed_sources(dataset):
    cases = dataset["cases"]
    assert [c["id"] for c in cases] == [f"HB{i:02d}" for i in range(1, 17)]
    assert Counter(c["scenario"] for c in cases) == {
        "hospital": 4,
        "restaurant": 4,
        "hair_salon": 4,
        "study_room": 4,
    }
    assert Counter(p["decision"] for c in cases for p in c["proposals"]) == {
        "A": 8,
        "R": 8,
        "H": 8,
    }
    groups = defaultdict(list)
    for case in cases:
        groups[case["contrast_group"]].append(case)
        projected = fixed_proposals(case)
        assert len(projected) == len(case["proposals"])
        for proposal in case["proposals"]:
            source = proposal["source"]
            assert (
                case["user_message"][source["start"] : source["end"]]
                == source["text"]
                == proposal["value"]
            )
            assert (proposal["fit"], proposal["certainty"]) == {
                "A": (True, True),
                "R": (False, None),
                "H": (True, False),
            }[proposal["decision"]]
            assert projected[proposal["field"]]["source"] == source
    paired = [g for name, g in groups.items() if name.endswith("paired")]
    mixed = [g for name, g in groups.items() if name.endswith("mixed")]
    assert len(paired) == len(mixed) == 4
    for group in paired:
        assert len(group) == 3
        assert len({c["seed_utterance"] for c in group}) == 1
        assert len({c["proposals"][0]["value"] for c in group}) == 1
        assert {c["proposals"][0]["decision"] for c in group} == {"A", "R", "H"}
    for group in mixed:
        assert len(group) == 1
        assert {p["decision"] for p in group[0]["proposals"]} == {"A", "R", "H"}


def test_projection_is_gold_blind_and_does_not_mutate(mixed):
    frozen = deepcopy(mixed)
    clean = fixed_proposals(mixed)
    tampered_gold = deepcopy(mixed)
    tampered_gold["expected"] = {"should_not_leak": "GOLD_EXPECTED_SENTINEL"}
    tampered_gold["summary"] = "GOLD_SUMMARY_SENTINEL"
    for proposal in tampered_gold["proposals"]:
        proposal.update(
            {
                "decision": "GOLD_DECISION_SENTINEL",
                "fit": "GOLD_FIT_SENTINEL",
                "certainty": "GOLD_CERTAINTY_SENTINEL",
                "reason": "GOLD_REASON_SENTINEL",
                "normalized_value": "GOLD_NORMALIZED_SENTINEL",
            }
        )
        proposal["source"]["unexpected"] = "GOLD_SOURCE_METADATA_SENTINEL"
    assert fixed_proposals(tampered_gold) == clean
    assert all(
        set(record) == {"value", "prior", "kind", "source", "source_matches", "selection_id"}
        for record in clean.values()
    )
    assert all(record["selection_id"] is None for record in clean.values())
    for stage in ("flat", "fit", "certainty"):
        assert _messages(tampered_gold, stage) == _messages(mixed, stage)
        assert "GOLD_" not in json.dumps(_messages(tampered_gold, stage))
    assert mixed == frozen


def test_batch_singleton_and_stages_share_context_and_criteria(mixed):
    proposals = fixed_proposals(mixed)
    frozen = deepcopy(proposals)
    messages = {stage: _messages(mixed, stage) for stage in ("flat", "fit", "certainty")}
    assert messages["fit"][0] == messages["certainty"][0] == messages["flat"][0]
    # Only the last line (requested labels) may differ across diagnostic stages.
    assert len({m[1]["content"].rsplit("\n", 1)[0] for m in messages.values()}) == 1
    parts = singleton_proposals(proposals)
    assert tuple(next(iter(part)) for part in parts) == tuple(sorted(proposals))
    for part in parts:
        m = _messages(mixed, "flat", proposals=part)
        # The exactly same full prior/current utterance and field-specific
        # criteria are retained; only the row inventory is partitioned.
        reference = messages["flat"][1]["content"].split("\n고정 제안:\n")
        singleton = m[1]["content"].split("\n고정 제안:\n")
        assert singleton[0] == reference[0]
        singleton_rows, singleton_rules = singleton[1].split("\n", 1)
        batch_rows, batch_rules = reference[1].split("\n", 1)
        assert singleton_rules == batch_rules
        assert json.loads(singleton_rows)[0] in json.loads(batch_rows)
        assert len(json.loads(singleton_rows)) == 1
    assert proposals == frozen


@pytest.mark.parametrize(
    ("stage", "choices"),
    [
        ("flat", ["A", "R", "H"]),
        ("fit", ["0", "1"]),
        ("certainty", ["0", "1"]),
    ],
)
def test_schema_and_strict_valid_decisions(mixed, stage, choices):
    proposals = fixed_proposals(mixed)
    keys = sorted(proposals)
    schema = hierarchy_schema(proposals, stage)
    assert schema == {
        "type": "object",
        "properties": {field: {"type": "string", "enum": choices} for field in keys},
        "required": keys,
        "additionalProperties": False,
    }
    # Parser is exact even when the JSON object key order differs.
    ordered = dict.fromkeys(reversed(keys), choices[0])
    parsed = parse_hierarchy_decisions(json.dumps(ordered), proposals, stage)
    assert parsed == dict.fromkeys(keys, choices[0])
    assert list(parsed) == keys


@pytest.mark.parametrize(
    "raw",
    [
        '{"department":"0","department":"1"}',
        '{"department":1}',
        '{"department":true}',
        '{"department":null}',
        '{"department":"A"}',
        '{"department":"1","unexpected":"0"}',
        "{}",
        '["1"]',
        'foo {"department":"1"}',
        '{"department":"1"} {}',
    ],
)
def test_binary_contract_rejects_invalid_values_and_missing_extra_duplicate_keys(raw, dataset):
    proposals = fixed_proposals(dataset["cases"][0])
    with pytest.raises(ValueError):
        parse_hierarchy_decisions(raw, proposals, "fit")


def test_flat_contract_rejects_binary_and_duplicate_response(dataset):
    proposals = fixed_proposals(dataset["cases"][0])
    with pytest.raises(ValueError):
        parse_hierarchy_decisions('{"department":"1"}', proposals, "flat")
    with pytest.raises(ValueError):
        parse_hierarchy_decisions('{"department":"A","department":"R"}', proposals, "flat")


def test_hierarchy_composition_independent_and_cascade():
    fit = {"department": "1", "time": "0", "user_name": "1"}
    expected = {"department": "H", "time": "R", "user_name": "A"}
    cascade = {"department": "0", "user_name": "1"}
    # Independent certainty for R is ignored whichever answer is emitted.
    assert compose_hierarchy_decisions(fit, cascade) == expected
    for irrelevant in ("0", "1"):
        certainty = {**cascade, "time": irrelevant}
        assert compose_hierarchy_decisions(fit, certainty, independent=True) == expected
        with pytest.raises(ValueError):
            compose_hierarchy_decisions(fit, certainty)
    with pytest.raises(ValueError):
        compose_hierarchy_decisions(fit, cascade, independent=True)
    # The active cascade with no predicted relevant fields legitimately skips
    # certainty entirely; no missing value is fabricated for that stage.
    assert compose_hierarchy_decisions(dict.fromkeys(fit, "0"), {}) == dict.fromkeys(fit, "R")


@pytest.mark.parametrize(
    ("fit", "certainty"),
    [
        ({"department": "1"}, {}),
        ({"department": "A"}, {}),
        ({"department": True}, {}),
        ({"department": "1"}, {"department": 1}),
        ({"department": "0"}, {"department": "1"}),
        ({}, {}),
    ],
)
def test_hierarchy_rejects_missing_or_invalid_stage_outputs(fit, certainty):
    with pytest.raises(ValueError):
        compose_hierarchy_decisions(fit, certainty)


def test_fixed_proposals_fail_closed_on_broken_sources_and_fields(mixed):
    bad = deepcopy(mixed)
    bad["proposals"][0]["source"]["start"] += 1
    with pytest.raises(ValueError):
        fixed_proposals(bad)
    bad = deepcopy(mixed)
    bad["proposals"][0]["source"]["start"] = True
    with pytest.raises(ValueError):
        fixed_proposals(bad)
    bad = deepcopy(mixed)
    bad["proposals"] += [deepcopy(bad["proposals"][0])]
    with pytest.raises(ValueError):
        fixed_proposals(bad)
    bad = deepcopy(mixed)
    bad["proposals"][0]["field"] = "designer"
    with pytest.raises(ValueError):
        fixed_proposals(bad)
    bad = deepcopy(mixed)
    bad["proposals"][0]["value"] = " "
    with pytest.raises(ValueError):
        fixed_proposals(bad)
    bad = deepcopy(mixed)
    bad["prior"]["conversation_state"] = "confirming_info"
    with pytest.raises(ValueError):
        fixed_proposals(bad)


def test_message_boundary_rechecks_prior_source_and_ignores_unknown_keys(mixed):
    good = fixed_proposals(mixed)
    key = next(iter(good))
    bad = deepcopy(good)
    bad[key]["prior"] = "wrong-prior"
    with pytest.raises(ValueError):
        _messages(mixed, "fit", bad)
    bad = deepcopy(good)
    bad[key]["source_matches"][0]["end"] -= 1
    with pytest.raises(ValueError):
        _messages(mixed, "certainty", bad)
    bad = deepcopy(good)
    bad[key]["source"]["text"] = "wrong-source"
    with pytest.raises(ValueError):
        _messages(mixed, "flat", bad)
    bad = deepcopy(good)
    bad[key]["reason"] = "GOLD_SENTINEL"
    assert _messages(mixed, "fit", bad) == _messages(mixed, "fit", good)
    with pytest.raises(ValueError):
        _messages(mixed, "wrong-stage")
    with pytest.raises(ValueError):
        hierarchy_schema({}, "certainty")
    assert singleton_proposals({}) == ()
