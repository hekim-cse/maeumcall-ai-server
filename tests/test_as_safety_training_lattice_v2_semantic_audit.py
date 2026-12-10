import json

import pytest

from scripts import as_safety_training_lattice_v2_semantic_audit as audit


def _draft_row(draft, rid):
    return next(
        row for case in draft["cases"] for row in case["candidates"] if row["review_id"] == rid
    )


def test_replay_label_audit_and_orthographic_aliases():
    report = json.loads(json.dumps(audit.audit(*audit.load_inputs())))
    assert report == json.loads(audit.OUTPUT.read_text())
    assert report["counts"] == {
        "hold": 69,
        "not_exact": 235,
        "overlap_prior_held": 47,
        "overlap_prior_quarantine": 0,
        "overlap_prior_reviewed": 168,
        "overlap_reference": 55,
        "overlap_unresolved_inventory": 8,
        "total": 304,
    }
    assert report["new_exact_coordinate_collision_with_prior_reviewed_label"] == 0
    aliases = report["punctuation_aliases"]
    assert len(aliases) == 136
    assert sum(x["user_accepted_decision"] == "not_exact" for x in aliases) == 106
    assert report["punctuation_aliases_to_prior_approved_negative_count"] == 21
    assert report["punctuation_aliases_to_prior_held_count"] == 3
    assert len(report["approved_negative_aliases_to_prior_approved_negative"]) == 20
    assert report["prior_approved_negative_alias_conservatively_held"] == ["AV03-LV2-P022"]
    assert report["semantic_equivalence_or_independence_established"] is False
    lex = report["exposed_utterance_lexical_audit"]
    assert lex["comparison_count"] == 44850
    assert lex["exact_normalized_pairs"] == []
    assert len(lex["lexical_near_edges"]) == 116
    assert lex["lexical_component_count"] == 207
    assert lex["acq_train_validation_lexical_audit"] == {
        "comparisons": 128,
        "exact_pairs": 0,
        "near_edges": 0,
    }


def test_rejects_new_negative_overlapping_existing_positive():
    draft, snapshot, sources = audit.load_inputs()
    _draft_row(draft, "TR025-LV2-P033")["proposed_decision"] = "not_exact"
    with pytest.raises(ValueError, match="overlaps unresolved or positive"):
        audit.audit(draft, snapshot, sources)


def test_rejects_new_negative_overlapping_prior_inventory_hold():
    draft, snapshot, sources = audit.load_inputs()
    _draft_row(draft, "TR174-LV2-P019")["proposed_decision"] = "not_exact"
    with pytest.raises(ValueError, match="overlaps unresolved or positive"):
        audit.audit(draft, snapshot, sources)


def test_rejects_duplicate_draft_candidate():
    draft, snapshot, sources = audit.load_inputs()
    rows = draft["cases"][0]["candidates"]
    rows.append(rows[0])
    with pytest.raises(ValueError, match="duplicate source ID"):
        audit.audit(draft, snapshot, sources)


def test_rejects_symlink_before_pinned_read(tmp_path):
    link = tmp_path / "ledger.json"
    link.symlink_to(tmp_path / "missing.json")
    with pytest.raises(ValueError, match="symlink"):
        audit._read(link, audit.DRAFT_SHA256)


def test_direct_call_cannot_claim_original_draft_hash_after_reason_change():
    draft, snapshot, sources = audit.load_inputs()
    draft["cases"][0]["candidates"][0]["reason"] = "changed direct-call rationale"
    with pytest.raises(ValueError, match="direct-call pinned input"):
        audit.audit(draft, snapshot, sources)


def test_direct_call_cannot_claim_original_ledger_hash_after_label_change():
    draft, snapshot, sources = audit.load_inputs()
    sources["TR"][0]["references"][0]["semantic_label"] = "not_exact"
    with pytest.raises(ValueError, match="direct-call pinned input"):
        audit.audit(draft, snapshot, sources)
