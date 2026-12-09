import hashlib
from collections import Counter

import pytest

from experiments.as_safety_v2.quotes import split_clauses
from scripts import as_safety_training_review_sources as sources


def test_extraction_matches_lineage_and_retains_multiple_references():
    extracted = sources.extract_sources()
    cases = extracted["cases"]
    assert len(extracted["source_manifest"]) == 24
    assert len(cases) == len({case["user_message"] for case in cases}) == 244
    assert Counter(case["category"] for case in cases) == {
        "source_contrast": 182,
        "relation_reference": 38,
        "oracle_reference": 24,
    }
    assert sum(len(case["references"]) for case in cases) == 250
    assert [case["id"] for case in cases] == [f"TR{i:03}" for i in range(1, 245)]
    multi = [case for case in cases if len(case["references"]) > 1]
    assert len(multi) == 6
    assert all(len(case["references"]) == 2 for case in multi)
    assert all(case["category"] == "source_contrast" for case in multi)
    assert sources.extract_sources() == extracted


def test_extraction_preserves_reference_only_provenance_and_coordinates():
    extracted = sources.extract_sources()
    provenance = extracted["source_manifest"]
    for case in extracted["cases"]:
        assert case["review_status"] == "unreviewed"
        assert set(case) == {
            "id",
            "category",
            "user_message",
            "message_sha256",
            "references",
            "review_status",
        }
        assert case["message_sha256"] == hashlib.sha256(case["user_message"].encode()).hexdigest()
        clauses = split_clauses(case["user_message"])
        keys = []
        for ref in case["references"]:
            assert ref["status"] == "reference_only"
            assert ref["source_file"] in provenance
            assert ref["source_id"].strip()
            assert ref["quote"] == clauses[ref["clause_index"] - 1][ref["start"] : ref["end"]]
            assert hashlib.sha256(ref["quote"].encode()).hexdigest() == ref["quote_sha256"]
            assert "approve" not in ref and "label" not in ref and "gold" not in ref
            if case["category"] == "oracle_reference":
                assert ref["original_source_file"] in provenance
                assert ref["source_field"] == "hazard_event_mention"
            else:
                assert "original_source_file" not in ref
                assert ref["source_field"] in {"event", "event_reference"}
            keys.append((ref["clause_index"], ref["start"], ref["end"]))
        assert keys == sorted(set(keys))


def test_allowlist_rejects_unapproved_file_before_read(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "DATA", tmp_path)
    with pytest.raises(ValueError, match="outside explicit development allowlist"):
        sources._read_source("unknown")


def test_tampered_source_hash_rejected(monkeypatch, tmp_path):
    name = next(iter(sources.CONTRAST_SOURCES))
    target = tmp_path / f"as-safety-{name}-reviewed.v1.json"
    target.write_text('{"cases": []}', encoding="utf-8")
    monkeypatch.setattr(sources, "DATA", tmp_path)
    with pytest.raises(ValueError, match="review source hash mismatch"):
        sources._read_source(name)


@pytest.mark.parametrize(
    ("message", "quote"),
    [
        ("문장에 없습니다.", "없는 구절"),
        ("같은 구절입니다. 같은 구절입니다.", "같은 구절"),
    ],
)
def test_oracle_rejects_missing_or_ambiguous_clauses(message, quote):
    with pytest.raises(ValueError, match="not uniquely located"):
        sources._oracle_span(message, quote)


def test_oracle_rejects_blank_quote_in_single_clause():
    from experiments.as_safety_v2.json_contract import ValidationError

    with pytest.raises(ValidationError, match="quote_blank"):
        sources._oracle_span("앞 뒤.", " ")
