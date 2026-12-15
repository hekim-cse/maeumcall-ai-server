"""ON16 varies menu position and serialized absence independently."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint import candidate_evidence_fields as ev
from experiments.release_schema_constraint.evidence_order_fields import (
    NO_EVIDENCE,
    build_messages,
    build_schema,
    parse_response,
)
from experiments.release_schema_constraint.hierarchy_fields import _CRITERIA, fixed_proposals


@pytest.fixture
def case():
    sentences = [
        "쪽지에 null이라고 써 있어요.",
        "환자 성명은 다온입니다.",
        "오후 두 시에 잡아 주세요.",
    ]
    utterance = " ".join(sentences)
    units = [
        {"id": i, "text": s, "start": utterance.index(s), "end": utterance.index(s) + len(s)}
        for i, s in enumerate(sentences, 1)
    ]
    units[0]["gold"] = "MUST_NOT_REACH_MODEL"
    prior = {"department": "안과", "date": "2035-01-01", "time": None, "user_name": None}
    state = "asking_time"
    proposals = fixed_proposals(
        {
            "scenario": "hospital",
            "prior": {"fields": prior, "conversation_state": state},
            "user_message": utterance,
            "proposals": [
                {
                    "field": field,
                    "value": value,
                    "source": {
                        "text": value,
                        "start": utterance.index(value),
                        "end": utterance.index(value) + len(value),
                    },
                }
                for field, value in [("user_name", "다온"), ("time", "오후 두 시")]
            ],
        }
    )
    return ("hospital_extraction", state, prior, utterance, proposals), units


@pytest.mark.parametrize("stage", ["fit", "certainty"])
def test_menu_reversal_and_absence_label_are_orthogonal(case, stage):
    inputs, units = case
    snapshot = deepcopy(case)
    reference = ev.build_messages(*inputs, stage, units=units, select=True)
    original, criterion = reference[1]["content"].rsplit(f"\n{_CRITERIA}\n", 1)
    original_data, original_menu = original.rsplit("\n번호가 붙은 현재 발화 단위:\n", 1)
    for reverse in (False, True):
        for explicit_none in (False, True):
            messages = build_messages(
                *inputs, stage, units=units, reverse=reverse, explicit_none=explicit_none
            )
            context, instructions = messages[1]["content"].rsplit(f"\n{_CRITERIA}\n", 1)
            data, menu = context.rsplit("\n번호가 붙은 현재 발화 단위:\n", 1)
            assert messages[0] == reference[0]
            assert data == original_data
            assert json.loads(menu) == json.loads(original_menu)[:: -1 if reverse else 1]
            assert instructions == (
                criterion.replace("null", '"근거 없음"') if explicit_none else criterion
            )
            assert "MUST_NOT_REACH_MODEL" not in messages[1]["content"]
            assert case == snapshot


@pytest.mark.parametrize("explicit_none", [False, True])
def test_schema_retains_canonical_ids_and_exactly_one_absence_value(case, explicit_none):
    inputs, units = case
    schema = build_schema(inputs[-1], "fit", units=units, reverse=True, explicit_none=explicit_none)
    assert schema == build_schema(
        inputs[-1], "fit", units=units, reverse=False, explicit_none=explicit_none
    )
    assert schema["required"] == ["time", "user_name"]
    for prop in schema["properties"].values():
        assert prop["anyOf"] == [
            {"type": "string", "enum": ["1", "2", "3"]},
            {"type": "string", "enum": [NO_EVIDENCE]} if explicit_none else {"type": "null"},
        ]


@pytest.mark.parametrize("explicit_none", [False, True])
def test_absence_decodes_to_observed_negative_and_other_spellings_fail(case, explicit_none):
    inputs, units = case
    proposals = {"time": inputs[-1]["time"]}
    absent = NO_EVIDENCE if explicit_none else None
    wrong_absent = None if explicit_none else NO_EVIDENCE

    def parse(raw):
        return parse_response(
            raw, proposals, "certainty", units=units, reverse=True, explicit_none=explicit_none
        )

    assert parse(json.dumps({"time": absent})) == ({"time": "0"}, {"time": None})
    assert parse('{"time":"3"}') == ({"time": "1"}, {"time": "3"})
    for invalid in [wrong_absent, "null", "근거없음", "근거 없음 ", "4", 1, False, []]:
        with pytest.raises(ValueError):
            parse(json.dumps({"time": invalid}))
    for invalid in ['{"time":"1","time":"2"}', '{"user_name":"1"}', "{}"]:
        with pytest.raises(ValueError):
            parse(invalid)


@pytest.mark.parametrize("explicit_none", [False, True])
def test_pinned_kanana_tokenizer_can_finish_both_evidence_and_absence(case, explicit_none):
    pytest.importorskip("lmformatenforcer")
    pytest.importorskip("transformers")
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data
    from transformers import AutoTokenizer

    from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn

    snapshot = (
        Path.home()
        / ".cache/huggingface/hub/models--kakaocorp--kanana-1.5-2.1b-instruct-2505/snapshots"
        / "7df4bc35ccd610e451809d7106e1c3cf82bfd44c"
    )
    if not (snapshot / "tokenizer.json").is_file():
        pytest.skip("Pinned local Kanana tokenizer unavailable")
    tokenizer = AutoTokenizer.from_pretrained(str(snapshot), local_files_only=True)
    tokenizer_data = build_token_enforcer_tokenizer_data(tokenizer)
    inputs, units = case
    schema = build_schema(inputs[-1], "fit", units=units, reverse=True, explicit_none=explicit_none)
    enforcer = build_hangul_complete_prefix_fn(schema, tokenizer_data).token_enforcer
    output = json.dumps(
        {"time": "3", "user_name": NO_EVIDENCE if explicit_none else None},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    sequence = [tokenizer.eos_token_id]
    for token in tokenizer.encode(output, add_special_tokens=False):
        allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
        assert tokenizer.eos_token_id not in allowed
        assert token in allowed
        sequence.append(token)
    assert tokenizer.eos_token_id in enforcer.get_allowed_tokens(sequence).allowed_tokens
