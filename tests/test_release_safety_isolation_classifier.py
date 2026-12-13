from __future__ import annotations

import json
import string
from unittest.mock import Mock

import pytest

from experiments.release_safety_isolation.classifier import (
    DECISIONS,
    build_classifier_schema,
    classify,
    parse_classification,
)
from llm.errors import AIProviderExecutionError, AIResponseValidationError


@pytest.mark.parametrize(
    ("decision", "utterance", "evidence", "source_evidence"),
    [
        ("current_actual", "기기에서 불꽃이 발생했어요.", "불꽃이 발생했어요", "기기"),
        ("current_actual", "전원을 끄는데 뜨거웠어요.", "뜨거웠어요", None),
        ("other_actual", "옆의 충전기에 연기가 납니다.", "연기가 납니다", "옆의 충전기"),
        ("explicit_none", "이 제품은 이상 발열이 없어요.", "이상 발열이 없어요", "이 제품"),
        ("hypothetical", "혹시 연기가 나면 어떡하죠?", "연기가 나면", None),
        ("uncertain", "냄새 출처를 모르겠습니다.", "냄새 출처를 모르겠습니다", None),
        ("unmentioned", "전원 버튼이 멈췄어요.", None, None),
    ],
)
def test_parse_exact_current_quotes(decision, utterance, evidence, source_evidence):
    payload = {"decision": decision, "evidence": evidence, "source_evidence": source_evidence}
    assert parse_classification(json.dumps(payload, ensure_ascii=False), utterance) == payload


@pytest.mark.parametrize(
    "raw",
    [
        '{"decision":"other_actual","evidence":"불꽃","source_evidence":null}',
        '{"decision":"other_actual","evidence":"불꽃","source_evidence":"없는 출처"}',
        '{"decision":"current_actual","evidence":"요약된 불꽃","source_evidence":null}',
        '{"decision":"current_actual","evidence":"  ","source_evidence":null}',
        '{"decision":"current_actual","evidence":null,"source_evidence":null}',
        '{"decision":"current_actual","evidence":true,"source_evidence":null}',
        '{"decision":"current_actual","evidence":"불꽃","source_evidence":1}',
        '{"decision":"unmentioned","evidence":"불꽃","source_evidence":null}',
        '{"decision":"unmentioned","evidence":null,"source_evidence":"옆 기기"}',
        '{"decision":"safe","evidence":null,"source_evidence":null}',
        '{"decision":"uncertain","evidence":"불꽃"}',
        '{"decision":"uncertain","evidence":"불꽃","source_evidence":null,"extra":0}',
        '{"decision":"uncertain","decision":"current_actual","evidence":"불꽃","source_evidence":null}',
        "[]",
        '{"decision":"uncertain",',
    ],
)
def test_invalid_classification_fails_closed(raw):
    with pytest.raises(AIResponseValidationError):
        parse_classification(raw, "옆 기기에 불꽃이 나타납니다.")


def test_previous_user_turn_is_reference_only_and_prior_fields_not_sent():
    completion = Mock(
        return_value=json.dumps(
            {"decision": "current_actual", "evidence": "연기가 납니다", "source_evidence": None},
            ensure_ascii=False,
        )
    )
    result = classify(
        "연기가 납니다.",
        [
            {"role": "user", "text": "초음파 세척기 수리를 원합니다."},
            {"role": "assistant", "text": "ASSISTANT_MARKER"},
        ],
        {"product_type": "CORRUPTED_STATE_MARKER", "safety_status": "safety_issue"},
        completion,
    )
    assert result["decision"] == "current_actual"
    stage, messages, schema = completion.call_args.args
    assert stage == "safety"
    rendered = json.dumps(messages, ensure_ascii=False)
    assert "초음파 세척기 수리를 원합니다." in rendered
    assert "연기가 납니다." in rendered
    assert "ASSISTANT_MARKER" not in rendered
    assert "CORRUPTED_STATE_MARKER" not in rendered
    assert schema == build_classifier_schema()
    completion.assert_called_once()


def test_cannot_use_prior_user_quote_as_current_evidence():
    completion = Mock(
        return_value=json.dumps(
            {"decision": "current_actual", "evidence": "연기가 납니다", "source_evidence": None},
            ensure_ascii=False,
        )
    )
    with pytest.raises(AIResponseValidationError):
        classify(
            "모델명 확인했습니다.",
            [{"role": "user", "text": "연기가 납니다"}],
            {},
            completion,
        )


def test_provider_error_is_not_downgraded_to_unmentioned():
    error = AIProviderExecutionError("provider failed")
    with pytest.raises(AIProviderExecutionError) as exc:
        classify("기기에서 연기가 납니다.", [], {}, Mock(side_effect=error))
    assert exc.value is error


def test_blank_utterance_rejected_before_generation():
    completion = Mock()
    with pytest.raises(AIResponseValidationError):
        classify("   ", [], {}, completion)
    completion.assert_not_called()


def test_schema_forbids_missing_source_for_other_and_nonnull_for_unmentioned():
    schema = build_classifier_schema()
    branches = {b["properties"]["decision"]["enum"][0]: b for b in schema["anyOf"]}
    assert tuple(branches) == DECISIONS
    assert all(
        set(b["required"]) == {"decision", "evidence", "source_evidence"} for b in branches.values()
    )
    assert all(b["additionalProperties"] is False for b in branches.values())
    assert branches["other_actual"]["properties"]["source_evidence"]["type"] == "string"
    assert branches["unmentioned"]["properties"]["source_evidence"]["type"] == "null"
    assert branches["unmentioned"]["properties"]["evidence"]["type"] == "null"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"decision": "current_actual", "evidence": "불꽃 발생", "source_evidence": None}, True),
        (
            {
                "decision": "other_actual",
                "evidence": "연기가 납니다",
                "source_evidence": "옆 충전기",
            },
            True,
        ),
        ({"decision": "unmentioned", "evidence": None, "source_evidence": None}, True),
        ({"decision": "other_actual", "evidence": "연기가 납니다", "source_evidence": None}, False),
        ({"decision": "unmentioned", "evidence": "발열", "source_evidence": None}, False),
        ({"decision": "current_actual", "evidence": None, "source_evidence": None}, False),
    ],
)
def test_lmfe_character_parser_schema_acceptance(payload, expected):
    lmfe = pytest.importorskip("lmformatenforcer")
    raw = json.dumps(payload, ensure_ascii=False)
    alphabet = "".join(dict.fromkeys(string.printable + raw))
    parser = lmfe.JsonSchemaParser(
        build_classifier_schema(), config=lmfe.CharacterLevelParserConfig(alphabet=alphabet)
    )
    for char in raw:
        if char not in parser.get_allowed_characters():
            assert not expected
            return
        parser = parser.add_character(char)
    assert parser.can_end() is expected
