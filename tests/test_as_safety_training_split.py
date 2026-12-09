"""Regression checks for the exposed TR train/validation split."""

import json
from copy import deepcopy

import pytest

from scripts import as_safety_training_split as split
from scripts.as_safety_training_adoption import load_adopted


def _case(cid, text, family, category="source_contrast"):
    return {
        "id": cid,
        "user_message": text,
        "category": category,
        "references": [{"source_file": family, "original_source_file": family}],
    }


def test_normalization_and_case_family_union():
    assert split.normalize("가  나\t다") == "가나다"
    cases = [
        _case("A", "가 나 다 라", "a"),
        _case("B", "가나다라", "b"),
        _case("C", "오육칠팔", "b"),
        _case("D", "하나둘셋", "c"),
        _case("E", "서울부산", "d", "oracle_reference"),
        _case("F", "기차버스", "e", "oracle_reference"),
    ]
    audit = split.audit_groups(cases)
    assert audit["normalized_exact_duplicates"] == [["A", "B"]]
    assert audit["normalized_duplicate_case_count"] == 1
    assert audit["allocation_groups"] == {
        "A": ["A", "B", "C"],
        "D": ["D"],
        "E": ["E", "F"],
    }
    assert audit["source_families"][split.ORACLE_FAMILY] == ["E", "F"]
    assert audit == split.audit_groups(cases[::-1])


def test_transitive_edges_do_not_split():
    assert split.groups_for(["A", "B", "C", "D"], [("B", "C"), ("A", "B")]) == {
        "A": ("A", "B", "C"),
        "D": ("D",),
    }


def test_validation_uses_size_then_category_and_stable_tie():
    groups = {"A": ["a"], "B": ["b"], "C": ["c", "d", "e"]}
    assert split.select_validation(groups, {"a": "x", "b": "y", "c": "y", "d": "y", "e": "y"}) == (
        1,
        ("B",),
    )
    assert split.select_validation(groups, dict.fromkeys("abcde", "x")) == (1, ("A",))
    with pytest.raises(ValueError, match="disjoint split impossible"):
        split.select_validation({"A": ["a", "b"]}, {"a": "x", "b": "x"})


@pytest.fixture(scope="module")
def result():
    return split.build_split(load_adopted())


def test_frozen_split_counts_and_absent_category(result):
    audit = result["audit"]
    assert audit["normalized_unique_utterances"] == 244
    assert audit["normalized_exact_duplicates"] == []
    assert len(audit["lexical_near_edges"]) == 116
    assert len(audit["lexical_groups"]) == 151
    assert len(audit["allocation_groups"]) == 9
    assert result["train"]["counts"] == {
        "utterances": 195,
        "lexical_groups": 118,
        "allocation_groups": 5,
        "source_families": 18,
        "positives": 200,
        "negatives": 381,
        "extended_negatives": 181,
        "truncated_negatives": 200,
        "held_excluded": 1,
        "category_utterances": {
            "oracle_reference": 24,
            "relation_reference": 12,
            "source_contrast": 159,
        },
    }
    assert result["validation"]["counts"] == {
        "utterances": 49,
        "lexical_groups": 33,
        "allocation_groups": 4,
        "source_families": 4,
        "positives": 50,
        "negatives": 93,
        "extended_negatives": 43,
        "truncated_negatives": 50,
        "held_excluded": 0,
        "category_utterances": {"relation_reference": 26, "source_contrast": 23},
    }
    assert result["readiness"]["validation_missing_source_categories"] == ["oracle_reference"]
    assert not result["readiness"]["training_readiness_established"]
    assert not result["readiness"]["full_event_inventory_established"]
    assert result["label_scope"]["known_additional_event_review_case_ids"] == ["TR108", "TR123"]


def test_group_disjoint_and_held_excluded(result):
    train, val = result["train"], result["validation"]
    ids = set(train["case_ids"])
    others = set(val["case_ids"])
    assert not ids & others
    assert ids | others == {f"TR{i:03}" for i in range(1, 245)}
    assert not set(train["positive_reference_ids"]) & set(val["positive_reference_ids"])
    assert not set(train["negative_suggestion_ids"]) & set(val["negative_suggestion_ids"])
    assert split.HELD_ID not in train["negative_suggestion_ids"] + val["negative_suggestion_ids"]
    assert train["held_suggestion_ids_excluded"] == [split.HELD_ID]
    assert not train["full_event_inventory_established"]
    assert not val["full_event_inventory_established"]
    assert not train["unlisted_candidates_are_negative"]
    assert not val["unlisted_candidates_are_negative"]
    assert sorted(
        train["known_additional_event_review_case_ids"]
        + val["known_additional_event_review_case_ids"]
    ) == ["TR108", "TR123"]
    for group_type in ("lexical_groups", "source_families", "allocation_groups"):
        for group in result["audit"][group_type].values():
            assert set(group) <= ids or set(group) <= others


def test_historical_exposed_es_not_assigned(result):
    audit = result["audit"]["excluded_exposed_es_comparison"]
    assert audit["comparison_count"] == 4880
    assert audit["normalized_exact_matches"] == []
    assert audit["lexical_near_edges"] == [
        {
            "case_id": "TR172",
            "exposed_es_id": "ES01",
            "intersection": 17,
            "union": 55,
            "jaccard": 0.30909091,
        }
    ]
    assert not audit["historical_es_is_assigned"]


@pytest.mark.parametrize(
    "failure", ["duplicate", "held_approval", "bad_label", "false_exhaustiveness"]
)
def test_invalid_adoption_not_silently_split(failure):
    adopted = deepcopy(load_adopted())
    cases = adopted["cases"]
    if failure == "duplicate":
        cases[1]["user_message"] = cases[0]["user_message"]
        message = "normalized exact duplicate requires reconciliation"
    elif failure == "held_approval":
        next(
            suggestion
            for case in cases
            for reference in case["references"]
            for suggestion in reference["boundary_suggestions"]
            if suggestion["suggestion_id"] == split.HELD_ID
        )["semantic_label"] = "not_exact"
        message = "held candidate received label"
    elif failure == "false_exhaustiveness":
        cases[0]["all_events_review_status"] = "adopted"
        message = "full event inventory was not established"
    else:
        cases[0]["references"][0]["semantic_label"] = "not_exact"
        message = "unapproved positive"
    with pytest.raises(ValueError, match=message):
        split.build_split(adopted)


def test_committed_split_matches_recomputed_bytes(result):
    expected = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    assert split.OUTPUT.read_bytes() == expected
