"""Preserve selection constraints and explicit-only label semantics across versions."""

import json
from copy import deepcopy

import pytest

from scripts import as_safety_training_split_v2 as split
from scripts.as_safety_training_inventory import load_inventory_adopted


@pytest.fixture(scope="module")
def result():
    return split.build_split(load_inventory_adopted(), split._previous(), split._semantic_audit())


def test_preserves_v1_lexical_and_source_families(result):
    previous = split._previous()
    for name in (
        "normalized_unique_utterances",
        "lexical_near_edges",
        "lexical_groups",
        "source_families",
    ):
        assert result["audit"][name] == previous["audit"][name]
    assert result["historical_split_sha256"] == split.V1_SHA256
    assert result["semantic_audit_sha256"] == split.SEMANTIC_SHA256
    assert result["audit"]["historical_allocation_groups"] == previous["audit"]["allocation_groups"]
    assert (
        result["audit"]["allocation_groups"]
        == split._semantic_audit()["proposed_conservative_allocation_groups"]
    )


def test_explicit_pair_scope_held_and_label_counts(result):
    assert not result["label_scope"]["full_event_inventory_established"]
    assert not result["label_scope"]["unlisted_candidates_are_negative"]
    assert not result["readiness"]["training_readiness_established"]
    assert not result["readiness"]["semantic_independence_proven"]
    assert not result["training_executed"]
    assert not result["sealed_data_used"]
    train, val = result["train"], result["validation"]
    assert set(train["case_ids"]).isdisjoint(val["case_ids"])
    assert len(train["case_ids"]) + len(val["case_ids"]) == 244
    assert set(train["negative_suggestion_ids"]).isdisjoint(train["held_suggestion_ids_excluded"])
    assert set(val["negative_suggestion_ids"]).isdisjoint(val["held_suggestion_ids_excluded"])
    assert train["held_suggestion_ids_excluded"] + val["held_suggestion_ids_excluded"] == [
        split.v1.HELD_ID
    ]
    assert train["counts"]["positives"] + val["counts"]["positives"] == 279
    assert train["quarantined_suggestion_ids_excluded"] + val[
        "quarantined_suggestion_ids_excluded"
    ] == ["TR179-E01-HN01"]
    assert (
        train["counts"]["negatives"]
        + val["counts"]["negatives"]
        + train["counts"]["quarantined_excluded"]
        + val["counts"]["quarantined_excluded"]
        == 474
    )


def test_groups_do_not_cross(result):
    train, val = set(result["train"]["case_ids"]), set(result["validation"]["case_ids"])
    for name in ("lexical_groups", "source_families", "allocation_groups"):
        assert all(
            set(group) <= train or set(group) <= val for group in result["audit"][name].values()
        )


@pytest.mark.parametrize("field", ["all_events_review_status", "ambiguity_review_status"])
def test_false_inventory_claim_rejected(field):
    adopted = deepcopy(load_inventory_adopted())
    adopted["cases"][0][field] = "adopted"
    with pytest.raises(ValueError, match="candidate-only ledger scope differs"):
        split.build_split(adopted, split._previous(), split._semantic_audit())


def test_split_artifact_bytes(result):
    assert (
        split.OUTPUT.read_bytes()
        == (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    )


def test_rejects_tampered_semantic_groups():
    audit = deepcopy(split._semantic_audit())
    audit["proposed_conservative_allocation_groups"].pop(
        next(iter(audit["proposed_conservative_allocation_groups"]))
    )
    with pytest.raises(ValueError, match="semantic allocation constraints differ"):
        split.build_split(load_inventory_adopted(), split._previous(), audit)


def _candidate(adopted, suggestion_id=None):
    return next(
        candidate
        for case in adopted["cases"]
        for ref in case["references"]
        for candidate in ref["boundary_suggestions"]
        if (
            candidate["suggestion_id"] == suggestion_id
            if suggestion_id
            else candidate["review_status"] == "adopted"
        )
    )


@pytest.mark.parametrize("direction", ["unknown", "", None])
@pytest.mark.parametrize("suggestion_id", [None, "TR179-E01-HN01"])
def test_rejects_malformed_candidate_direction(direction, suggestion_id):
    adopted = deepcopy(load_inventory_adopted())
    candidate = _candidate(adopted, suggestion_id)
    candidate["direction"] = direction
    with pytest.raises(ValueError, match="invalid candidate direction"):
        split.build_split(adopted, split._previous(), split._semantic_audit())


def test_rejects_missing_candidate_direction():
    adopted = deepcopy(load_inventory_adopted())
    del _candidate(adopted)["direction"]
    with pytest.raises(ValueError, match="invalid candidate direction"):
        split.build_split(adopted, split._previous(), split._semantic_audit())


def test_rejects_quarantine_reenabled():
    adopted = deepcopy(load_inventory_adopted())
    _candidate(adopted, "TR179-E01-HN01")["training_eligible"] = True
    with pytest.raises(ValueError, match="excluded candidate label differs"):
        split.build_split(adopted, split._previous(), split._semantic_audit())
