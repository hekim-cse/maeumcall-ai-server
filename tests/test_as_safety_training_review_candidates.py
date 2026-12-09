"""Human-pending boundary proposal checks using invented local text only."""

import hashlib

import pytest
from kiwipiepy import Kiwi

from scripts import as_safety_training_review_candidates as review


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _case(message, quotes):
    references = [
        {
            "clause_index": 1,
            "quote": quote,
            "start": message.index(quote),
            "end": message.index(quote) + len(quote),
            "quote_sha256": _hash(quote),
            "source_file": "allowed-source.json",
            "source_id": f"test{index}",
            "source_field": "reference",
            "status": "reference_only",
        }
        for index, quote in enumerate(quotes, 1)
    ]
    return {
        "id": "TR001",
        "category": "source_contrast",
        "message_sha256": _hash(message),
        "user_message": message,
        "references": references,
        "review_status": "unreviewed",
    }


@pytest.fixture(scope="module")
def kiwi():
    return Kiwi()


def test_nearest_same_end_proposals_stay_pending(kiwi):
    message = "어제 기계를 쓰는데 연기가 났어요."
    original = _case(message, ["연기가 났어요"])
    result = review.annotate_case(original, kiwi)
    ref = result["references"][0]
    proposals = ref["boundary_suggestions"]
    assert ref["lattice_membership"] == "visible"
    assert [p["direction"] for p in proposals] == ["extended", "truncated"]
    assert [p["suggestion_id"] for p in proposals] == [
        "TR001-E01-HN01",
        "TR001-E01-HN02",
    ]
    assert [p["quote"] for p in proposals] == ["쓰는데 연기가 났어요", "났어요"]
    assert all(p["end"] == ref["end"] for p in proposals)
    assert all(
        p["review_status"] == "unreviewed" and p["semantic_label"] is None for p in proposals
    )
    assert result["all_events_review_status"] == result["ambiguity_review_status"] == "unreviewed"
    assert result["review_status"] == "unreviewed"
    assert original["references"][0]["status"] == "reference_only"
    assert "boundary_suggestions" not in original["references"][0]


def test_absent_anchor_preserved_and_reported(kiwi):
    message = "어제 기계를 쓰는데 연기가 났어요."
    result = review.annotate_case(_case(message, ["연기"]), kiwi)
    ref = result["references"][0]
    assert ref["quote"] == "연기"
    assert ref["lattice_membership"] == "absent"
    assert ref["boundary_suggestions"] == []
    assert ref["status"] == "reference_only"


def test_excludes_exact_other_reference_and_flags_overlap(kiwi):
    message = "어제 기계를 쓰는데 연기가 났어요."
    result = review.annotate_case(_case(message, ["연기가 났어요", "쓰는데 연기가 났어요"]), kiwi)
    shorter, longer = result["references"]
    assert all(p["quote"] != longer["quote"] for p in shorter["boundary_suggestions"])
    assert all(p["quote"] != shorter["quote"] for p in longer["boundary_suggestions"])
    assert any(
        p["overlapping_reference_ids"] == ["TR001-E02"] for p in shorter["boundary_suggestions"]
    )


@pytest.mark.parametrize(
    "field,value", [("start", -1), ("quote_sha256", "bad"), ("status", "approved")]
)
def test_invalid_reference_rejected(kiwi, field, value):
    case = _case("어제 연기가 났어요.", ["연기가 났어요"])
    case["references"][0][field] = value
    with pytest.raises(ValueError, match="reference"):
        review.annotate_case(case, kiwi)


def test_summary_not_training_or_label_approval(monkeypatch):
    case = _case("어제 연기가 났어요.", ["연기가 났어요"])
    result = review.build_review_candidates(
        {"source_manifest": {"test.json": "hash"}, "cases": [case]}
    )
    summary = result["summary"]
    assert summary["cases"] == summary["references"] == summary["reference_visible"] == 1
    assert (
        summary["suggestions"]
        == summary["suggestion_extended"] + summary["suggestion_truncated"]
        == 2
    )
    assert result["candidate_policy"]["reference_is_approved_boundary"] is False
    assert result["candidate_policy"]["structural_difference_is_approved_negative"] is False
    assert result["candidate_policy"]["training_executed"] is False
    assert result["candidate_policy"]["split_executed"] is False
    monkeypatch.setattr(review.kiwipiepy, "__version__", "0")
    with pytest.raises(ValueError, match="Kiwi"):
        review.build_review_candidates({"source_manifest": {}, "cases": [case]})


def test_hidden_reference_not_promoted_into_visible_candidate_scope(monkeypatch, kiwi):
    from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice

    message = "어제 연기가 났어요."
    ref = "연기가 났어요"
    case = _case(message, [ref])
    start, end = message.index(ref), message.index(ref) + len(ref)
    visible = SourceCandidate("P001", 1, start + 4, end, "났어요", _hash("났어요"))
    hidden = SourceCandidate("P002", 1, start, end, ref, _hash(ref))
    unrelated = SourceCandidate("P003", 1, 0, 2, "어제", _hash("어제"))
    hidden_negative = SourceCandidate("P004", 1, 0, end, message[:end], _hash(message[:end]))
    lattice = SourceLattice(
        _hash(message), (visible, unrelated), (visible, unrelated, hidden, hidden_negative)
    )
    monkeypatch.setattr(review, "build_event_lattice", lambda *_: lattice)
    result = review.annotate_case(case, kiwi)
    reference = result["references"][0]
    assert reference["lattice_membership"] == "generated_only"
    assert result["lattice"]["budget_truncated"]
    assert [p["id"] for p in reference["boundary_suggestions"]] == ["P001"]
    assert reference["status"] == "reference_only"
