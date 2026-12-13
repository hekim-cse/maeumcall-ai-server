"""Offline candidate coverage against frozen, reviewed RG and real-route seed fixtures."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.schema import build_schema

ROOT = Path(__file__).resolve().parents[1]
REVIEWED = ROOT / "evals/release_dialogue/reservation_candidate_id_reviewed.v1.json"
SEED = ROOT / "evals/release_dialogue/reservation_candidate_id_seed.v1.json"
PROTOCOL = ROOT / "experiments/release_schema_constraint/protocol_reservation_candidate_ids_v1.json"


@pytest.fixture(scope="module")
def frozen():
    reviewed_bytes = REVIEWED.read_bytes()
    seed_bytes = SEED.read_bytes()
    approved = json.loads(reviewed_bytes)
    seeds = json.loads(seed_bytes)
    protocol = json.loads(PROTOCOL.read_bytes())
    assert (
        hashlib.sha256(reviewed_bytes).hexdigest()
        == seeds["dataset_sha256"]
        == protocol["reviewed_dataset_sha256"]
    )
    assert hashlib.sha256(seed_bytes).hexdigest() == protocol["source_journal_sha256"]
    cases = {case["id"]: case for case in approved["cases"]}
    requests = {record["case_id"]: record for record in seeds["requests"]}
    assert len(cases) == len(approved["cases"]) == len(requests) == len(seeds["requests"]) == 16
    assert set(cases) == set(requests)
    return cases, requests, protocol


def _plan(case, record, *, reverse_fields=()):
    req = record["request"]
    saved = record["seed"]["response"]
    assert req["userMessage"] == case["user_message"]
    assert (
        req["conversationState"]
        == saved["conversationState"]
        == case["prior"]["conversation_state"]
    )
    assert req["scenarioState"] == saved["scenarioState"]
    assert record["seed"]["http_status"] == 200
    for field, value in case["prior"]["fields"].items():
        assert field in req["scenarioState"] and req["scenarioState"][field] == value, (
            f"Seed field differs from approved prior: {field}"
        )
    schema = build_schema(
        case["scenario"] + "_extraction",
        req["conversationState"],
        req["scenarioState"],
        conditioned=True,
    )
    # Only actual seeded API state and the current utterance, not reviewed labels.
    return build_candidate_id_plan(
        schema, req["userMessage"], req["scenarioState"], reverse_fields=reverse_fields
    )


def _collection_fields(plan):
    branches = plan.schema.get("anyOf", [plan.schema])
    return next(
        branch["properties"]
        for branch in branches
        if branch["properties"]["user_action"]["enum"] == ["continue_collecting"]
    )


def test_frozen_seed_source_span_and_selectable_recall(frozen):
    cases, requests, _ = frozen
    planned = included = eligible = 0
    for case_id, case in cases.items():
        plan = _plan(case, requests[case_id])
        fields = _collection_fields(plan)
        assert all(
            case["user_message"][candidate.start : candidate.end] == candidate.surface
            for candidate in plan.candidates
        )
        for field, expected in case["expected"]["typed_fields"].items():
            if expected["operation"] not in {"N", "C"}:
                continue
            planned += 1
            source = expected["source"]
            matches = [
                candidate
                for candidate in plan.candidates
                if (candidate.field, candidate.start, candidate.end, candidate.surface)
                == (field, source["start"], source["end"], source["text"])
            ]
            assert len(matches) <= 1
            included += bool(matches)
            if matches and matches[0].selection_id is not None:
                assert matches[0].selection_id.startswith(expected["operation"])
                assert matches[0].selection_id in fields[field]["enum"]
                eligible += 1
    assert planned == included == eligible == 19


def test_matching_but_incorrect_seed_and_target_prior_rejected(frozen):
    cases, requests, _ = frozen
    record = deepcopy(requests["RG01"])
    record["request"]["scenarioState"]["department"] = "내과"
    record["seed"]["response"]["scenarioState"]["department"] = "내과"
    with pytest.raises(AssertionError, match="Seed field differs from approved prior: department"):
        _plan(cases["RG01"], record)


def test_frozen_remap_controls_preserve_candidate_geometry_and_change_wire_ids(frozen):
    cases, requests, protocol = frozen
    controls = protocol["remap_fields"]
    assert controls == {
        "RG02": ["date"],
        "RG06": ["party_size"],
        "RG08": ["party_size"],
        "RG10": ["date"],
        "RG14": ["start_time"],
    }
    for case_id, fields in controls.items():
        case, record = cases[case_id], requests[case_id]
        ordinary = _plan(case, record)
        remapped = _plan(case, record, reverse_fields=fields)
        assert len(ordinary.candidates) == len(remapped.candidates)
        # Compare display order including geometry and canonical value—not just a set.
        before = _collection_fields(ordinary)
        after = _collection_fields(remapped)
        changed = 0
        remap_by_field = {field: {"K": "K", "U": "U"} for field in fields}
        for a, b in zip(ordinary.candidates, remapped.candidates, strict=True):
            assert (a.field, a.start, a.end, a.surface, a.canonical) == (
                b.field,
                b.start,
                b.end,
                b.surface,
                b.canonical,
            )
            if a.field not in fields:
                assert (a.candidate_id, a.selection_id) == (b.candidate_id, b.selection_id)
                continue
            assert a.candidate_id != b.candidate_id  # Reviewed controls each have two mentions.
            if a.selection_id is None:
                assert b.selection_id is None
            else:
                assert b.selection_id is not None and a.selection_id[0] == b.selection_id[0]
                assert a.selection_id != b.selection_id
                assert a.selection_id in before[a.field]["enum"]
                assert b.selection_id in after[b.field]["enum"]
                remap_by_field[a.field][a.selection_id] = b.selection_id
                changed += 1
        assert changed >= 1, case_id
        assert ordinary.fields == remapped.fields
        assert all(before[field] == after[field] for field in before if field not in fields)
        # Full allowed sets retain K/U and contain only the active candidate IDs,
        # even when the user did not request an update (RG08).
        for field in fields:
            remapping = remap_by_field[field]
            assert before[field]["enum"] == sorted(remapping)
            assert after[field]["enum"] == sorted(remapping.values())
