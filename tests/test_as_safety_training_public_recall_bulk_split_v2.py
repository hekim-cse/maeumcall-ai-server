"""Bulk candidate coordinate eligibility diagnostic regression."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_artifact_io as io
from scripts import as_safety_training_public_recall_bulk_split_v2 as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(inputs)


def test_exact_partition_label_counts_and_exclusions(result, inputs):
    expected = {"train": (158, 1, 15, 37, 4461), "validation": (48, 0, 6, 18, 1622)}
    source = {c["id"]: c for c in inputs["source"]["cases"]}
    proposals = inputs["adopted_candidates"]["proposals"]
    seen = set()
    for intent, counts in expected.items():
        part = result["partitions"][intent]
        ids = set(part["case_ids"])
        predecessor = inputs["split"]["partitions"][intent]
        assert part["source_roots"] == predecessor["root_ids"]
        assert part["stress_groups"] == predecessor["stress_groups"]
        assert part["case_ids"] == predecessor["case_ids"]
        assert not ids & seen
        seen |= ids
        actual = part["candidate_counts"]
        assert (
            actual["visible_exact_references"],
            actual["nonvisible_adopted_references"],
            actual["adopted_visible_not_exact"],
            actual["adopted_hold"],
            actual["unreviewed_visible_nonreference_coordinates"],
        ) == counts
        assert actual["total_visible_coordinates"] == sum(
            (counts[0], counts[2], counts[3], counts[4])
        )
        exact = set(part["candidate_selection_eligible_exact_reference_ids"])
        absent = set(part["nonvisible_reference_ids"]["absent"])
        generated_only = set(part["nonvisible_reference_ids"]["generated_only"])
        assert not (exact & absent or exact & generated_only or absent & generated_only)
        assert exact | absent | generated_only == {
            ref["id"] for cid in ids for ref in source[cid]["references"]
        }
        assert set(part["candidate_selection_eligible_not_exact_ids"]) == {
            p["candidate_id"]
            for p in proposals
            if p["assigned_intent"] == intent and p["adopted_decision"] == "not_exact"
        }
        assert set(part["held_candidate_ids"]) == {
            p["candidate_id"]
            for p in proposals
            if p["assigned_intent"] == intent and p["adopted_decision"] == "hold"
        }
        assert not set(part["held_candidate_ids"]) & set(
            part["candidate_selection_eligible_not_exact_ids"]
        )
    held = set(result["held_case_ids"])
    assert len(held) == 16 and not held & seen
    assert seen | held == set(source)
    assert len(result["held_case_reference_ids_excluded"]) == 15
    assert result["held_case_visible_coordinates_excluded"] == 307


def test_readiness_cannot_be_interpreted_as_training_release(result):
    assert result["readiness"]["numeric_source_group_threshold_reached_only"]
    assert result["readiness"]["provisional_stress_group_counts"] == {
        "train": 102,
        "validation": 32,
    }
    assert not result["readiness"]["independent_source_group_threshold_established"]
    assert not result["readiness"]["representative_negative_pool_established"]
    assert result["readiness"]["unreviewed_coordinates_excluded"]
    assert not result["readiness"]["training_readiness_pass"]
    assert result["common_ai_all_source_stress_groups"] == 1
    assert not result["prior_development_cohorts_combined"]
    assert result["prior_bulk_split_preserved"]
    assert not result["source_or_stress_group_reassignment"]
    assert not result["source_independence_established"]
    assert all(
        result[key] is False
        for key in ("training_authorized", "training_executed", "model_invoked", "sealed_data_used")
    )


@pytest.mark.parametrize("key", tuple(split.PINS))
def test_in_memory_mutation_rejected(inputs, key):
    altered = deepcopy(inputs)
    altered[key]["unaudited"] = True
    with pytest.raises(ValueError, match="canonical input differs"):
        split.build_split(altered)


@pytest.mark.parametrize(
    "value", [[True, 0, 1], [1, False, 1], [1, 0, True], [1, 0], [2, 0, 1], [1, -1, 1], [1, 1, 2]]
)
def test_invalid_coordinates_rejected(value):
    with pytest.raises(ValueError, match="coordinate"):
        split._coords(value, ("a",))


def test_reproducibility_immutable_publish_and_retry(result, tmp_path, monkeypatch):
    expected = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    assert split.OUTPUT.read_bytes() == expected
    output = tmp_path / "existing.json"
    output.write_bytes(b"unrelated existing content")
    monkeypatch.setattr(split, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["split"])
    with pytest.raises(FileExistsError):
        split.main()
    assert output.read_bytes() == b"unrelated existing content"
    target = tmp_path / "new.json"
    monkeypatch.setattr(split, "OUTPUT", target)
    with monkeypatch.context() as patch:

        def fail_link(*args, **kwargs):
            raise OSError("injected link failure")

        patch.setattr(io.os, "link", fail_link)
        with pytest.raises(OSError, match="injected link failure"):
            split.main()
    assert not target.exists()
    assert list(tmp_path.iterdir()) == [output]
    split.main()
    assert target.read_bytes() == expected
    monkeypatch.setattr(sys, "argv", ["split", "--check"])
    split.main()
    link = tmp_path / "symlink.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="candidate split differs"):
        split.main()
