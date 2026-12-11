"""Adopted scope-cohort anchoring, provenance, and corruption regressions."""

from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2 import negation_scope_cohort as subject
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture(scope="module")
def review():
    return subject.REVIEW.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def previous():
    return subject._open_history()


def coordinate(span):
    return [span[key] for key in ("clause_index", "start", "end")]


def assert_anchored(message, span):
    index, start, end = coordinate(span)
    clause = split_clauses(message)[index - 1]
    assert clause[start:end] == span["quote"]
    assert subject.base.sha(span["quote"].encode("utf-8")) == span["quote_sha256"]


def test_cohort_matches_adopted_review(review, previous):
    prior, _ = previous
    actual = subject.cohort()
    assert len(actual) == 22
    assert len({row["case_id"] for row in actual}) == 18
    assert Counter(row["pair_id"] for row in actual) == {
        f"NG-P{i:02}": 4 if i <= 2 else 2 for i in range(1, 10)
    }
    assert Counter(row["occurrence_expected"] for row in actual) == {
        "nonoccurring": 11,
        "observed": 9,
        "uncertain": 2,
    }
    assert all(row["scope"] == "fresh" for row in actual)
    assert tuple(subject.build_dataset(review, prior)["events"]) == actual
    assert subject.cohort() == actual
    for row in actual:
        index, start, end = row["coordinate"]
        assert split_clauses(row["message"])[index - 1][start:end] == row["quote"]
        assert_anchored(row["message"], row["core_expected"])
        for cue in row["cues_expected"]:
            assert_anchored(row["message"], cue)
    by_id = {row["id"]: row for row in actual}
    assert by_id["NG01-E1"]["cues_expected"][0]["relation"] == "applies_to_event"
    assert by_id["NG01-E2"]["cues_expected"][0]["relation"] == "other_event"
    assert coordinate(by_id["NG01-E1"]["cues_expected"][0]) == coordinate(
        by_id["NG01-E2"]["cues_expected"][0]
    )
    assert by_id["NG03-E2"]["product_relation"] == "other"
    assert by_id["NG04-E2"]["product_relation"] == "other"
    assert len(by_id["NG05-E1"]["cues_expected"]) == 2
    assert by_id["NG06-E1"]["cues_expected"] == []
    assert by_id["NG13-E1"]["cues_expected"][0]["kind"] == "resolved"
    assert by_id["NG13-E1"]["coordinate"][0] == 1
    assert by_id["NG13-E1"]["cues_expected"][0]["clause_index"] == 2
    assert {cue["relation"] for cue in by_id["NG16-E1"]["cues_expected"]} == {
        "applies_to_event",
        "other_event",
    }


def test_duplicate_audit_open_history_only(previous):
    prior, _ = previous
    actual = subject.duplicate_audit(subject.cohort(), prior)
    assert actual["historical_open_unique_utterances"] == 306
    assert actual["fresh_utterances"] == 18
    assert actual["exact_duplicate_count"] == 0
    assert actual["max_character_sequence_similarity"] == 0.516854
    assert actual["sealed_data_used"] is False
    assert actual["within_pair_similarity_intentional"] is True
    rows = subject.cohort()
    with pytest.raises(ValueError, match="fresh source exact overlap"):
        subject.duplicate_audit(rows, prior | {rows[0]["message"]})


@pytest.mark.parametrize(
    "old,new,error",
    (
        ("NG01~NG18 전부 채택", "NG01~NG17 전부 채택", "adoption record differs"),
        ("## NG02 —", "## NG01 —", "review case sequence differs"),
        (
            "페달 연결부에서 불꽃이 튀었어요` |",
            "페달 연결부에서 불꽃이 튀었음` |",
            "anchor must be unique",
        ),
        (
            "`페달 연결부에서 불꽃` | `나오지 않았지만`",
            "`건반 밑으로 연기` | `나오지 않았지만`",
            "review event/core anchoring differs",
        ),
        ("(negation → applies_to_event)", "(negation → other_event)", "review cue and occurrence"),
        (
            "(negation → applies_to_event)",
            "(future → applies_to_event)",
            "review cue contract differs",
        ),
        (
            "`추후` (hypothetical → applies_to_event); `갈라진다면`",
            "`추후` (hypothetical → applies_to_event); `추후`",
            "duplicate review cue",
        ),
        (
            "| E2 | `페달 연결부에서 불꽃이 튀었어요`",
            "| E3 | `페달 연결부에서 불꽃이 튀었어요`",
            "review event sequence",
        ),
    ),
)
def test_review_rejects_invalid_labels_or_anchors(review, old, new, error):
    assert old in review
    with pytest.raises(ValueError, match=error):
        subject._parse_review(review.replace(old, new, 1))


def test_review_and_dataset_pins_required(monkeypatch, tmp_path):
    review_path = tmp_path / "review.md"
    review_path.write_text("# changed", encoding="utf-8")
    path, digest = subject.PINS["negation_scope_review"]
    monkeypatch.setitem(subject.PINS, "negation_scope_review", (review_path, digest))
    with pytest.raises(ValueError, match="pinned review differs"):
        subject.cohort()
    monkeypatch.setitem(subject.PINS, "negation_scope_review", (path, digest))
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text("{}", encoding="utf-8")
    _, digest = subject.PINS["negation_scope_dataset"]
    monkeypatch.setitem(subject.PINS, "negation_scope_dataset", (dataset_path, digest))
    with pytest.raises(ValueError, match="pinned input differs"):
        subject.cohort()


def test_dataset_also_must_match_review_even_with_changed_pin(monkeypatch, tmp_path):
    data = subject.base._read(*subject.PINS["negation_scope_dataset"])
    tampered = deepcopy(data)
    tampered["events"][0]["cues_expected"][0]["kind"] = "hypothetical"
    raw = subject.base.bytes_json(tampered)
    path = tmp_path / "dataset.json"
    path.write_bytes(raw)
    monkeypatch.setitem(subject.PINS, "negation_scope_dataset", (path, subject.base.sha(raw)))
    with pytest.raises(ValueError, match="adopted dataset differs"):
        subject.cohort()


def test_regression_truth_only(previous):
    _, history = previous
    by_id = {row["id"]: row for row in history}
    actual = subject.regression_cohort()
    assert [row["id"] for row in actual] == ["SO010", "SO026", "SO060", "SO062"]
    assert Counter(row["case_id"] for row in actual) == {"BRV002-B": 2, "LT01-B": 2}
    assert all(row["scope"] == "historical_regression" for row in actual)
    assert all(row["core_expected"] is None and row["cues_expected"] is None for row in actual)
    assert all(row["product_relation"] is None for row in actual)
    assert all(row["occurrence_expected"] == "nonoccurring" for row in actual)
    assert all(row["case_id"] == row["pair_id"] for row in actual)
    for row in actual:
        for key in ("case_id", "coordinate", "quote", "message", "occurrence_expected"):
            assert row[key] == by_id[row["id"]][key]


def test_historical_review_whitespace_core_is_rejected(review):
    changed = review.replace("`페달 연결부에서 불꽃` |", "` 페달 연결부에서 불꽃` |", 1)
    assert changed != review
    with pytest.raises(ValueError, match="quote_blank: core"):
        subject._parse_review(changed)


def test_historical_review_additional_column_at_row_end_is_rejected(review):
    first = next(line for line in review.splitlines() if line.startswith("| E1 |"))
    changed = review.replace(first, first + " `extra` |", 1)
    with pytest.raises(ValueError, match="review row contract differs"):
        subject._parse_review(changed)
