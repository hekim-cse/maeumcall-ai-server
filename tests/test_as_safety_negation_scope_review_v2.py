"""Future table-admission regressions without changing historical evidence."""

from pathlib import Path

import pytest

from experiments.as_safety_v2 import negation_scope_cohort as historical
from experiments.as_safety_v2 import negation_scope_review_v2 as subject


@pytest.fixture(scope="module")
def review():
    return historical.REVIEW.read_text(encoding="utf-8")


def first_event(review):
    return next(line for line in review.splitlines() if line.startswith("| E1 |"))


def first_pair_end(review):
    return next(line for line in review.splitlines() if line.startswith("| E2 |"))


def test_strict_inventory_preserves_pinned_dataset_exactly(review):
    prior, _ = historical._open_history()
    data = subject.build_dataset(review, prior)
    assert historical.base.bytes_json(data) == Path(historical.DATASET).read_bytes()
    assert historical.base.sha(historical.base.bytes_json(data)) == historical.DATASET_SHA
    assert tuple(data["events"]) == historical.cohort()


@pytest.mark.parametrize(
    "added_prefix",
    ["|E3 |", "| E3 |", "  | E3 |", "\t|E3|", "E3 |", "|  E3  |"],
)
def test_extra_event_rows_cannot_be_ignored(review, added_prefix, monkeypatch):
    first = first_event(review)
    last = first_pair_end(review)
    extra = added_prefix + first.removeprefix("| E1 |")
    changed = review.replace(last, f"{last}\n{extra}", 1)
    monkeypatch.setattr(
        historical,
        "build_dataset",
        lambda *_: pytest.fail("invalid review reached historical builder"),
    )
    with pytest.raises(ValueError, match="review table inventory differs"):
        subject.build_dataset(changed, set())


@pytest.mark.parametrize(
    "transform",
    [
        lambda row: row.replace("| E1 |", "|E1 |", 1),
        lambda row: row.replace("| E1 |", "  | E1 |", 1),
        lambda row: row.removeprefix("| "),
        lambda row: row.removesuffix(" |"),
        lambda row: row + " `extra` |",
        lambda row: row.replace("| `nonoccurring` |", "| `extra` | `nonoccurring` |", 1),
    ],
)
def test_noncanonical_replacement_rows_rejected(review, transform):
    first = first_event(review)
    changed = review.replace(first, transform(first), 1)
    with pytest.raises(ValueError, match="review table row contract differs"):
        subject.validate_table_inventory(changed)


@pytest.mark.parametrize(
    "transform,error",
    [
        (lambda text, first: text.replace(first, "\n" + first, 1), "rows must be contiguous"),
        (
            lambda text, first: text.replace("| 사건 |", "|  사건 |", 1),
            "header differs",
        ),
        (lambda text, first: "| rogue |\n" + text, "inventory differs"),
        (lambda text, first: text + "\n| rogue |\n", "inventory differs"),
    ],
)
def test_header_detached_and_outside_table_rows_rejected(review, transform, error):
    with pytest.raises(ValueError, match=error):
        subject.validate_table_inventory(transform(review, first_event(review)))
