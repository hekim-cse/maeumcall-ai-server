"""Offline checks; no model/runtime and no sealed examples."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import audit_as_safety_span_training_readiness as audit


def candidate(clause_index, start, end):
    return SimpleNamespace(clause_index=clause_index, start=start, end=end)


def test_same_end_structural_opportunity_not_every_nonexact():
    row = audit.summarize_case(
        "ES01",
        [(1, 2, 5), (1, 7, 10)],
        (
            [candidate(1, 1, 5), candidate(1, 2, 5), candidate(1, 3, 5)],
            [candidate(1, 6, 10), candidate(1, 7, 10), candidate(1, 8, 10)],
            [candidate(1, 1, 4)],
        ),
    )
    assert row["candidate_count"] == 7
    assert row["gold_count"] == row["included_gold_count"] == 2
    assert row["nonexact_count"] == 5
    assert row["positive_group_count"] == row["positive_pair_group_count"] == 2
    assert row["same_end_pair_count"] == row["same_end_unique_nonexact_count"] == 4
    assert row["extended_pair_count"] == row["truncated_pair_count"] == 2
    assert row["gold_absent_group_count"] == row["gold_absent_candidate_count"] == 1


def test_overlap_another_gold_and_missing_anchor():
    row = audit.summarize_case(
        "ES01",
        [(1, 1, 3), (1, 4, 8), (2, 1, 3)],
        ([candidate(1, 1, 8), candidate(1, 4, 8), candidate(2, 1, 8)],),
    )
    assert row["gold_count"] == 3 and row["included_gold_count"] == 1
    assert row["nonexact_count"] == 2 and row["same_end_pair_count"] == 1
    assert row["cross_gold_overlap_pair_count"] == 1


def test_multiple_positives_same_end_do_not_label_either_negative():
    row = audit.summarize_case(
        "ES01",
        [(1, 2, 5), (1, 3, 5)],
        ([candidate(1, 1, 5), candidate(1, 2, 5), candidate(1, 3, 5)],),
    )
    assert row["positive_group_count"] == 1
    assert row["same_end_pair_count"] == 2
    assert row["same_end_unique_nonexact_count"] == 1


@pytest.mark.parametrize(
    "gold,groups",
    [
        ([(1, 1, 5), (1, 1, 5)], ([candidate(1, 1, 5)],)),
        ([(1, 1, 5)], ([],)),
        ([(1, 1, 5)], ([candidate(1, 1, 5), candidate(1, 1, 5)],)),
        ([(1, 1, 5)], ([candidate(1, 1, 5)], [candidate(1, 1, 5)])),
    ],
)
def test_duplicate_or_empty_groups_rejected(gold, groups):
    with pytest.raises(ValueError):
        audit.summarize_case("ES01", gold, groups)


def test_raw_es_aggregate_and_no_semantic_label_claim():
    result = audit.audit_training_readiness()
    raw = result["raw_lattice"]
    assert result["fixed_scope"] is None
    assert raw["utterance_count"] == 20
    assert raw["generated_candidate_count"] == raw["candidate_count"] == 689
    assert raw["gold_count"] == raw["included_gold_count"] == 22
    assert raw["nonexact_count"] == 667
    assert raw["same_end_unique_nonexact_count"] == raw["same_end_pair_count"] == 173
    assert raw["extended_pair_count"] == 101 and raw["truncated_pair_count"] == 72
    assert raw["cross_gold_overlap_pair_count"] == 12
    assert raw["gold_missing_utterance_ids"] == []
    assert not result["policy"]["structural_nonmatch_is_semantic_rejection"]
    assert not result["policy"]["sealed_data_used"]
    assert not result["policy"]["training_executed"]


def test_partial_evidence_directories_rejected():
    with pytest.raises(ValueError, match="all three"):
        audit.audit_training_readiness(Path("gate"), Path("staged"))
