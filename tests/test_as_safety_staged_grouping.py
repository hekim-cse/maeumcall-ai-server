"""No model or reviewed labels are required for geometry grouping."""

from dataclasses import replace
from itertools import combinations

import pytest

from experiments.as_safety_v2.source_lattice import (
    SourceCandidate,
    SourceLattice,
    generate_source_lattice,
)
from experiments.as_safety_v2.staged_grouping import group_candidates


def _candidate(candidate_id, start, end, clause_index=1):
    # Synthetic coordinates: grouping neither uses nor interprets the text.
    return SourceCandidate(candidate_id, clause_index, start, end, "", "")


def _lattice(*visible, generated=None):
    return SourceLattice(
        "source", tuple(visible), tuple(visible if generated is None else generated)
    )


def _ids(groups):
    return [[candidate.id for candidate in group.candidates] for group in groups]


def test_complete_link_blocks_transitive_overlap_chains():
    a, b, c = (_candidate("A", 0, 4), _candidate("B", 1, 5), _candidate("C", 2, 6))
    # IoU(A,B) = IoU(B,C) = 3/5; IoU(A,C) = 1/3. A connected-component
    # grouping would collapse all three candidates into a single cluster.
    groups = group_candidates(_lattice(c, b, a))
    assert _ids(groups) == [["A", "B"], ["C"]]
    assert [(g.id, g.start, g.end) for g in groups] == [("G001", 0, 5), ("G002", 2, 6)]
    assert group_candidates(_lattice(a, b, c)) == groups


def test_best_eligible_group_uses_weakest_pairwise_iou_and_stable_ties():
    a = _candidate("A", 0, 12)
    b = _candidate("B", 1, 5)
    c = _candidate("C", 1, 7)
    # C can join A (1/2) or B (2/3); choose B.
    assert _ids(group_candidates(_lattice(a, b, c))) == [["A"], ["B", "C"]]
    # A/B cannot share a group but C has equal IoU (1/2) with each.
    a = _candidate("A", 0, 8)
    b = _candidate("B", 1, 3)
    c = _candidate("C", 1, 5)
    assert _ids(group_candidates(_lattice(c, b, a))) == [["A", "C"], ["B"]]


def test_nested_adjacent_and_cross_clause_boundaries():
    candidates = (
        _candidate("A", 0, 4),
        _candidate("B", 0, 8),
        _candidate("C", 4, 8),
        _candidate("D", 8, 9),
        _candidate("E", 0, 4, 2),
    )
    # A/B have exactly IoU 1/2, A/C are adjacent, B/C overlap, D touches
    # B's exclusive end, E's local offsets belong to another clause.
    assert _ids(group_candidates(_lattice(*candidates))) == [["A", "B"], ["C"], ["D"], ["E"]]


def test_weakest_link_ranks_two_eligible_groups_differently_from_maximum():
    a, b, c, d = (
        _candidate("A", 0, 4),
        _candidate("B", 0, 5),
        _candidate("C", 0, 9),
        _candidate("D", 1, 6),
    )
    # D's minimum IoU with A/B is 1/2 but C gives 5/9. The maximum with
    # A/B is 2/3, so a strongest-link ranking would assign D incorrectly.
    assert _ids(group_candidates(_lattice(a, b, c, d))) == [["A", "B"], ["C", "D"]]


def test_only_visible_candidates_are_partitioned_even_if_truncated():
    full = generate_source_lattice("모니터를 접수합니다. 뒷면에서 연기가 났어요.")
    first = full.candidates[:8]
    truncated = replace(full, candidates=first)
    groups = group_candidates(truncated)
    members = [candidate for group in groups for candidate in group.candidates]
    assert len(members) == len(first)
    assert set(members) == set(first)
    assert group_candidates(replace(truncated, generated=())) == groups
    assert group_candidates(_lattice()) == ()


def test_partition_and_pairwise_iou_invariants_hold_for_actual_lattice():
    lattice = generate_source_lattice(
        "모니터에서 불꽃이 났어요. 옆 공유기에서는 연기가 나고 멈췄습니다."
    )
    groups = group_candidates(lattice)
    members = [candidate for group in groups for candidate in group.candidates]
    assert len(members) == len(lattice.candidates)
    assert set(members) == set(lattice.candidates)
    assert group_candidates(replace(lattice, candidates=lattice.candidates[::-1])) == groups
    for expected_index, group in enumerate(groups, 1):
        assert group.id == f"G{expected_index:03}"
        for left, right in combinations(group.candidates, 2):
            assert left.clause_index == group.clause_index == right.clause_index
            intersection = min(left.end, right.end) - max(left.start, right.start)
            union = max(left.end, right.end) - min(left.start, right.start)
            assert 2 * intersection >= union


@pytest.mark.parametrize(
    "candidates",
    [
        (_candidate("A", 0, 0),),
        (_candidate("A", -1, 3),),
        (_candidate("A", 0, 3, clause_index=0),),
        (_candidate("A", True, 3),),
        (_candidate("", 0, 3),),
        (_candidate("A", 0, 3), _candidate("A", 4, 7)),
        (_candidate("A", 0, 3), _candidate("B", 0, 3)),
    ],
)
def test_invalid_or_duplicate_geometry_rejected(candidates):
    with pytest.raises(ValueError, match="invalid or duplicate visible candidate geometry"):
        group_candidates(_lattice(*candidates))
