"""Check that the later source replaces only an explicitly linked incident."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_cross_clause_correction import CorrectedSource, corrected_source
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

FIRST = "냉각 장치 포트에서 불꽃이 튀었습니다."
OTHER = " 별도로 멀티탭 단자에서 불꽃을 봤습니다."
CORRECT = " 다시 보니 그 불꽃은 건조기 단자에서 튀었습니다."
EVENT = "불꽃이 튀었습니다"


@pytest.mark.parametrize(
    ("source", "candidate", "index", "expected"),
    [
        (FIRST + CORRECT, "건조기 단자", 2, "corrected"),
        (FIRST + CORRECT, "냉각 장치 포트", 1, "abstain"),
        (FIRST + CORRECT, "단자", 2, "abstain"),
        (FIRST + OTHER + CORRECT, "건조기 단자", 3, "abstain"),
        (FIRST + OTHER + CORRECT, "냉각 장치 포트", 1, "abstain"),
        (
            FIRST + OTHER + CORRECT.replace("그 불꽃", "멀티탭에서 본 불꽃"),
            "냉각 장치 포트",
            1,
            "baseline",
        ),
        (FIRST + OTHER + CORRECT.replace("그 불꽃", "첫 불꽃"), "건조기 단자", 3, "corrected"),
        (
            FIRST + CORRECT + " 다시 확인하니 그 불꽃은 콘센트 단자에서 튀었습니다.",
            "건조기 단자",
            2,
            "abstain",
        ),
        (
            FIRST + CORRECT + " 다시 확인하니 그 불꽃의 출처는 모르겠습니다.",
            "건조기 단자",
            2,
            "abstain",
        ),
        (FIRST + CORRECT.replace("건조기 단자", "작업대 옆"), "작업대 옆", 2, "abstain"),
        (FIRST + CORRECT.replace("튀었습니다", "튀었을 수도 있어요"), "건조기 단자", 2, "abstain"),
    ],
)
def test_later_source_stays_anchored_to_the_referenced_event(source, candidate, index, expected):
    clauses = split_clauses(source)
    event = anchor_span({"clause_index": 1, "quote": EVENT}, clauses, field="event")
    owner = anchor_span({"clause_index": index, "quote": candidate}, clauses, field="source")
    pair = FixedPair(source, clauses, event, SourceCandidate("unit", **owner))
    kiwi = _kiwi()
    result = corrected_source(pair, "observed", kiwi)
    if expected == "abstain":
        assert result is None
    else:
        assert result is not None
        assert clauses[index - 1][result.source_start : result.source_end] == candidate
        assert isinstance(result, CorrectedSource) == (expected == "corrected")
        if isinstance(result, CorrectedSource):
            assert result.event_clause_index == 1
            assert clauses[0][result.event_start : result.event_end] == EVENT
    assert corrected_source(pair, "nonoccurring", kiwi) is None
