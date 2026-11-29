"""Exercise observed source anchors independently of attempted action outcomes."""

import pytest

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_atomic_edges_v12.run import _kiwi
from experiments.as_safety_incomplete_action_source import DETECTORS
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

EVENT = "불꽃이 튀어"
SOURCE = "가정용 무선 충전 패드"
REPORT = f"{SOURCE}에서 {EVENT} 전원을 끄려고 했지만"
FOLLOWING = ", 별도로 어댑터 포트에서 연기가 났습니다."


@pytest.mark.parametrize(
    ("source", "event", "candidate", "expected"),
    [
        (REPORT + " 못 껐습니다.", EVENT, SOURCE, True),
        (REPORT + " 못 껐습니다.", EVENT, "전원", False),
        (REPORT + " 못 껐고" + FOLLOWING, EVENT, SOURCE, True),
        (REPORT + " 못 껐고" + FOLLOWING, EVENT, "어댑터 포트", False),
        (
            REPORT + " 못 껐습니다. 다시 보니 그 불꽃은 어댑터 포트에서 튀었어요.",
            EVENT,
            SOURCE,
            False,
        ),
        (REPORT + " 아직 손이 닿지 않았어요.", EVENT, SOURCE, False),
        (REPORT.replace(EVENT, "불꽃이 튀면") + " 못 껐습니다.", "불꽃이 튀면", SOURCE, False),
        (REPORT.replace(EVENT, "불꽃을 보고") + " 못 껐습니다.", "불꽃을 보고", SOURCE, False),
        (
            REPORT.replace(f"{SOURCE}에서", f"{SOURCE} 옆 선반에서") + " 못 껐습니다.",
            EVENT,
            f"{SOURCE} 옆 선반",
            False,
        ),
    ],
)
def test_incomplete_followup_preserves_only_a_direct_source(source, event, candidate, expected):
    clauses = split_clauses(source)
    e = anchor_span({"clause_index": 1, "quote": event}, clauses, field="event")
    b = anchor_span({"clause_index": 1, "quote": candidate}, clauses, field="source")
    pair = FixedPair(source, clauses, e, SourceCandidate("unit", **b))
    kiwi = _kiwi()
    assert DETECTORS["baseline"](pair, "observed", kiwi) is None
    result = DETECTORS["incomplete_action"](pair, "observed", kiwi)
    assert (result is not None) is expected
    if result is not None:
        assert clauses[0][result.source_start : result.source_end] == candidate
    assert DETECTORS["incomplete_action"](pair, "nonoccurring", kiwi) is None
