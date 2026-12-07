import json

import pytest

from experiments.as_safety_hazard_presence_gate import (
    HAZARD_MENTION,
    ORDINARY,
    STATUSES,
    UNCERTAIN,
    gate_messages,
    gate_schema,
    lexical_gate,
    numbered_clauses,
    validate_gate,
)
from experiments.as_safety_v2.json_contract import ValidationError

MESSAGE = "프린터 연결이 끊겨 접수하고 싶어요. 불꽃이 생긴 적은 없어요."


def test_clause_ids_are_shared_source_order():
    assert numbered_clauses(MESSAGE) == {
        "C001": "프린터 연결이 끊겨 접수하고 싶어요.",
        "C002": "불꽃이 생긴 적은 없어요.",
    }


def test_lexical_gate_retains_negation_and_never_marks_miss_safe():
    assert lexical_gate(MESSAGE) == {"C001": UNCERTAIN, "C002": HAZARD_MENTION}


@pytest.mark.parametrize(
    "mention",
    [
        "냄새가 탄 냄새인지 잘 모르겠어요.",
        "혹시 과열되면 어떻게 하나요?",
        "충전기 쪽에서 스파크가 났습니다.",
        "열감이 없었어요.",
        "피복이 벗겨졌는지 궁금해요.",
        "배터리 변형이 보이지 않았어요.",
    ],
)
def test_lexical_cue_does_not_depend_on_actual_occurrence(mention):
    assert lexical_gate(mention) == {"C001": HAZARD_MENTION}


@pytest.mark.parametrize("ordinary", ["배터리 교환 문의입니다.", "화면이 멈췄습니다."])
def test_lexical_miss_remains_uncertain(ordinary):
    assert lexical_gate(ordinary) == {"C001": UNCERTAIN}


def test_prompt_preserves_exact_numbered_clauses_and_mentions_no_safety_decision():
    messages = gate_messages(MESSAGE)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert all(
        f"{key}: {clause}" in messages[1]["content"]
        for key, clause in numbered_clauses(MESSAGE).items()
    )
    assert "안전하다는 뜻이 아닙니다" in messages[1]["content"]


def test_schema_requires_exact_clause_fields_with_explicit_labels():
    schema = gate_schema(MESSAGE)
    assert schema["type"] == "object"
    assert schema["required"] == ["C001", "C002"]
    assert schema["additionalProperties"] is False
    assert schema["properties"] == {
        key: {"type": "string", "enum": list(STATUSES)} for key in schema["required"]
    }


def test_valid_output_preserves_source_order_not_model_order():
    result = validate_gate('{"C002":"hazard_mention","C001":"ordinary"}', MESSAGE)
    assert result == {"C001": ORDINARY, "C002": HAZARD_MENTION}
    assert list(result) == ["C001", "C002"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {},
        {"C001": ORDINARY},
        {"C001": ORDINARY, "C002": HAZARD_MENTION, "C003": UNCERTAIN},
        {"C001 ": ORDINARY, "C002": HAZARD_MENTION},
        {"C001": ORDINARY, "C002": "hazard_mention "},
        {"C001": ORDINARY, "C002": " hazard_mention"},
        {"C001": ORDINARY, "C002": "\t"},
        {"C001": ORDINARY, "C002": ""},
        {"C001": ORDINARY, "C002": "safe"},
        {"C001": ORDINARY, "C002": True},
        {"C001": ORDINARY, "C002": None},
        [ORDINARY, HAZARD_MENTION],
    ],
)
def test_rejects_invalid_fields_and_exact_enum_violations(bad_payload):
    with pytest.raises(ValidationError):
        validate_gate(json.dumps(bad_payload), MESSAGE)


@pytest.mark.parametrize(
    "raw",
    [
        '{"C001":"ordinary","C001":"uncertain","C002":"hazard_mention"}',
        '{"C001":"ordinary","C002":NaN}',
        '```json\n{"C001":"ordinary","C002":"hazard_mention"}\n```',
    ],
)
def test_rejects_duplicate_keys_nonfinite_and_extra_markup(raw):
    with pytest.raises(ValidationError):
        validate_gate(raw, MESSAGE)


def test_blank_input_rejected_by_shared_splitter():
    with pytest.raises(ValidationError, match="source_text_invalid"):
        gate_schema(" ")
