"""Fail closed around unapproved ND pairs and preserve diagnostic-only scope."""

import json
import sys
from copy import deepcopy

import pytest

from scripts import as_safety_training_split_v3 as split


@pytest.fixture(scope="module")
def inputs():
    return split.load_inputs()


@pytest.fixture(scope="module")
def result(inputs):
    return split.build_split(*inputs)


def test_diagnostic_groups_and_batch_sensitivity(result):
    assert sorted(map(len, result["audit"]["allocation_groups"].values())) == [1, 2, 2, 2, 8, 261]
    assert sorted(map(len, result["audit"]["shared_nd_batch_sensitivity_groups"].values())) == [
        8,
        268,
    ]
    for key, group_key, counts in (
        ("diagnostic_allocation", "allocation_groups", (261, 15)),
        ("shared_nd_batch_sensitivity", "shared_nd_batch_sensitivity_groups", (268, 8)),
    ):
        allocation = result[key]
        train, val = allocation["train"], allocation["validation"]
        train_ids, val_ids = set(train["case_ids"]), set(val["case_ids"])
        assert train_ids.isdisjoint(val_ids)
        assert train_ids | val_ids == split.TR_IDS | split.ND_IDS
        assert (len(train_ids), len(val_ids)) == counts
        assert not allocation["usable_for_training_or_validation"]
        assert allocation["validation_target_utterances"] == 55
        assert allocation["validation_target_shortfall_utterances"] == 55 - counts[1]
        assert all(
            set(group) <= train_ids or set(group) <= val_ids
            for group in result["audit"][group_key].values()
        )


def test_pending_proposals_never_become_negatives(result, inputs):
    nd = inputs[1]
    pending = {p["proposal_id"] for c in nd["cases"] for p in c["candidate_review_proposals"]}
    none = {c["id"] for c in nd["cases"] if c["risk_mention_status"] == "none"}
    for allocation_name in ("diagnostic_allocation", "shared_nd_batch_sensitivity"):
        allocation = result[allocation_name]
        train, val = allocation["train"], allocation["validation"]
        assert (
            set(train["pending_nd_proposal_ids_excluded"] + val["pending_nd_proposal_ids_excluded"])
            == pending
        )
        positives = train["positive_reference_ids"] + val["positive_reference_ids"]
        negatives = train["negative_suggestion_ids"] + val["negative_suggestion_ids"]
        assert len(positives) == 305
        assert len(negatives) == 473
        assert set(positives).isdisjoint(negatives)
        assert pending.isdisjoint(positives + negatives)
        assert not any(x.startswith("ND") for x in negatives)
        assert set(train["no_anchor_control_ids"] + val["no_anchor_control_ids"]) == none
        assert train["absent_nd_reference_ids_excluded"] + val[
            "absent_nd_reference_ids_excluded"
        ] == ["ND17-E01"]
        assert "ND17-E01" not in positives
        assert train["held_suggestion_ids_excluded"] + val["held_suggestion_ids_excluded"] == [
            "TR170-E02-HN01"
        ]
        assert train["quarantined_suggestion_ids_excluded"] + val[
            "quarantined_suggestion_ids_excluded"
        ] == ["TR179-E01-HN01"]


@pytest.mark.parametrize(
    "failure", ["pending_label", "pending_eligibility", "absent_eligibility", "inventory"]
)
def test_invalid_nd_adoption_fails_closed(inputs, failure):
    tr, nd, previous, semantic = deepcopy(inputs)
    proposal = next(p for c in nd["cases"] for p in c["candidate_review_proposals"])
    if failure == "pending_label":
        proposal["semantic_label"] = "not_exact"
        error = "ND candidate is not yet reviewed"
    elif failure == "pending_eligibility":
        proposal["training_eligible"] = True
        error = "ND candidate is not yet reviewed"
    elif failure == "absent_eligibility":
        ref = next(
            r for c in nd["cases"] for r in c["references"] if r["reference_id"] == "ND17-E01"
        )
        ref["training_eligible"] = True
        error = "ND anchor eligibility differs"
    else:
        nd["cases"][0]["complete_event_inventory_established"] = True
        error = "unreviewed ND case"
    with pytest.raises(ValueError, match=error):
        split.build_split(tr, nd, previous, semantic)


def test_infeasible_single_group_no_allocation():
    assert split._allocate({"group": ["a", "b"]}, {}, {"a": "x", "b": "y"})["train"] is None


def test_tampered_semantic_groups_rejected(inputs):
    tr, nd, previous, semantic = deepcopy(inputs)
    semantic["allocation_groups"].pop(next(iter(semantic["allocation_groups"])))
    with pytest.raises(ValueError, match="semantic allocation groups differ"):
        split.build_split(tr, nd, previous, semantic)


def test_artifact_and_readiness(result):
    assert (
        split.OUTPUT.read_bytes()
        == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    )
    assert not result["readiness"]["training_ready"]
    assert not result["readiness"]["independent_test_prepared"]
    assert not result["readiness"]["semantic_independence_proven"]
    assert not result["training_executed"]
    assert not result["sealed_data_used"]


@pytest.mark.parametrize(
    "failure, error",
    [
        ("message_hash", "canonical pinned input differs: ND ledger"),
        ("unknown_status", "ND candidate is not yet reviewed"),
        ("unknown_field", "canonical pinned input differs: ND ledger"),
        ("blank_message", "empty normalized utterance"),
    ],
)
def test_structurally_valid_direct_input_substitution_rejected(inputs, failure, error):
    tr, nd, previous, semantic = deepcopy(inputs)
    case = nd["cases"][0]
    if failure == "message_hash":
        case["message_sha256"] = "invalid"
    elif failure == "unknown_status":
        case["candidate_review_proposals"][0]["review_status"] = "unknown"
    elif failure == "unknown_field":
        case["unexpected_field"] = "invalid"
    else:
        case["user_message"] = "   "
    with pytest.raises(ValueError, match=error):
        split.build_split(tr, nd, previous, semantic)


def test_accepts_actual_python_audit_result(inputs, result):
    tr, nd, previous, _ = inputs
    audit = split.nd_semantic.audit()
    assert isinstance(audit["allocation_groups"]["ND07"], tuple)
    direct = split.build_split(tr, nd, previous, audit)
    assert json.dumps(direct, ensure_ascii=False, indent=2) == json.dumps(
        result, ensure_ascii=False, indent=2
    )


@pytest.mark.parametrize("existing_target", [True, False])
def test_pinned_input_rejects_link_before_opening(tmp_path, existing_target):
    target = tmp_path / "target"
    raw = b"{}"
    if existing_target:
        target.write_bytes(raw)
        assert split._pinned(target, split._sha(raw)) == {}
    link = tmp_path / "linked"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        split._pinned(link, split._sha(raw))


def test_check_output_rejects_symlink(tmp_path, monkeypatch):
    # Identical ordinary files are still accepted; links are not.
    target = tmp_path / "target.json"
    target.write_bytes(split.OUTPUT.read_bytes())
    monkeypatch.setattr(sys, "argv", ["split-v3", "--check"])
    monkeypatch.setattr(split, "OUTPUT", target)
    split.main()
    link = tmp_path / "linked.json"
    link.symlink_to(target)
    monkeypatch.setattr(split, "OUTPUT", link)
    with pytest.raises(ValueError, match="provisional split differs"):
        split.main()
