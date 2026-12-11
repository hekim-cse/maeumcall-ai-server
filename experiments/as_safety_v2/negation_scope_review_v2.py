"""Fail-closed table admission for future scope-review dataset construction.

The v1 historical cohort and its approved review/dataset remain byte-pinned.
Use this stricter wrapper when constructing or revising a review in the same
canonical 18-case table format, then pin the resulting evidence separately.
Do not silently normalize, ignore or repair noncanonical Markdown rows. This
wrapper does not change a v1 artifact or its frozen evaluation protocol.
"""

from __future__ import annotations

import re

from experiments.as_safety_v2 import negation_scope_cohort as historical

_HEADER = "| 사건 | 공통 후보 anchor | 사건 핵심 E | 단서 C (유형 → 관계) | 상태 | 제품 관계 |"
_DIVIDER = "|---|---|---|---|---|---|"
_CASE_SECTION = re.compile(r"(?m)^## (NG[0-9]{2}) — [^\n]+\n")


def validate_table_inventory(review: str) -> None:
    """Require every pipe-bearing row to belong to one canonical case table.

    Any alternative spacing, indentation, omitted outer pipes, extra column,
    hidden table fragment or detached row is rejected, not ignored. The source
    sheet has no escaped/literal pipe content; this guard rejects those too
    rather than attempt an ambiguous Markdown interpretation.
    """
    if type(review) is not str:
        raise ValueError("review must be text")
    sections = _CASE_SECTION.split(review)
    expected_cases = [f"NG{n:02}" for n in range(1, 19)]
    if sections[1::2] != expected_cases or "|" in sections[0]:
        raise ValueError("review table inventory differs")
    for case, section in zip(sections[1::2], sections[2::2], strict=True):
        # Examine each entire line, not just a historical event-row prefix.
        table = [(index, line) for index, line in enumerate(section.splitlines()) if "|" in line]
        event_count = 2 if int(case[2:]) <= 4 else 1
        if len(table) != event_count + 2:
            raise ValueError("review table inventory differs")
        indices, lines = zip(*table, strict=True)
        if tuple(indices) != tuple(range(indices[0], indices[0] + len(table))):
            raise ValueError("review table rows must be contiguous")
        if tuple(lines[:2]) != (_HEADER, _DIVIDER):
            raise ValueError("review table header differs")
        for index, row in enumerate(lines[2:], 1):
            if (
                row.count("|") != 7
                or not row.startswith(f"| E{index} |")
                or historical._ROW.fullmatch(row) is None
            ):
                raise ValueError("review table row contract differs")


def build_dataset(review: str, prior):
    """Admit strict table inventory before v1 source/label reconstruction."""
    validate_table_inventory(review)
    return historical.build_dataset(review, prior)
