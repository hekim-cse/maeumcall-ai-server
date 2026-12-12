"""Contract identity and single-block comparison for anchor ablation."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from experiments.as_safety_v2 import negation_scope_anchor_ablation as ablation
from experiments.as_safety_v2 import negation_scope_oracle_v2 as oracle
from experiments.as_safety_v2.quotes import split_clauses

MESSAGE = "연결 상자에서 불꽃이 튀었습니다. 충전 단자는 뜨겁지 않았습니다."
CLAUSES = split_clauses(MESSAGE)


def _span(clause, quote, identifier=None):
    start = CLAUSES[clause - 1].index(quote)
    result = {"clause_index": clause, "start": start, "end": start + len(quote), "quote": quote}
    if identifier is not None:
        result["id"] = identifier
    return result


CORE = _span(1, "불꽃이 튀었습니다")
COORDINATE = (1, 0, len(CLAUSES[0]))
CANDIDATES = (_span(2, "뜨겁지 않았습니다", "O002"), _span(1, "튀었습니다", "O001"))
ARGS = (MESSAGE, COORDINATE, CORE, CANDIDATES)


def _paired(args=ARGS):
    return [ablation.build_request(arm, *args) for arm in ablation.ARMS]


def test_only_reference_block_differs_with_identical_source_order_and_definition():
    previous = deepcopy(ARGS)
    (present, present_fmt), (absent, absent_fmt) = _paired()
    assert present_fmt == absent_fmt == oracle.build_request("presence", *ARGS)[1]
    assert (
        present[0]
        == absent[0]
        == {
            "role": "system",
            "content": "A/S 원문을 읽고 제시된 모든 단서 후보 각각에 대해 지정된 진단만 수행하세요.",
        }
    )
    assert [m["role"] for m in present] == [m["role"] for m in absent] == ["system", "user"]
    prefix = (
        "번호 문장:\n" + "\n".join(f"{i}. {part}" for i, part in enumerate(CLAUSES, 1)) + "\n\n"
    )
    target = (
        f"고정 원문 후보 [문장 1, 시작 0, 끝 {len(CLAUSES[0])}]: {CLAUSES[0]}\n\n"
        "지정된 사건 핵심 [문장:시작-끝] 구절:\n"
        f"[1:{CORE['start']}-{CORE['end']}] {json.dumps(CORE['quote'], ensure_ascii=False)}\n\n"
    )
    shown = present[1]["content"]
    hidden = absent[1]["content"]
    assert shown.startswith(prefix + target)
    assert hidden == prefix + shown.removeprefix(prefix + target)
    assert hidden.startswith(prefix + "판별할 원문 후보 (ID [문장:시작-끝] 구절):\n")
    assert "고정 원문 후보" not in hidden
    assert "지정된 사건 핵심" not in hidden
    assert "다른 사건이나 별개 고장" not in hidden
    assert "어떤 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다." in hidden
    assert "정답" not in hidden and "검수" not in hidden
    lines = [
        f"{span['id']} [{span['clause_index']}:{span['start']}-{span['end']}] "
        + json.dumps(span["quote"], ensure_ascii=False)
        for span in CANDIDATES
    ]
    assert "\n".join(lines) in hidden
    root = absent_fmt["schema"]
    assert root["required"] == ["labels"] and root["additionalProperties"] is False
    labels_schema = root["properties"]["labels"]
    assert labels_schema["required"] == ["O002", "O001"]
    assert labels_schema["properties"] == {
        "O002": {"enum": ["cue", "not_cue"]},
        "O001": {"enum": ["cue", "not_cue"]},
    }
    assert ARGS == previous
    assert _paired() == [(present, present_fmt), (absent, absent_fmt)]


def test_absent_prompt_independent_of_valid_reference_selection():
    (present, _), (absent, _) = _paired()
    other_core = _span(2, "충전 단자는")
    other_coordinate = (2, 0, len(CLAUSES[1]))
    (other_present, _), (other_absent, _) = _paired(
        (MESSAGE, other_coordinate, other_core, CANDIDATES)
    )
    assert present != other_present
    assert absent == other_absent


def test_source_marker_text_is_never_globally_stripped():
    message = "고정 원문 후보라는 말을 들었어요. 실제 불꽃이 튀었습니다."
    clauses = split_clauses(message)
    quote = "불꽃이 튀었습니다"
    start = clauses[1].index(quote)
    core = {"clause_index": 2, "start": start, "end": start + len(quote), "quote": quote}
    candidate = {"id": "O001", **core}
    (present, _), (absent, _) = _paired((message, (2, 0, len(clauses[1])), core, [candidate]))
    assert "1. 고정 원문 후보라는 말을 들었어요." in present[1]["content"]
    assert "1. 고정 원문 후보라는 말을 들었어요." in absent[1]["content"]
    assert absent[1]["content"].count("고정 원문 후보") == 1


@pytest.mark.parametrize("arm", ablation.ARMS)
def test_strict_decode_preserves_candidate_order_and_rejects_invalid_labels(arm):
    good = '{"labels":{"O001":"not_cue","O002":"cue"}}'
    assert ablation.decode(arm, good, *ARGS) == {
        "status": "ok",
        "labels": {"O002": "cue", "O001": "not_cue"},
    }
    assert list(ablation.decode(arm, good, *ARGS)["labels"]) == ["O002", "O001"]
    cases = (
        '{"labels":{"O001":"not_cue","O002":"cue"},"extra":0}',
        '{"labels":{"O001":"not_cue"}}',
        '{"labels":{"O001":"not_cue ","O002":"cue"}}',
        '{"labels":{"O001":"not_cue","O002":"cue","O003":"not_cue"}}',
        '{"labels":{"O001":"not_cue","O002":"cue","O002":"cue"}}',
        '{"labels":{"O001":true,"O002":"cue"}}',
        '{"labels":{"O001":NaN,"O002":"cue"}}',
    )
    for invalid in cases:
        actual = ablation.decode(arm, invalid, *ARGS)
        assert actual == oracle.decode("presence", invalid, *ARGS)
        assert actual["status"] != "ok" and actual["labels"] == {}


@pytest.mark.parametrize("arm", ablation.ARMS)
@pytest.mark.parametrize("failure", ["truth", "anchor", "core", "candidate", "duplicate", "bool"])
def test_both_arms_validate_source_provenance_even_when_anchor_is_hidden(arm, failure):
    message, coordinate, core, candidates = deepcopy(ARGS)
    if failure == "truth":
        candidates[0]["expected"] = "cue"
    elif failure == "anchor":
        coordinate = (1, 0, CORE["start"])
    elif failure == "core":
        core["quote"] = "바뀐 문구"
    elif failure == "candidate":
        candidates[0]["quote"] = "바뀐 문구"
    elif failure == "duplicate":
        candidates = (*candidates, candidates[0])
    else:
        candidates[0]["clause_index"] = True
    args = message, coordinate, core, candidates
    with pytest.raises(ValueError):
        ablation.build_request(arm, *args)
    with pytest.raises(ValueError):
        ablation.decode(arm, '{"labels":{}}', *args)


@pytest.mark.parametrize("arm", ["presence", "anchor", "anchor_present ", None, True])
def test_invalid_arms_reject(arm):
    with pytest.raises(ValueError, match="unknown anchor ablation arm"):
        ablation.build_request(arm, *ARGS)
    with pytest.raises(ValueError, match="unknown anchor ablation arm"):
        ablation.decode(arm, '{"labels":{}}', *ARGS)


def test_fails_closed_on_changed_oracle_source_message(monkeypatch):
    original = oracle.build_request

    def mutated(*args):
        messages, fmt = original(*args)
        messages[1]["content"] += "변경된 지시"
        return messages, fmt

    monkeypatch.setattr(oracle, "build_request", mutated)
    with pytest.raises(ValueError, match="oracle presence source blocks differ"):
        ablation.build_request("anchor_absent", *ARGS)
