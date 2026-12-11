"""Source-only prompt and strict decision decoder regressions; no live inference."""

import json

import pytest

from experiments.as_safety_v2.semantic_occurrence_diagnostic import (
    OCCURRENCE_DECISIONS,
    SEMANTIC_DECISIONS,
    build_request,
    decode,
)

MESSAGE = "연기가 났다고 생각했어요. 감전된 일은 없어요. 수리는 어떻게 하나요?"
NEGATED = (2, 0, len("감전된 일은 없어요"))


@pytest.mark.parametrize(
    "stage,options", [("semantic", SEMANTIC_DECISIONS), ("occurrence", OCCURRENCE_DECISIONS)]
)
def test_fixed_source_only_and_schema(stage, options):
    messages, schema = build_request(stage, MESSAGE, NEGATED)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert (
        "번호 문장:\n1. 연기가 났다고 생각했어요.\n2. 감전된 일은 없어요.\n3. 수리는 어떻게 하나요?"
        in messages[1]["content"]
    )
    assert (
        f"고정 원문 후보 [문장 2, 시작 0, 끝 {NEGATED[2]}]: 감전된 일은 없어요"
        in messages[1]["content"]
    )
    assert "후보 경계를 수정하지" in messages[1]["content"]
    assert schema == {
        "type": "object",
        "properties": {"decision": {"enum": list(options)}},
        "required": ["decision"],
        "additionalProperties": False,
    }
    assert build_request(
        stage, MESSAGE, {"clause_index": NEGATED[0], "start": NEGATED[1], "end": NEGATED[2]}
    ) == (messages, schema)


def test_semantic_prompt_distinguishes_partial_from_no_event_or_occurrence():
    messages, _ = build_request("semantic", MESSAGE, NEGATED)
    content = messages[1]["content"]
    assert "가정, 부정" in content
    assert "현상의 일부만 잘라" in content
    assert "insufficient는 실제 사건이 없다는 뜻이 아닙니다" in content
    assert "발생 상태 자체" in content
    assert "sufficient는 의미상" in content


def test_occurrence_prompt_distinguishes_mention_uncertainty_and_abstention():
    messages, _ = build_request("occurrence", MESSAGE, NEGATED)
    content = messages[1]["content"]
    assert "실제 발생했다고 보고한 사건" in content
    assert "발생하지 않았다고 부정" in content
    assert "언급했다는 사실만으로 실제 발생을 단정하지" in content
    assert "명시적으로 발생이 불확실하다는 진술은 abstain이 아니라 uncertain" in content
    assert "일반 고장·수리 요청만 있는 후보를 실제 위험 사건으로 바꾸지" in content


def test_coordinate_anchors_repeated_text_not_first_occurrence():
    text = "연기가 났어요. 연기가 났어요."
    messages, _ = build_request("semantic", text, (2, 0, 3))
    assert "고정 원문 후보 [문장 2, 시작 0, 끝 3]: 연기가" in messages[1]["content"]


@pytest.mark.parametrize(
    "coordinate",
    [
        (0, 0, 2),
        (-1, 0, 2),
        (4, 0, 2),
        (1, -1, 2),
        (1, 1, 1),
        (1, 2, 1),
        (1, 0, 900),
        (True, 0, 2),
        (1, 0, 2.0),
        (1, 0),
        {"clause_index": 1, "start": 0, "end": 2, "occurrence_status": "observed"},
        {"clause_index": 1, "start": 0, "end": 2, "semantic_label": "sufficient"},
    ],
)
def test_bad_coordinates_including_label_bearing_mapping_rejected(coordinate):
    with pytest.raises(ValueError, match="coordinate"):
        build_request("semantic", MESSAGE, coordinate)


def test_blank_coordinate_and_unknown_stage_rejected():
    with pytest.raises(ValueError, match="coordinate"):
        build_request("semantic", "연기 냄새", (1, 2, 3))
    with pytest.raises(ValueError, match="stage"):
        build_request("unknown", MESSAGE, NEGATED)
    with pytest.raises(ValueError, match="stage"):
        decode("unknown", '{"decision":"observed"}')


@pytest.mark.parametrize(
    "stage,decision",
    [
        *(("semantic", choice) for choice in SEMANTIC_DECISIONS),
        *(("occurrence", choice) for choice in OCCURRENCE_DECISIONS),
    ],
)
def test_valid_decision(stage, decision):
    assert decode(stage, json.dumps({"decision": decision})) == {
        "status": "ok",
        "decision": decision,
    }


@pytest.mark.parametrize(
    "stage,raw,status",
    [
        ("semantic", "", "invalid_json"),
        ("semantic", " ", "invalid_json"),
        ("semantic", "{", "invalid_json"),
        ("semantic", None, "response_type_invalid"),
        ("semantic", "[]", "decision_fields_invalid"),
        ("semantic", "{}", "decision_fields_invalid"),
        ("semantic", '{"decision":"sufficient","extra":true}', "decision_fields_invalid"),
        ("semantic", '{"decision":""}', "decision_value_invalid"),
        ("semantic", '{"decision":" sufficient"}', "decision_value_invalid"),
        ("semantic", '{"decision":null}', "decision_value_invalid"),
        ("semantic", '{"decision":false}', "decision_value_invalid"),
        ("semantic", '{"decision":"observed"}', "decision_value_invalid"),
        ("occurrence", '{"decision":"sufficient"}', "decision_value_invalid"),
        ("occurrence", '{"decision":"unknown"}', "decision_value_invalid"),
        ("occurrence", '{"decision":"observed","decision":"abstain"}', "duplicate_key"),
        ("occurrence", '{"decision":NaN}', "nonfinite_number"),
        ("occurrence", '{"decision":1e400}', "nonfinite_number"),
        ("occurrence", '{"decision":"observed","extra":[1e400]}', "nonfinite_number"),
    ],
)
def test_invalid_answers_never_become_semantic_or_abstention_decisions(stage, raw, status):
    assert decode(stage, raw) == {"status": status, "decision": None}
