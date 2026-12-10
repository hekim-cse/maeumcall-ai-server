"""Provisional bulk assignment audit regression, no model tests."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_public_recall_bulk_split as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(inputs)


def test_exact_root_case_and_hold_partitions(result, inputs):
    roots = {row["root_id"]: row for row in inputs["adopted"]["roots"]}
    cases = {row["id"]: row for row in inputs["adopted"]["cases"]}
    held = set(inputs["semantic_review"]["additional_draft_root_holds"])
    assert len(roots) == 153 and len(cases) == 306 and len(held) == 8
    all_assigned_roots, all_assigned_cases, all_refs = set(), set(), set()
    for intent, expected in (("train", (111, 222, 102)), ("validation", (34, 68, 32))):
        part = result["partitions"][intent]
        ids = {rid for rid, record in roots.items() if record["assigned_intent"] == intent} - held
        cids = {cid for cid, c in cases.items() if c["root_id"] in ids}
        assert set(part["root_ids"]) == ids
        assert set(part["case_ids"]) == cids
        assert set(part["event_reference_ids_not_candidate_selection_eligible"]) == {
            ref["id"] for cid in cids for ref in cases[cid]["references"]
        }
        groups = part["stress_groups"]
        assert {rid for group in groups for rid in group} == ids
        assert sum(len(group) for group in groups) == len(ids)
        assert (len(ids), len(cids), len(groups)) == expected
        assert not all_assigned_roots & ids
        assert not all_assigned_cases & cids
        assert not all_refs & set(part["event_reference_ids_not_candidate_selection_eligible"])
        all_assigned_roots |= ids
        all_assigned_cases |= cids
        all_refs.update(part["event_reference_ids_not_candidate_selection_eligible"])
        assert part["counts"]["candidate_selection_eligible_references"] == 0
        assert part["counts"]["approved_negative_candidates"] == 0
    assert set(result["held"]["root_ids"]) == held
    assert set(result["held"]["case_ids"]) == {
        cid for cid, c in cases.items() if c["root_id"] in held
    }
    assert all_assigned_roots | held == set(roots)
    assert not all_assigned_cases & set(result["held"]["case_ids"])
    assert all_assigned_cases | set(result["held"]["case_ids"]) == set(cases)
    assert len(result["pre_authoring_bulk_held_source_group_ids"]) == 44
    assert len(result["supplement_pre_authoring_holds"]) == 7


def test_readiness_not_training_pass(result):
    readiness = result["readiness"]
    assert readiness["numeric_group_threshold_reached_only"]
    assert not readiness["independent_group_threshold_established"]
    assert not readiness["positive_candidate_visibility_evaluated"]
    assert not readiness["training_readiness_pass"]
    assert result["common_ai_provenance"] and result["all_common_ai_stress_group_count"] == 1
    assert len(result["common_ai_stress_group_membership"]) == 145
    assert not result["source_independence_established"]
    assert not result["independent_validation_established"]
    assert not result["training_authorized"]
    assert not result["training_executed"]
    assert not result["model_invoked"]
    assert not result["sealed_data_used"]


@pytest.mark.parametrize("key", ["semantic_review", "adopted", "train_b", "supplement_roots"])
def test_canonical_input_mutation_fails(inputs, key):
    mutated = deepcopy(inputs)
    mutated[key]["unreviewed_extra"] = True
    with pytest.raises(ValueError, match="canonical input differs"):
        split.build_split(mutated)


def test_group_components_and_crossing_rejected():
    roots = {
        "x": {"assigned_intent": "train"},
        "y": {"assigned_intent": "train"},
        "z": {"assigned_intent": "validation"},
        "h": {"assigned_intent": "train"},
    }
    assert split._stress_groups(roots, {"h"}, [{"root_ids": ["x", "y", "h"]}]) == [
        ["x", "y"],
        ["z"],
    ]
    with pytest.raises(ValueError, match="crosses"):
        split._stress_groups(roots, set(), [{"root_ids": ["y", "z"]}])
    with pytest.raises(ValueError, match="unknown"):
        split._stress_groups(roots, set(), [{"root_ids": ["x", "absent"]}])


def test_replay_and_no_overwrite(result, tmp_path, monkeypatch):
    expected = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    assert split.OUTPUT.read_bytes() == expected
    output = tmp_path / "artifact.json"
    monkeypatch.setattr(split, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["split"])
    split.main()
    assert output.read_bytes() == expected
    output.write_bytes(b"preserve-existing-data")
    with pytest.raises(FileExistsError):
        split.main()
    assert output.read_bytes() == b"preserve-existing-data"
    output.write_bytes(expected)
    monkeypatch.setattr(sys, "argv", ["split", "--check"])
    split.main()
    link = tmp_path / "link.json"
    link.symlink_to(output)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="artifact differs"):
        split.main()


def test_failed_publication_can_retry(result, tmp_path, monkeypatch):
    output = tmp_path / "artifact.json"
    monkeypatch.setattr(split, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["split"])
    expected = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    from scripts import as_safety_training_artifact_io as io

    with monkeypatch.context() as patch:

        def fail_link(*args, **kwargs):
            raise OSError("injected link failure")

        patch.setattr(io.os, "link", fail_link)
        with pytest.raises(OSError, match="injected link failure"):
            split.main()
    assert not output.exists()
    assert list(tmp_path.iterdir()) == []
    split.main()
    assert output.read_bytes() == expected
