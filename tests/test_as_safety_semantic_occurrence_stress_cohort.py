"""Actual-artifact and synthetic corruption checks for the stress cohort."""

from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2 import semantic_occurrence_stress_cohort as stress
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture(scope="module")
def inputs():
    source = stress.base._read(*stress.STRESS_PINS["hypothetical_stress_source"])
    prior_cases, _, _ = stress.previous.inputs()
    return source, prior_cases


def test_stress_anchors_and_occurrence_are_preserved(inputs):
    source, prior = inputs
    by_id = {case["id"]: case for case in source["cases"]}
    items = stress.stress_cohort()
    assert len(items) == 4
    assert [item["id"] for item in items] == ["HS001", "HS002", "HS003", "HS004"]
    assert Counter(item["reference_kind"] for item in items) == {
        "stress_control": 2,
        "stress_hypothetical": 2,
    }
    assert Counter(item["occurrence_expected"] for item in items) == {
        "nonoccurring": 2,
        "observed": 2,
    }
    roots = set()
    for item in items:
        _, source_id = item["case_id"].split(":")
        original = by_id[source_id]
        reference = original["references"][0]
        roots.add(original["root_id"])
        index, start, end = item["coordinate"]
        assert split_clauses(item["message"])[index - 1][start:end] == item["quote"]
        assert item["message"] == original["user_message"]
        assert item["quote"] == reference["quote"]
        assert item["occurrence_expected"] == reference["occurrence_status"]
        assert item["semantic_expected"] == "unresolved"
        assert item["selected_in"] == {}
        assert item["scope"] == "hypothetical_stress"
    assert roots == {"BRT057", "BRT070"}
    assert roots.isdisjoint(case["root_id"] for case in prior)
    assert items == stress.stress_cohort()


@pytest.mark.parametrize(
    "flag,value",
    (
        ("sealed_data_used", True),
        ("user_review_completed", False),
        ("training_authorized", True),
        ("model_invoked", True),
    ),
)
def test_nonapproved_source_cannot_enter_stress_cohort(inputs, flag, value):
    source, prior = inputs
    changed = deepcopy(source)
    changed[flag] = value
    with pytest.raises(ValueError, match="source provenance differs"):
        stress._build(changed, prior)


@pytest.mark.parametrize(
    "field,value",
    (("review_status", "pending"), ("split_hold_reason", "held"), ("training_eligible", True)),
)
def test_nonapproved_case_cannot_enter_stress_cohort(inputs, field, value):
    source, prior = inputs
    changed = deepcopy(source)
    case = next(case for case in changed["cases"] if case["id"] == "BRT057-A")
    case[field] = value
    with pytest.raises(ValueError, match="case provenance differs"):
        stress._build(changed, prior)


def test_known_occurrence_label_and_anchoring_cannot_be_changed(inputs):
    source, prior = inputs
    changed = deepcopy(source)
    case = next(case for case in changed["cases"] if case["id"] == "BRT057-B")
    case["references"][0]["occurrence_status"] = "observed"
    with pytest.raises(ValueError, match="source or occurrence differs"):
        stress._build(changed, prior)

    case["references"][0]["occurrence_status"] = "nonoccurring"
    case["references"][0]["end"] += 1
    with pytest.raises(ValueError, match="reference anchoring differs"):
        stress._build(changed, prior)


def test_previous_source_root_overlap_rejected(inputs):
    source, prior = inputs
    with pytest.raises(ValueError, match="case provenance differs"):
        stress._build(source, [*prior, {"root_id": "BRT057"}])


def test_stress_fixture_digest_required(monkeypatch, tmp_path):
    path = tmp_path / "changed.json"
    path.write_text("{}", encoding="utf-8")
    _, digest = stress.STRESS_PINS["hypothetical_stress_source"]
    monkeypatch.setitem(stress.STRESS_PINS, "hypothetical_stress_source", (path, digest))
    with pytest.raises(ValueError, match="pinned input differs"):
        stress.stress_cohort()
