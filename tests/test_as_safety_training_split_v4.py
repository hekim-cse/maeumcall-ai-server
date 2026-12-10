"""Review successor must retain grouping and exclude unresolved ND spans."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_split_v4 as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(*inputs)


def test_groups_and_partitions_preserved(inputs, result):
    previous = inputs[0]
    assert result["audit"] == previous["audit"]
    assert not result["readiness"]["training_ready"]
    assert not result["readiness"]["training_authorized"]
    assert not result["readiness"]["semantic_independence_proven"]
    assert not result["sealed_data_used"]
    assert not result["training_executed"]
    for name in ("diagnostic_allocation", "shared_nd_batch_sensitivity"):
        old, new = previous[name], result[name]
        assert not new["usable_for_training_or_validation"]
        for partition in ("train", "validation"):
            for field in (
                "case_ids",
                "allocation_group_ids",
                "positive_reference_ids",
                "held_suggestion_ids_excluded",
                "quarantined_suggestion_ids_excluded",
                "absent_nd_reference_ids_excluded",
                "no_anchor_control_ids",
            ):
                assert old[partition][field] == new[partition][field]


def test_only_approved_proposals_eligible(inputs, result):
    nd = inputs[-1]
    approved = {
        p["proposal_id"]
        for c in nd["cases"]
        for p in c["candidate_review_proposals"]
        if p["review_status"] == "adopted"
    }
    held = {
        p["proposal_id"]
        for c in nd["cases"]
        for p in c["candidate_review_proposals"]
        if p["review_status"] == "held"
    }
    assert len(approved) == 98
    assert len(held) == 29
    assert "ND17-NP01" in held
    for name in ("diagnostic_allocation", "shared_nd_batch_sensitivity"):
        train, val = result[name]["train"], result[name]["validation"]
        previous = inputs[0][name]
        for partition_name, partition in (("train", train), ("validation", val)):
            old = previous[partition_name]
            expected_approved = {
                p["proposal_id"]
                for case in nd["cases"]
                if case["id"] in old["case_ids"]
                for p in case["candidate_review_proposals"]
                if p["review_status"] == "adopted"
            }
            expected_held = {
                p["proposal_id"]
                for case in nd["cases"]
                if case["id"] in old["case_ids"]
                for p in case["candidate_review_proposals"]
                if p["review_status"] == "held"
            }
            assert set(partition["nd_approved_negative_proposal_ids"]) == expected_approved
            assert set(partition["held_nd_proposal_ids_excluded"]) == expected_held
            assert (
                set(partition["negative_suggestion_ids"])
                == set(old["negative_suggestion_ids"]) | expected_approved
            )
            assert expected_approved | expected_held == set(old["pending_nd_proposal_ids_excluded"])
        negatives = set(train["negative_suggestion_ids"] + val["negative_suggestion_ids"])
        assert len(negatives) == 571
        assert approved == {pid for pid in negatives if pid.startswith("ND")}
        assert held.isdisjoint(negatives)
        assert (
            set(train["held_nd_proposal_ids_excluded"] + val["held_nd_proposal_ids_excluded"])
            == held
        )
        assert (
            not train["pending_nd_proposal_ids_excluded"]
            and not val["pending_nd_proposal_ids_excluded"]
        )
        assert (
            train["counts"]["nd_approved_negatives"] + val["counts"]["nd_approved_negatives"] == 98
        )
        assert train["counts"]["nd_held_excluded"] + val["counts"]["nd_held_excluded"] == 29
        positives = set(train["positive_reference_ids"] + val["positive_reference_ids"])
        assert len(positives) == 305
        assert held.isdisjoint(positives)
        assert {"ND17-E01", "TR170-E02-HN01", "TR179-E01-HN01"}.isdisjoint(positives | negatives)


@pytest.mark.parametrize(
    "failure",
    [
        "held_reenabled",
        "anchor_promoted",
        "geometry",
        "count",
        "unknown_status",
        "unknown_field",
        "blank_reason",
    ],
)
def test_invalid_successor_rejected(inputs, failure):
    previous, old, new = deepcopy(inputs)
    case = next(c for c in new["cases"] if c["id"] == "ND17")
    proposal = next(
        p for p in case["candidate_review_proposals"] if p["proposal_id"] == "ND17-NP01"
    )
    if failure == "held_reenabled":
        proposal["training_eligible"] = True
        error = "invalid reviewed ND candidate"
    elif failure == "anchor_promoted":
        case["references"][0]["training_eligible"] = True
        error = "ND anchor or utterance changed"
    elif failure == "geometry":
        proposal["start"] += 1
        error = "ND proposal geometry or provenance changed"
    elif failure == "unknown_status":
        proposal["review_status"] = "unknown"
        error = "invalid reviewed ND candidate"
    elif failure == "unknown_field":
        proposal["unregistered_field"] = None
        error = "ND proposal geometry or provenance changed"
    elif failure == "blank_reason":
        proposal["decision_review_reason"] = "   "
        error = "invalid reviewed ND candidate"
    else:
        proposal.update(
            review_status="adopted",
            semantic_label="not_exact",
            training_eligible=True,
            decision_review_decision="not_exact",
            decision_review_reason=None,
        )
        error = "ND17 absent anchor or alternate hold differs"
    with pytest.raises(ValueError, match=error):
        split.build_split(previous, old, new)


def test_artifact_reproducible(result):
    assert (
        split.OUTPUT.read_bytes()
        == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    )


def test_equal_count_decision_swap_cannot_promote_a_held_candidate(inputs):
    previous, old, new = deepcopy(inputs)
    proposals = {
        p["proposal_id"]: p for case in new["cases"] for p in case["candidate_review_proposals"]
    }
    fields = (
        "review_status",
        "semantic_label",
        "training_eligible",
        "decision_review_decision",
        "decision_review_reason",
    )
    approved = proposals["ND01-NP01"]
    held = proposals["ND01-NP02"]
    assert approved["semantic_label"] == "not_exact"
    assert held["review_status"] == "held"
    approved_values = {field: approved[field] for field in fields}
    approved.update({field: held[field] for field in fields})
    held.update(approved_values)
    with pytest.raises(ValueError, match="canonical pinned input differs: ND v2 ledger"):
        split.build_split(previous, old, new)


def test_forged_predecessor_readiness_rejected(inputs):
    previous, old, new = deepcopy(inputs)
    previous["readiness"]["training_ready"] = True
    previous["readiness"]["training_authorized"] = True
    previous["training_executed"] = True
    with pytest.raises(ValueError, match="canonical pinned input differs: v3 split"):
        split.build_split(previous, old, new)


def test_check_output_rejects_symlink(tmp_path, monkeypatch):
    target = tmp_path / "target.json"
    target.write_bytes(split.OUTPUT.read_bytes())
    monkeypatch.setattr(sys, "argv", ["split-v4", "--check"])
    monkeypatch.setattr(split, "OUTPUT", target)
    split.main()
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="v4 provisional split differs"):
        split.main()
