"""Frozen baseline and one-factor prompt/decoder regressions; no live inference."""

import copy
import json

import pytest

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.semantic_occurrence_ablation import (
    ARMS_BY_STAGE,
    SEMANTIC_LABELS_KO,
    build_request,
    decode,
)

# Label-like literals in source text detect accidental whole-prompt replacement.
MESSAGE = "sufficient 표시가 떠요. insufficient 또는 abstain도 떠요. 연기가 나지 않았어요."
SPAN = (2, 0, len("insufficient 또는 abstain도 떠요"))


def _answer(value):
    return json.dumps({"decision": value}, ensure_ascii=False)


@pytest.mark.parametrize("stage", ["semantic", "occurrence"])
def test_baseline_is_byte_identical_to_previous_messages_and_schema(stage):
    baseline_messages, baseline_schema = historical.build_request(stage, MESSAGE, SPAN)
    assert build_request(stage, "baseline", MESSAGE, SPAN) == (
        baseline_messages,
        {"type": "json_object", "schema": baseline_schema},
    )


def test_semantic_wording_only_replaces_instruction_labels_and_schema_enum():
    baseline_messages, baseline_format = build_request("semantic", "baseline", MESSAGE, SPAN)
    messages, fmt = build_request("semantic", "wording", MESSAGE, SPAN)
    # The prefix, including the literal English source and fixed quote, is exact.
    original = historical._INSTRUCTIONS["semantic"]
    prefix, suffix = baseline_messages[1]["content"].rsplit(original, 1)
    assert prefix in messages[1]["content"]
    assert prefix.endswith("insufficient 또는 abstain도 떠요\n\n")
    assert "sufficient 표시가 떠요." in prefix
    expected = original.replace("insufficient", "불충분").replace("sufficient", "충분")
    expected = expected.replace("abstain", "보류")
    assert messages == [
        baseline_messages[0],
        {"role": "user", "content": prefix + expected + suffix},
    ]
    expected_format = copy.deepcopy(baseline_format)
    expected_format["schema"]["properties"]["decision"]["enum"] = ["충분", "불충분", "보류"]
    assert fmt == expected_format
    # Prior requests were allocated independently, not mutated by an arm.
    assert baseline_format["schema"]["properties"]["decision"]["enum"] == list(
        historical.SEMANTIC_DECISIONS
    )


def test_enum_reverse_changes_order_only_and_normalized_vocabulary_does_not_change():
    baseline_messages, baseline_format = build_request("semantic", "baseline", MESSAGE, SPAN)
    messages, fmt = build_request("semantic", "enum_reverse", MESSAGE, SPAN)
    assert messages == baseline_messages
    expected = copy.deepcopy(baseline_format)
    expected["schema"]["properties"]["decision"]["enum"].reverse()
    assert fmt == expected
    for label in historical.SEMANTIC_DECISIONS:
        assert decode("semantic", "enum_reverse", _answer(label)) == {
            "status": "ok",
            "decision": label,
        }


def test_json_only_changes_schema_presence_only_with_strict_original_decoder():
    baseline_messages, _ = build_request("semantic", "baseline", MESSAGE, SPAN)
    messages, fmt = build_request("semantic", "json_only", MESSAGE, SPAN)
    assert messages == baseline_messages
    assert fmt == {"type": "json_object"}
    assert decode("semantic", "json_only", '{"decision":"sufficient"}') == {
        "status": "ok",
        "decision": "sufficient",
    }
    assert decode("semantic", "json_only", '{"decision":"sufficient","reason":"x"}') == {
        "status": "decision_fields_invalid",
        "decision": None,
    }


def test_occurrence_contrast_only_appends_generic_instruction_and_keeps_schema():
    baseline_messages, baseline_format = build_request("occurrence", "baseline", MESSAGE, SPAN)
    messages, fmt = build_request("occurrence", "contrast", MESSAGE, SPAN)
    assert fmt == baseline_format
    assert messages[0] == baseline_messages[0]
    old = historical._INSTRUCTIONS["occurrence"]
    prefix, suffix = baseline_messages[1]["content"].rsplit(old, 1)
    modified = messages[1]["content"]
    assert modified.startswith(prefix + old + " ") and modified.endswith(suffix)
    inserted = modified.removeprefix(prefix + old + " ").removesuffix(suffix)
    for marker in ("observed", "nonoccurring", "uncertain", "abstain", "부정", "가정", "과거 위험"):
        assert marker in inserted
    # No candidate-specific examples or reviewed labels/identifiers are added.
    assert "연기" not in inserted and "insufficient" not in inserted
    assert fmt["schema"]["properties"]["decision"]["enum"] == list(historical.OCCURRENCE_DECISIONS)


@pytest.mark.parametrize(
    "stage,arm",
    [(stage, arm) for stage, arms in ARMS_BY_STAGE.items() for arm in arms],
)
def test_source_only_coordinate_fields_and_schema_distribution(stage, arm):
    with pytest.raises(ValueError, match="coordinate fields differ"):
        build_request(
            stage,
            arm,
            MESSAGE,
            {"clause_index": 2, "start": 0, "end": 2, "reference_id": "NOT-A-PROMPT-INPUT"},
        )
    messages, fmt = build_request(stage, arm, MESSAGE, SPAN)
    assert len(messages) == 2
    assert [message["role"] for message in messages] == ["system", "user"]
    assert all(set(message) == {"role", "content"} for message in messages)
    assert "NOT-A-PROMPT-INPUT" not in messages[1]["content"]
    assert (
        f"고정 원문 후보 [문장 2, 시작 0, 끝 {SPAN[2]}]: insufficient 또는 abstain도 떠요"
        in (messages[1]["content"])
    )
    assert fmt["type"] == "json_object"
    if arm != "json_only":
        schema = fmt["schema"]
        assert schema["required"] == ["decision"]
        assert schema["additionalProperties"] is False
        assert set(schema["properties"]) == {"decision"}
        assert len(schema["properties"]["decision"]["enum"]) == len(historical.OPTIONS[stage])


@pytest.mark.parametrize("canonical,korean", SEMANTIC_LABELS_KO.items())
def test_wording_decodes_korean_only_and_normalizes(canonical, korean):
    assert decode("semantic", "wording", _answer(korean)) == {
        "status": "ok",
        "decision": canonical,
    }
    assert decode("semantic", "wording", _answer(canonical)) == {
        "status": "decision_value_invalid",
        "decision": None,
    }
    for arm in ("baseline", "enum_reverse", "json_only"):
        assert decode("semantic", arm, _answer(korean)) == {
            "status": "decision_value_invalid",
            "decision": None,
        }


@pytest.mark.parametrize("arm", ["baseline", "contrast"])
def test_occurrence_decision_taxonomy_shared_across_arms(arm):
    for label in historical.OCCURRENCE_DECISIONS:
        assert decode("occurrence", arm, _answer(label)) == {"status": "ok", "decision": label}


@pytest.mark.parametrize(
    "stage,arm",
    [(stage, arm) for stage, arms in ARMS_BY_STAGE.items() for arm in arms],
)
@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        (" \t\n", "invalid_json"),
        ("{", "invalid_json"),
        ("[]", "decision_fields_invalid"),
        ("{}", "decision_fields_invalid"),
        ('{"decision":"bad","extra":true}', "decision_fields_invalid"),
        ('{"decision":"report"}', "decision_value_invalid"),
        ('{"decision":""}', "decision_value_invalid"),
        ('{"decision":" "}', "decision_value_invalid"),
        ('{"decision":null}', "decision_value_invalid"),
        ('{"decision":true}', "decision_value_invalid"),
        ('{"decision":" ","decision":"other"}', "duplicate_key"),
        ('{"decision":1e400}', "nonfinite_number"),
    ],
)
def test_invalid_responses_never_become_decisions(stage, arm, raw, status):
    assert decode(stage, arm, raw) == {"status": status, "decision": None}


@pytest.mark.parametrize(
    "stage,arm",
    [
        ("semantic", "contrast"),
        ("occurrence", "wording"),
        ("occurrence", "json_only"),
        ("x", "baseline"),
        ("semantic", "other"),
        ("semantic", []),
        (None, "baseline"),
    ],
)
def test_unknown_stage_arm_combinations_are_not_silently_mapped(stage, arm):
    with pytest.raises(ValueError):
        build_request(stage, arm, MESSAGE, SPAN)
    with pytest.raises(ValueError):
        decode(stage, arm, _answer("abstain"))
