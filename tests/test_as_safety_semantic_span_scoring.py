"""Pure span-score contract; no model or data fixtures are required."""

import pytest

from experiments.as_safety_v2.semantic_span_scoring import _maximum_matching, score_case


def reference(rid, pos, occurrence="observed"):
    return {
        "id": rid,
        "clause_index": pos[0],
        "start": pos[1],
        "end": pos[2],
        "occurrence_status": occurrence,
    }


def alternative(pos, rid="R1", decision="semantic_sufficient_alternative", occurrence="observed"):
    return {
        "case_id": "C1",
        "reference_id": rid,
        "coordinate": {"clause_index": pos[0], "start": pos[1], "end": pos[2]},
        "reference_occurrence": occurrence,
        "prior_strict_boundary_status": "hold",
        "adopted_semantic_decision": decision,
        "semantic_label": decision,
        "strict_coordinate_label_changed": False,
        "training_eligible": False,
        "review_status": "adopted_semantic_review",
    }


def score(refs, predictions, aliases=()):
    return score_case(case_id="C1", references=refs, predictions=predictions, semantic_rows=aliases)


def test_strict_versus_semantic_and_explicit_unresolved_denominators():
    refs = [reference("R1", (1, 1, 9))]
    aliases = [
        alternative((1, 0, 9)),
        alternative((1, 1, 5), decision="insufficient_for_full_anchor"),
        alternative((1, 2, 8), decision="remain_uncertain"),
    ]
    result = score(refs, [(1, 0, 9), (1, 1, 5), (1, 2, 8), (2, 0, 4)], aliases)
    strict = result["strict"]
    semantic = result["semantic"]
    assert strict["precision"] == 0.0 and strict["recall"] == 0.0
    assert strict["prediction_count"] == 4 and strict["reference_count"] == 1
    assert semantic["matched_reference_count"] == 1
    assert semantic["approved_alternative_match_count"] == 1
    assert semantic["insufficient_for_full_anchor_count"] == 1
    assert semantic["remain_uncertain_count"] == 1
    assert semantic["unreviewed_count"] == 1
    assert semantic["unresolved_prediction_count"] == 2
    assert semantic["known_prediction_precision_denominator"] == 2
    assert semantic["known_prediction_precision"] == 0.5
    assert semantic["all_prediction_credited_precision_lower_bound"] == 0.25
    assert semantic["adopted_reference_credited_recall_lower_bound"] == 1.0


def test_duplicate_and_alternative_surplus_never_inflate_match_count():
    refs = [reference("R1", (1, 1, 9)), reference("R2", (2, 1, 6), "uncertain")]
    aliases = [
        alternative((1, 0, 9)),
        alternative((1, 1, 10)),
        alternative((2, 1, 7), rid="R2", occurrence="uncertain"),
    ]
    result = score(refs, [(1, 0, 9), (1, 1, 9), (1, 1, 9), (1, 1, 10), (2, 1, 7)], aliases)
    assert result["strict"]["matched_reference_count"] == 1
    assert result["semantic"]["matched_reference_count"] == 2
    assert result["semantic"]["exact_match_count"] == 1
    assert result["semantic"]["approved_alternative_match_count"] == 1
    assert result["semantic"]["duplicate_coordinate_count"] == 1
    assert result["semantic"]["surplus_approved_coordinate_count"] == 2
    assert result["semantic"]["known_prediction_precision"] == 2 / 5
    assert result["semantic"]["adopted_reference_credited_recall_lower_bound"] == 1.0
    assert [r["outcome"] for r in result["prediction_outcomes"]] == [
        "surplus_approved_coordinate",
        "exact",
        "duplicate_coordinate",
        "surplus_approved_coordinate",
        "semantic_sufficient_alternative",
    ]


def test_matching_uses_augmenting_paths_not_greedy():
    assert _maximum_matching({0: ("A", "B"), 1: ("A",)}) == {0: "B", 1: "A"}


def test_identical_offsets_in_different_clauses_do_not_alias():
    refs = [reference("R1", (1, 0, 5))]
    result = score(refs, [(2, 0, 5)])
    assert result["strict"]["matched_reference_count"] == 0
    assert result["semantic"]["unreviewed_count"] == 1
    assert result["semantic"]["known_prediction_precision"] is None


def test_empty_denominators_and_no_anchor_review():
    empty = score([], [])
    assert empty["strict"]["precision"] is None and empty["strict"]["recall"] is None
    assert empty["semantic"]["known_prediction_precision"] is None
    assert empty["semantic"]["adopted_reference_credited_recall_lower_bound"] is None
    unresolved = score(
        [],
        [(1, 1, 3)],
        [alternative((1, 1, 3), rid=None, decision="remain_uncertain", occurrence="none")],
    )
    assert unresolved["semantic"]["remain_uncertain_count"] == 1
    assert unresolved["semantic"]["known_prediction_precision_denominator"] == 0
    assert unresolved["semantic"]["known_prediction_precision"] is None
    assert unresolved["semantic"]["adopted_reference_credited_recall_lower_bound"] is None


@pytest.mark.parametrize(
    "coord", [(True, 0, 1), (1, False, 1), (1, 0, True), (0, 0, 1), (1, 1, 1), (1, -1, 1)]
)
def test_invalid_coordinates_rejected(coord):
    with pytest.raises(ValueError, match="coordinate"):
        score([], [coord])


@pytest.mark.parametrize(
    "key, value",
    [
        ("case_id", "C2"),
        ("semantic_label", None),
        ("adopted_semantic_decision", "unknown"),
        ("reference_occurrence", "uncertain"),
        ("reference_id", "R2"),
        ("strict_coordinate_label_changed", True),
        ("training_eligible", True),
        ("prior_strict_boundary_status", "not_exact"),
        ("review_status", "pending_user_review"),
    ],
)
def test_inconsistent_alternative_rejected(key, value):
    row = alternative((1, 0, 5))
    row[key] = value
    with pytest.raises(ValueError, match="semantic alternative"):
        score([reference("R1", (1, 1, 5))], [], [row])


def test_exact_reference_alternative_collision_rejected():
    with pytest.raises(ValueError, match="duplicate coordinate"):
        score([reference("R1", (1, 1, 5))], [], [alternative((1, 1, 5))])


def test_duplicate_reference_ids_and_coordinates_rejected():
    with pytest.raises(ValueError, match="duplicate reference"):
        score([reference("R1", (1, 0, 5)), reference("R2", (1, 0, 5))], [])
    with pytest.raises(ValueError, match="duplicate reference"):
        score([reference("R1", (1, 0, 5)), reference("R1", (2, 0, 5))], [])


def test_repeated_unknown_or_uncertain_stays_excluded_from_known_precision():
    refs = [reference("R1", (1, 1, 9))]
    aliases = [alternative((1, 2, 8), decision="remain_uncertain")]
    predictions = [(1, 1, 9), (2, 0, 4), (2, 0, 4), (1, 2, 8), (1, 2, 8)]
    result = score(refs, predictions, aliases)
    sem = result["semantic"]
    assert sem["matched_reference_count"] == 1
    assert sem["duplicate_coordinate_count"] == 2
    assert sem["duplicate_unresolved_coordinate_count"] == 2
    assert sem["unresolved_prediction_count"] == 4
    assert sem["known_prediction_precision_denominator"] == 1
    assert sem["known_prediction_precision"] == 1.0
    assert sem["all_prediction_credited_precision_lower_bound"] == 1 / 5
    assert sem["all_prediction_credited_f1_lower_bound"] == 2 / 6
    assert result["strict"]["f1"] == 2 / 6
    assert [r["coordinate_review"] for r in result["prediction_outcomes"]] == [
        "exact",
        "unreviewed",
        "unreviewed",
        "remain_uncertain",
        "remain_uncertain",
    ]


@pytest.mark.parametrize("case_id", ["", " \t\n"])
def test_blank_case_identity_rejected(case_id):
    with pytest.raises(ValueError, match="case identity must be nonblank"):
        score_case(case_id=case_id, references=[], predictions=[], semantic_rows=[])


@pytest.mark.parametrize("rid", ["", " \t\n"])
def test_blank_reference_identity_rejected(rid):
    with pytest.raises(ValueError, match="invalid or duplicate reference"):
        score([reference(rid, (1, 0, 5))], [])


@pytest.mark.parametrize("occurrence", ["", "none", "unknown"])
def test_invalid_reference_occurrence_enum_rejected(occurrence):
    with pytest.raises(ValueError, match="invalid or duplicate reference"):
        score([reference("R1", (1, 0, 5), occurrence)], [])


def test_permitted_extra_metadata_does_not_change_coordinate_score():
    ref = reference("R1", (1, 1, 9))
    row = alternative((1, 0, 9))
    original = score([ref], [(1, 0, 9)], [row])
    enriched_ref = {**ref, "quote": "reference text", "quote_sha256": "extra provenance"}
    enriched_alias = {
        **row,
        "candidate_id": "C1-V2-P001",
        "source_hold_batch": "initial",
        "quote": "alternative text",
        "reason": "review rationale",
    }
    assert score([enriched_ref], [(1, 0, 9)], [enriched_alias]) == original
