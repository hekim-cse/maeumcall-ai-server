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


def test_audit_order_is_stable_for_reversed_source_map():
    draft, snapshot, sources = audit.load_inputs()
    reversed_sources = dict(reversed(list(sources.items())))
    normal = audit.audit(draft, snapshot, sources)
    reordered = audit.audit(draft, snapshot, reversed_sources)
    assert json.dumps(normal, ensure_ascii=False) == json.dumps(reordered, ensure_ascii=False)


def test_rejects_missing_source_dataset():
    draft, snapshot, sources = audit.load_inputs()
    del sources["ND"]
    with pytest.raises(ValueError, match="source datasets differ"):
        audit.audit(draft, snapshot, sources)


def test_rejects_invalid_candidate_decision():
    draft, snapshot, sources = audit.load_inputs()
    draft["cases"][0]["candidates"][0]["proposed_decision"] = "exact"
    with pytest.raises(ValueError, match="unexpected proposal decision"):
        audit.audit(draft, snapshot, sources)


def test_rejects_unrecognized_candidate_field():
    draft, snapshot, sources = audit.load_inputs()
    draft["cases"][0]["candidates"][0]["unexpected_field"] = True
    with pytest.raises(ValueError, match="direct-call pinned input"):
        audit.audit(draft, snapshot, sources)


def test_rejects_whitespace_only_quote():
    draft, snapshot, sources = audit.load_inputs()
    row = draft["cases"][0]["candidates"][0]
    row["quote"] = " " * len(row["quote"])
    row["quote_sha256"] = audit.sha(row["quote"].encode())
    with pytest.raises(ValueError, match="source anchor differs"):
        audit.audit(draft, snapshot, sources)


def test_failed_publication_emits_no_success_and_retry_matches(tmp_path, monkeypatch, capsys):
    expected = audit.OUTPUT.read_bytes()
    target = tmp_path / "new_audit.json"
    publish = audit.publish_bytes
    calls = 0

    def fail_once(path, data):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated publication failure")
        return publish(path, data)

    monkeypatch.setattr(audit, "OUTPUT", target)
    monkeypatch.setattr(audit, "publish_bytes", fail_once)
    monkeypatch.setattr("sys.argv", ["semantic_audit"])
    with pytest.raises(OSError, match="simulated publication failure"):
        audit.main()
    assert not target.exists()
    assert capsys.readouterr().out == ""
    audit.main()
    assert target.read_bytes() == expected
    assert capsys.readouterr().out.strip() == audit.sha(expected)
