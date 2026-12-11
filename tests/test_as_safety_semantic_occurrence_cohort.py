"""Actual-artifact and synthetic corruption checks, with no model requests."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace

import pytest

from experiments.as_safety_v2 import semantic_occurrence_cohort as cohort_module
from experiments.as_safety_v2.quotes import split_clauses


@pytest.fixture(scope="module")
def frozen_inputs():
    cases, lattices, semantic = cohort_module.previous.inputs()
    return cases, lattices, semantic, cohort_module._prior_result()


def test_actual_cohort_has_only_frozen_reviewed_and_approved_coordinates():
    items = cohort_module.cohort()
    assert len(items) == 76
    assert [item["id"] for item in items] == [f"SO{i:03d}" for i in range(1, 77)]
    keys = [(item["case_id"], tuple(item["coordinate"])) for item in items]
    assert len(set(keys)) == len(keys)
    assert keys == sorted(keys, key=lambda key: (cohort_module._rank(key), key))
    assert Counter(item["reference_kind"] for item in items) == {
        "exact": 23,
        "alternative": 14,
        "insufficient": 7,
        "reviewed_unresolved": 3,
        "unreviewed_selected": 29,
    }
    assert Counter(item["semantic_expected"] for item in items) == {
        "sufficient": 37,
        "insufficient": 7,
        "unresolved": 32,
    }
    assert Counter(item["occurrence_expected"] for item in items) == {
        "observed": 19,
        "uncertain": 9,
        "nonoccurring": 9,
        None: 39,
    }
    assert items == cohort_module.cohort()


def test_source_quotes_and_unknown_label_boundary_are_preserved():
    for item in cohort_module.cohort():
        index, start, end = item["coordinate"]
        assert split_clauses(item["message"])[index - 1][start:end] == item["quote"]
        if item["reference_kind"] in {"insufficient", "reviewed_unresolved", "unreviewed_selected"}:
            assert item["occurrence_expected"] is None
            assert item["semantic_expected"] != "sufficient"
        if item["reference_kind"] == "unreviewed_selected":
            assert item["semantic_expected"] == "unresolved"
            assert item["selected_in"]


def test_baseline_occurrence_is_taken_only_from_actual_approved_rows(frozen_inputs):
    *_, result = frozen_inputs
    actual_items = [item for item in cohort_module.cohort() if item["selected_in"]]
    assert len(actual_items) == 37
    assert Counter(item["reference_kind"] for item in actual_items) == {
        "exact": 3,
        "alternative": 5,
        "unreviewed_selected": 29,
    }
    expected = {
        (row["case_id"], (p["clause_index"], p["start"], p["end"]), row["arm"]): p["occurrence"]
        for row in result["rows"]
        if row["arm"] in cohort_module.BASELINE_ARMS and row["status"] == "ok"
        for p in row["predictions"]
    }
    actual = {
        (item["case_id"], tuple(item["coordinate"]), arm): prior
        for item in actual_items
        for arm, prior in item["selected_in"].items()
    }
    assert actual == expected
    for arm, count, known_count in (("flat_capped", 32, 5), ("filtered_capped", 30, 6)):
        arm_items = [item for item in actual_items if arm in item["selected_in"]]
        assert len(arm_items) == count
        known = [item for item in arm_items if item["occurrence_expected"] is not None]
        assert len(known) == known_count
        assert sum(item["selected_in"][arm] == item["occurrence_expected"] for item in known) == 3


def test_frozen_result_hash_must_match(monkeypatch, tmp_path):
    path = tmp_path / "tampered.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cohort_module, "SPARSE_RESULT", path)
    with pytest.raises(ValueError, match="pinned input differs"):
        cohort_module._prior_result()


def test_tampered_reference_and_overlay_anchors_are_rejected(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_cases = deepcopy(cases)
    next(case for case in broken_cases if case["references"])["references"][0]["quote"] += "!"
    with pytest.raises(ValueError, match="reference differs from visible source"):
        cohort_module._build(broken_cases, lattices, semantic, result)
    broken_overlay = deepcopy(semantic)
    broken_overlay[0]["quote"] += "!"
    with pytest.raises(ValueError, match="semantic overlay differs from visible source"):
        cohort_module._build(cases, lattices, broken_overlay, result)


def test_lattice_quote_and_selected_geometry_are_validated(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_lattices = dict(lattices)
    cid, lattice = next(iter(broken_lattices.items()))
    bad_candidate = replace(lattice.candidates[0], quote="not source text")
    broken_lattices[cid] = replace(lattice, candidates=(bad_candidate, *lattice.candidates[1:]))
    with pytest.raises(ValueError, match="frozen candidate source anchoring differs"):
        cohort_module._build(cases, broken_lattices, semantic, result)

    broken_result = deepcopy(result)
    row = next(
        row
        for row in broken_result["rows"]
        if row["arm"] in cohort_module.BASELINE_ARMS and row["predictions"]
    )
    row["predictions"][0]["end"] = 100_000
    with pytest.raises(
        ValueError, match="historical approval outside visible coordinates or state"
    ):
        cohort_module._build(cases, lattices, semantic, broken_result)


def test_duplicate_or_unapproved_prior_rows_cannot_enter_the_cohort(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    duplicate_row = deepcopy(result)
    duplicate_row["rows"][1] = duplicate_row["rows"][0]
    with pytest.raises(ValueError, match="historical logical row identity differs"):
        cohort_module._build(cases, lattices, semantic, duplicate_row)
    unapproved = deepcopy(result)
    row = next(row for row in unapproved["rows"] if row["predictions"])
    row["status"] = "event_order_invalid"
    with pytest.raises(ValueError, match="historical unapproved predictions present"):
        cohort_module._build(cases, lattices, semantic, unapproved)


def test_unknown_approved_occurrence_cannot_enter_the_cohort(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_result = deepcopy(result)
    row = next(
        row
        for row in broken_result["rows"]
        if row["arm"] in cohort_module.BASELINE_ARMS
        and row["status"] == "ok"
        and row["predictions"]
    )
    row["predictions"][0]["occurrence"] = "reported"
    with pytest.raises(
        ValueError, match="historical approval outside visible coordinates or state"
    ):
        cohort_module._build(cases, lattices, semantic, broken_result)


def test_extra_approved_prediction_field_cannot_enter_the_cohort(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_result = deepcopy(result)
    row = next(
        row
        for row in broken_result["rows"]
        if row["arm"] in cohort_module.BASELINE_ARMS
        and row["status"] == "ok"
        and row["predictions"]
    )
    row["predictions"][0]["extra"] = "unexpected"
    with pytest.raises(ValueError, match="historical prediction fields differ"):
        cohort_module._build(cases, lattices, semantic, broken_result)


def test_whitespace_reference_quote_is_rejected(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_cases = deepcopy(cases)
    reference = next(case for case in broken_cases if case["references"])["references"][0]
    reference["quote"] = " \t\n"
    reference["quote_sha256"] = cohort_module.base.sha(reference["quote"].encode("utf-8"))
    with pytest.raises(ValueError, match="reference differs from visible source"):
        cohort_module._build(broken_cases, lattices, semantic, result)


def test_whitespace_candidate_quote_is_rejected_even_with_matching_quote_hash(frozen_inputs):
    cases, lattices, semantic, result = frozen_inputs
    broken_lattices = dict(lattices)
    cid, lattice = next(iter(broken_lattices.items()))
    whitespace = " \t\n"
    bad_candidate = replace(
        lattice.candidates[0],
        quote=whitespace,
        quote_sha256=cohort_module.base.sha(whitespace.encode("utf-8")),
    )
    broken_lattices[cid] = replace(lattice, candidates=(bad_candidate, *lattice.candidates[1:]))
    with pytest.raises(ValueError, match="frozen candidate source anchoring differs"):
        cohort_module._build(cases, broken_lattices, semantic, result)
