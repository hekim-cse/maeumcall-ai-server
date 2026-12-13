from __future__ import annotations

import json
import string
from unittest.mock import Mock

import pytest

from experiments.release_safety_isolation.classifier import DECISIONS
from experiments.release_safety_isolation.indexed_classifier import (
    build_indexed_classifier_schema,
    classify_indexed,
    parse_indexed_classification,
    sentence_candidates,
)
from llm.errors import AIProviderExecutionError, AIResponseValidationError


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "  제품이 M.2 3.5형입니다.\n 옆 충전기에서 연기가 나요!  충전기 맞아요? ",
            {
                "S01": "제품이 M.2 3.5형입니다.",
                "S02": "옆 충전기에서 연기가 나요!",
                "S03": "충전기 맞아요?",
            },
        ),
        ("뜨거웠어요", {"S01": "뜨거웠어요"}),
        ("발열!냄새?", {"S01": "발열!", "S02": "냄새?"}),
        ("전원 고장\r\n\r\n전지 열", {"S01": "전원 고장", "S02": "전지 열"}),
        ("연기가 납니다. 연기가 납니다.", {"S01": "연기가 납니다.", "S02": "연기가 납니다."}),
    ],
)
def test_stable_exact_candidates_cover_current_turn(message, expected):
    candidates = sentence_candidates(message)
    assert candidates == expected == sentence_candidates(message)
    cursor = 0
    for segment in candidates.values():
        start = message.index(segment, cursor)
        assert not message[cursor:start].strip()
        cursor = start + len(segment)
    assert not message[cursor:].strip()


@pytest.mark.parametrize("message", [None, "", " \r\n "])
def test_blank_input_rejected_before_model(message):
    completion = Mock()
    with pytest.raises(AIResponseValidationError):
        classify_indexed(message, [], {}, completion)
    completion.assert_not_called()


MESSAGE = "접수 제품은 화면 고장입니다. 옆 충전기에서 연기가 나요. 위험 여부를 물어봅니다."


@pytest.mark.parametrize(
    ("decision", "evidence_id", "source_id"),
    [
        ("current_actual", "S02", None),  # implicit current source
        ("current_actual", "S02", "S02"),
        ("other_actual", "S02", "S02"),  # same sentence can support both
        ("other_actual", "S03", "S02"),  # structural, not semantic, validity
        ("explicit_none", "S03", None),
        ("hypothetical", "S03", None),
        ("uncertain", "S03", None),
        ("unmentioned", None, None),
    ],
)
def test_valid_ids_map_to_exact_sentence_spans(decision, evidence_id, source_id):
    payload = {"decision": decision, "evidence_id": evidence_id, "source_id": source_id}
    mapped = parse_indexed_classification(json.dumps(payload), MESSAGE)
    candidates = sentence_candidates(MESSAGE)
    assert mapped == {
        "decision": decision,
        "evidence": candidates.get(evidence_id),
        "source_evidence": candidates.get(source_id),
    }


@pytest.mark.parametrize(
    "raw",
    [
        '{"decision":"other_actual","evidence_id":"S02","source_id":null}',
        '{"decision":"other_actual","evidence_id":null,"source_id":"S02"}',
        '{"decision":"other_actual","evidence_id":"S02","source_id":"S99"}',
        '{"decision":"other_actual","evidence_id":"S02","source_id":"옆 충전기"}',
        '{"decision":"current_actual","evidence_id":null,"source_id":null}',
        '{"decision":"current_actual","evidence_id":2,"source_id":null}',
        '{"decision":"current_actual","evidence_id":"S99","source_id":null}',
        '{"decision":"current_actual","evidence_id":"P01","source_id":null}',
        '{"decision":"current_actual","evidence_id":"S01","source_id":true}',
        '{"decision":"unmentioned","evidence_id":"S02","source_id":null}',
        '{"decision":"unmentioned","evidence_id":null,"source_id":"S02"}',
        '{"decision":"safe","evidence_id":null,"source_id":null}',
        '{"decision":"uncertain","evidence_id":"S01"}',
        '{"decision":"uncertain","evidence_id":"S01","source_id":null,"extra":0}',
        '{"decision":"uncertain","evidence_id":"S01","source_id":null,"source_id":"S02"}',
        "[]",
        "not json",
    ],
)
def test_invalid_id_or_contract_fails_closed(raw):
    with pytest.raises(AIResponseValidationError):
        parse_indexed_classification(raw, MESSAGE)


def test_prompt_ids_only_current_turn_no_gold_previous_state_or_ai_history():
    completion = Mock(
        return_value='{"decision":"current_actual","evidence_id":"S01","source_id":null}'
    )
    result = classify_indexed(
        "불꽃이 튀었어요.",
        [
            {"role": "user", "text": "믹서기를 접수합니다. 이전 발화의 문장입니다."},
            {"role": "assistant", "text": "ASSISTANT_MARKER"},
        ],
        {"product_type": "CORRUPTED_STATE_MARKER"},
        completion,
    )
    stage, messages, schema = completion.call_args.args
    assert stage == "safety"
    assert result == {
        "decision": "current_actual",
        "evidence": "불꽃이 튀었어요.",
        "source_evidence": None,
    }
    prompt = messages[1]["content"]
    assert "믹서기를 접수합니다. 이전 발화의 문장입니다." in prompt
    assert '{"S01": "불꽃이 튀었어요."}' in prompt
    assert "S02" not in prompt
    assert "ASSISTANT_MARKER" not in prompt and "CORRUPTED_STATE_MARKER" not in prompt
    assert schema == build_indexed_classifier_schema({"S01": "불꽃이 튀었어요."})
    completion.assert_called_once()


def test_previous_turn_does_not_supply_valid_current_id():
    completion = Mock(
        return_value='{"decision":"current_actual","evidence_id":"S02","source_id":null}'
    )
    with pytest.raises(AIResponseValidationError):
        classify_indexed(
            "모델명이 맞습니다.",
            [{"role": "user", "text": "전자 제품입니다. 연기가 납니다."}],
            {},
            completion,
        )


def test_provider_error_is_not_downgraded_to_unmentioned():
    error = AIProviderExecutionError("provider failed")
    with pytest.raises(AIProviderExecutionError) as caught:
        classify_indexed(MESSAGE, [], {}, Mock(side_effect=error))
    assert caught.value is error


def test_schema_current_candidate_vocabulary_and_required_ids():
    schema = build_indexed_classifier_schema(sentence_candidates(MESSAGE))
    branches = {b["properties"]["decision"]["enum"][0]: b for b in schema["anyOf"]}
    assert tuple(branches) == DECISIONS
    assert all(
        set(b["required"]) == {"decision", "evidence_id", "source_id"} for b in branches.values()
    )
    assert all(b["additionalProperties"] is False for b in branches.values())
    assert branches["other_actual"]["properties"]["source_id"]["enum"] == ["S01", "S02", "S03"]
    assert branches["unmentioned"]["properties"]["source_id"]["type"] == "null"
    assert branches["unmentioned"]["properties"]["evidence_id"]["type"] == "null"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"decision": "current_actual", "evidence_id": "S01", "source_id": None}, True),
        ({"decision": "other_actual", "evidence_id": "S02", "source_id": "S02"}, True),
        ({"decision": "unmentioned", "evidence_id": None, "source_id": None}, True),
        ({"decision": "other_actual", "evidence_id": "S01", "source_id": None}, False),
        ({"decision": "other_actual", "evidence_id": "S01", "source_id": "S99"}, False),
        ({"decision": "unmentioned", "evidence_id": "S01", "source_id": None}, False),
    ],
)
def test_lmfe_constrained_ids_and_nullability(payload, expected):
    lmfe = pytest.importorskip("lmformatenforcer")
    raw = json.dumps(payload)
    parser = lmfe.JsonSchemaParser(
        build_indexed_classifier_schema(sentence_candidates(MESSAGE)),
        config=lmfe.CharacterLevelParserConfig(alphabet=string.printable),
    )
    for char in raw:
        if char not in parser.get_allowed_characters():
            assert not expected
            return
        parser = parser.add_character(char)
    assert parser.can_end() is expected
