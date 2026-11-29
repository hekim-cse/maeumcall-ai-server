"""Keep the split surface head limited to the complete corrected quote."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_cross_clause_correction import (
    corrected_air_outlet_source,
    corrected_source,
)
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

EVENT = "연기를 봤습니다"
FIRST = f"출입문 앞에서 {EVENT}."
CORRECTION = " 다시 보니 그 연기는 냉각장치 송풍구에서 나왔습니다."


@pytest.mark.parametrize(
    ("message", "candidate", "index", "expected"),
    [
        (FIRST + CORRECTION, "냉각장치 송풍구", 2, True),
        (FIRST + CORRECTION, "송풍구", 2, False),
        (FIRST + CORRECTION, "풍구", 2, False),
        (FIRST + CORRECTION, "출입문 앞", 1, False),
        (
            FIRST + CORRECTION.replace("송풍구에서", "송풍구 옆에서"),
            "냉각장치 송풍구 옆",
            2,
            False,
        ),
        (
            FIRST + CORRECTION + " 냉각장치 송풍구는 보관 공간 이름입니다.",
            "냉각장치 송풍구",
            2,
            False,
        ),
        (
            FIRST + CORRECTION.replace("나왔습니다", "나왔을 수도 있어요"),
            "냉각장치 송풍구",
            2,
            False,
        ),
        (FIRST + " 별도로 연기를 발견했습니다." + CORRECTION, "냉각장치 송풍구", 3, False),
    ],
)
def test_split_outlet_is_only_evidence_for_the_complete_source(message, candidate, index, expected):
    clauses = split_clauses(message)
    event = anchor_span({"clause_index": 1, "quote": EVENT}, clauses, field="event")
    source = anchor_span({"clause_index": index, "quote": candidate}, clauses, field="source")
    pair = FixedPair(message, clauses, event, SourceCandidate("unit", **source))
    kiwi = _kiwi()
    assert corrected_source(pair, "observed", kiwi) is None
    result = corrected_air_outlet_source(pair, "observed", kiwi)
    assert (result is not None) == expected
    if result:
        assert clauses[index - 1][result.source_start : result.source_end] == candidate
    assert corrected_air_outlet_source(pair, "uncertain", kiwi) is None
