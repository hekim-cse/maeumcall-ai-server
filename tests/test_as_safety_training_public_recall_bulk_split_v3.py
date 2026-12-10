"""Targeted review successor preserves prior source allocation and labels."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_split_v3 as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(inputs)


def test_prior_and_targeted_disjoint_exact_partition(result, inputs):
    prior = inputs["previous_split"]
    original = inputs["adopted_candidates"]["proposals"]
    cumulative = inputs["cumulative_adoption"]["proposals"]
    assert cumulative[:76] == original
    assert len(cumulative) == 165
    coords = [(p["case_id"], p["clause_index"], p["start"], p["end"]) for p in cumulative]
    assert len(set(coords)) == len(coords)
    held = set(prior["held_case_ids"])
    assert not held.intersection(p["case_id"] for p in cumulative)
    assert result["held_case_ids"] == prior["held_case_ids"]
    assert result["held_root_ids"] == prior["held_root_ids"]
    assert result["held_case_reference_ids_excluded"] == prior["held_case_reference_ids_excluded"]

    expected = {"train": (158, 40, 69, 4404, 25, 32), "validation": (48, 13, 43, 1590, 7, 25)}
    for intent, values in expected.items():
        part = result["partitions"][intent]
        old = prior["partitions"][intent]
        for key in (
            "source_roots",
            "case_ids",
            "stress_groups",
            "candidate_selection_eligible_exact_reference_ids",
            "nonvisible_reference_ids",
        ):
            assert part[key] == old[key]
        negs = set(part["candidate_selection_eligible_not_exact_ids"])
        holds = set(part["held_candidate_ids"])
        assert not negs & holds
        assert negs == {
            p["candidate_id"]
            for p in cumulative
            if p["assigned_intent"] == intent and p["adopted_decision"] == "not_exact"
        }
        assert holds == {
            p["candidate_id"]
            for p in cumulative
            if p["assigned_intent"] == intent and p["adopted_decision"] == "hold"
        }
        assert not set(old["candidate_selection_eligible_not_exact_ids"]) & set(
            part["targeted_added_not_exact_ids"]
        )
        assert not set(old["held_candidate_ids"]) & set(part["targeted_added_hold_ids"])
        assert part["targeted_added_not_exact_ids"] == sorted(
            p["candidate_id"]
            for p in cumulative[76:]
            if p["assigned_intent"] == intent and p["adopted_decision"] == "not_exact"
        )
        assert part["targeted_added_hold_ids"] == sorted(
            p["candidate_id"]
            for p in cumulative[76:]
            if p["assigned_intent"] == intent and p["adopted_decision"] == "hold"
        )
        c = part["candidate_counts"]
        assert (
            c["visible_exact_references"],
            c["adopted_visible_not_exact"],
            c["adopted_hold"],
            c["unreviewed_visible_nonreference_coordinates"],
            c["targeted_adopted_not_exact"],
            c["targeted_adopted_hold"],
        ) == values
        assert c["total_visible_coordinates"] == sum(values[:4])


def test_readiness_is_not_release(result):
    assert result["adopted_candidate_count"] == 165
    assert result["targeted_candidate_count"] == 89
    assert result["semantic_hold_count"] == 112
    assert result["adopted_not_exact_count"] == 53
    assert result["coordinate_labels_are_exact_boundary_judgments_not_event_absence"]
    assert result["previous_bulk_split_v2_preserved"]
    assert result["readiness"]["provisional_stress_group_counts"] == {
        "train": 102,
        "validation": 32,
    }
    assert result["readiness"]["numeric_source_group_threshold_reached_only"]
    assert not result["readiness"]["independent_source_group_threshold_established"]
    assert not result["readiness"]["representative_negative_pool_established"]
    assert not result["readiness"]["training_readiness_pass"]
    assert not result["prior_development_cohorts_combined"]
    assert not result["source_independence_established"]
    assert all(
        result[key] is False
        for key in ("training_authorized", "training_executed", "model_invoked", "sealed_data_used")
    )


@pytest.mark.parametrize("key", tuple(split.previous.PINS | split.PINS))
def test_pinned_canonical_input_mutation_rejected(inputs, key):
    altered = deepcopy(inputs)
    altered[key]["unreviewed"] = True
    with pytest.raises(ValueError, match="canonical input differs"):
        split.build_split(altered)


def test_byte_tamper_rejected_even_if_parsed_json_equal(tmp_path, monkeypatch):
    original, byte_digest, canonical_digest = split.PINS["targeted_draft"]
    raw = original.read_bytes()
    changed = raw + b" \n"
    assert raw != changed and json.loads(raw) == json.loads(changed)
    tmp = tmp_path / "targeted-contrast-review.v1.json"
    tmp.write_bytes(changed)
    monkeypatch.setitem(split.PINS, "targeted_draft", (tmp, byte_digest, canonical_digest))
    with pytest.raises(ValueError, match="byte digest differs: targeted_draft"):
        split.load_inputs()


def test_reproduction_immutable_and_failure_retry(result, tmp_path, monkeypatch):
    expected = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    assert split.OUTPUT.read_bytes() == expected
    output = tmp_path / "existing.json"
    output.write_bytes(b"different data")
    monkeypatch.setattr(split, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["split"])
    with pytest.raises(FileExistsError):
        split.main()
    assert output.read_bytes() == b"different data"
    target = tmp_path / "new.json"
    monkeypatch.setattr(split, "OUTPUT", target)
    with monkeypatch.context() as patch:

        def fail_link(*args, **kwargs):
            raise OSError("injected failure")

        patch.setattr(io.os, "link", fail_link)
        with pytest.raises(OSError, match="injected failure"):
            split.main()
    assert not target.exists()
    assert list(tmp_path.iterdir()) == [output]
    split.main()
    assert target.read_bytes() == expected
    monkeypatch.setattr(sys, "argv", ["split", "--check"])
    split.main()
    link = tmp_path / "link.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="targeted split differs"):
        split.main()
