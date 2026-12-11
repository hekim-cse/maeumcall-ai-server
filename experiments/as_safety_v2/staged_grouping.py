"""Geometry-only candidate grouping for development-stage A/S experiments.

Groups partition the *visible* lattice, without adding, deleting or relabeling
spans. Similar boundaries are grouped by complete-link interval IoU >= 1/2
within a clause. Greedy coordinate ordering and a strongest-link tie rule make
the partition deterministic. Complete-link matters: adjacent overlapping spans
alone must not link a whole clause through a chain of weakly related spans.

These are geometry proposals, not semantic event identities. Overlap can remain
between groups (e.g. a long span surrounding two short spans); one selection per
group is therefore not proof of semantic deduplication. Such residual overlaps
must remain observable in the downstream evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice


@dataclass(frozen=True)
class CandidateGroup:
    id: str
    clause_index: int
    candidates: tuple[SourceCandidate, ...]

    @property
    def start(self) -> int:
        return min(candidate.start for candidate in self.candidates)

    @property
    def end(self) -> int:
        return max(candidate.end for candidate in self.candidates)


def _coordinate_key(candidate: SourceCandidate) -> tuple[int, int, int, str]:
    return candidate.clause_index, candidate.start, candidate.end, candidate.id


def _interval_iou(left: SourceCandidate, right: SourceCandidate) -> Fraction:
    if left.clause_index != right.clause_index:
        return Fraction(0)
    intersection = max(0, min(left.end, right.end) - max(left.start, right.start))
    union = left.end - left.start + right.end - right.start - intersection
    return Fraction(intersection, union)


def group_candidates(lattice: SourceLattice) -> tuple[CandidateGroup, ...]:
    """Partition visible candidates into stable, opaque group IDs.

    Only half-open source coordinates and IDs participate. In particular, the
    full generated-but-truncated inventory and gold labels are not consulted.
    A candidate may join only if its IoU is >= 1/2 with *every* existing member;
    among eligible groups, maximize the weakest pairwise IoU, with earlier
    coordinate-ordered group winning an exact tie. Every candidate occurs once.
    """
    ids: set[str] = set()
    coordinates: set[tuple[int, int, int]] = set()
    for candidate in lattice.candidates:
        position = candidate.clause_index, candidate.start, candidate.end
        if (
            type(candidate.id) is not str
            or not candidate.id
            or not all(type(value) is int for value in position)
            or candidate.clause_index < 1
            or not 0 <= candidate.start < candidate.end
            or candidate.id in ids
            or position in coordinates
        ):
            raise ValueError("invalid or duplicate visible candidate geometry")
        ids.add(candidate.id)
        coordinates.add(position)

    groups: list[list[SourceCandidate]] = []
    threshold = Fraction(1, 2)
    for candidate in sorted(lattice.candidates, key=_coordinate_key):
        best_group: list[SourceCandidate] | None = None
        best_score = Fraction(0)
        for group in groups:
            if group[0].clause_index != candidate.clause_index:
                continue
            score = min(_interval_iou(candidate, member) for member in group)
            if score >= threshold and score > best_score:
                best_group = group
                best_score = score
        if best_group is None:
            groups.append([candidate])
        else:
            best_group.append(candidate)
    return tuple(
        CandidateGroup(f"G{index:03}", group[0].clause_index, tuple(group))
        for index, group in enumerate(groups, 1)
    )
