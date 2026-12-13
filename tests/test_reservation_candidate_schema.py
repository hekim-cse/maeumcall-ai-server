"""Current-turn typed candidate masking checks, no real model execution."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.release_schema_constraint.reservation_candidate_schema import (
    mask_collection_schema,
    typed_source_candidates,
)
from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    grounding_checks,
)
from experiments.release_schema_constraint.schema import _FLAT, build_schema


def _branches(schema):
    return schema.get("anyOf", [schema])


def _action(branch):
    return branch["properties"]["user_action"]["enum"][0]


def _by_action(schema, action):
    return next(branch for branch in _branches(schema) if _action(branch) == action)


def _assert_masked_nullable(property_shape, original_shape, candidates):
    assert property_shape == (original_shape if candidates else {"type": "null"})


@pytest.mark.parametrize(
    ("field", "message", "required"),
    [
        ("date", "2027년 3월 9일로요.", {"2027-03-09", "2027년 3월 9일"}),
        ("date", "2027-03-09로요.", {"2027-03-09", "2027년 3월 9일"}),
        ("time", "저녁 8시로요.", {"저녁 8시", "20:00", "오후 8시"}),
        ("start_time", "오후 1시 30분에요.", {"13:30", "오후 1시 30분"}),
        ("time", "00:00로요.", {"00:00", "오전 12시"}),
        ("party_size", "다섯 명입니다.", {"다섯 명", "5명", "5"}),
        ("duration", "한 시간 이용해요.", {"한 시간", "60분", "1시간"}),
        ("duration", "90분 이용할게요.", {"90분", "1시간 30분"}),
        ("duration", "오후 4시 30분에 30분 이용해요.", {"30분"}),
    ],
)
def test_candidates_are_unique_source_equivalent_renderings(field, message, required):
    candidates = typed_source_candidates(field, message)
    assert set(candidates) == required
    assert len(candidates) == len(set(candidates))
    assert typed_source_candidates(field, message) == candidates
    for candidate in candidates:
        assert grounding_checks(
            message, {"user_action": "continue_collecting", field: candidate}
        ) == {field: "supported"}


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("date", "내일로요."),
        ("date", "2027년 2월 30일로요."),
        ("date", "2027년 3월 9일 혹은 2027년 3월 10일로요."),
        ("time", "오후 4시 말고 오후 5시로요."),
        ("time", "오후 4시쯤 가능할까요?"),
        ("time", "오후 4시나 5시로요."),
        ("party_size", "이름은 가상 예약자입니다."),
        ("party_size", "세 명 아니면 네 명입니다."),
        ("duration", "4시 30분에요."),
        ("duration", "한 시간 반 이용하려고요."),
    ],
)
def test_unsupported_or_ambiguous_source_has_no_nonnull_candidates(field, message):
    assert typed_source_candidates(field, message) == []


@pytest.mark.parametrize(
    ("operation", "state"),
    [
        ("hospital_extraction", "greeting"),
        ("restaurant_extraction", "collecting_reservation_info"),
        ("hair_salon_extraction", "greeting"),
        ("study_room_extraction", "collecting_reservation_info"),
    ],
)
def test_mask_narrows_native_collection_only_and_does_not_mutate(operation, state):
    schema = build_schema(operation, state, conditioned=True)
    original = deepcopy(schema)
    message = "2027년 3월 9일 오후 2시로요. 이름은 가상 예약자입니다."
    masked = mask_collection_schema(schema, message)

    assert schema == original
    collect = _by_action(masked, "continue_collecting")["properties"]
    old_collect = _by_action(original, "continue_collecting")["properties"]
    for key, shape in old_collect.items():
        if key not in TYPED_FIELDS or shape == {"type": "null"}:
            assert collect[key] == shape
        else:
            _assert_masked_nullable(collect[key], shape, typed_source_candidates(key, message))
    for branch in _branches(original):
        if _action(branch) != "continue_collecting":
            assert _by_action(masked, _action(branch)) == branch


def test_native_null_only_not_broadened_and_native_enum_preserved():
    schema = deepcopy(
        _by_action(
            build_schema("restaurant_extraction", "greeting", conditioned=True),
            "continue_collecting",
        )
    )
    schema["properties"]["date"] = {"type": "null"}
    schema["properties"]["party_size"] = {
        "anyOf": [{"type": "string", "enum": ["3명", "4명"]}, {"type": "null"}]
    }
    result = mask_collection_schema(schema, "2027년 3월 9일 세 명으로요.")
    assert result["properties"]["date"] == {"type": "null"}
    assert result["properties"]["party_size"] == schema["properties"]["party_size"]
    no_evidence = mask_collection_schema(schema, "이름은 가상 예약자입니다.")
    assert no_evidence["properties"]["party_size"] == {"type": "null"}


def test_confirmation_control_branches_are_untouched():
    schema = build_schema("hospital_extraction", "confirming_info", conditioned=True)
    assert mask_collection_schema(schema, "2027년 3월 9일로요.") == schema


def test_mixed_actions_and_nonnullable_fields_fail_closed():
    mixed = build_schema("hospital_extraction", "greeting", conditioned=False)
    with pytest.raises(ValueError, match="exactly one action"):
        mask_collection_schema(mixed, "2027년 3월 9일로요.")
    single = deepcopy(
        _by_action(
            build_schema("hospital_extraction", "greeting", conditioned=True), "continue_collecting"
        )
    )
    single["properties"]["date"] = {"type": "string"}
    with pytest.raises(ValueError, match="nullable typed collection"):
        mask_collection_schema(single, "이름은 가상 예약자입니다.")


def _accepted(schema, value):
    pytest.importorskip("lmformatenforcer")
    from lmformatenforcer import CharacterLevelParserConfig, JsonSchemaParser
    from lmformatenforcer.consts import COMPLETE_ALPHABET

    payload = json.dumps(value, ensure_ascii=False)
    config = CharacterLevelParserConfig(
        alphabet="".join(dict.fromkeys(COMPLETE_ALPHABET + payload))
    )
    parser = JsonSchemaParser(schema, config=config)
    for character in payload:
        if character not in parser.get_allowed_characters():
            return False
        parser = parser.add_character(character)
    return parser.can_end()


def test_real_lmfe_parser_masks_missing_source_but_preserves_native_value_shape():
    operation = "study_room_extraction"
    message = "세 명이 한 시간 이용할 예정입니다. 예약자는 가상 예약자입니다."
    masked = mask_collection_schema(
        build_schema(operation, "collecting_reservation_info", conditioned=True), message
    )
    base = dict(_FLAT[operation].defaults)
    base.update(user_action="continue_collecting", user_name="가상 예약자")
    valid = {**base, "party_size": "3명", "duration": "60분"}

    assert _accepted(masked, valid)
    assert _accepted(masked, base)  # supplying candidates never forces the model to fill
    assert _accepted(masked, dict(_FLAT[operation].defaults))  # unknown untouched
    # Presence gate cannot verify values; the post-generation gate still must.
    wrong = {**valid, "party_size": "1명", "duration": "2시간"}
    assert _accepted(masked, wrong)
    assert grounding_checks(message, wrong)["party_size"] == "unsupported"
    assert grounding_checks(message, wrong)["duration"] == "unsupported"
    assert not _accepted(masked, {**valid, "date": "2027-03-22"})
    assert not _accepted(masked, {**valid, "start_time": "14:00"})


def test_real_cached_kanana_tokenizer_allows_grounded_output():
    pytest.importorskip("lmformatenforcer")
    pytest.importorskip("transformers")
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data
    from transformers import AutoTokenizer

    from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn

    cache = (
        Path.home()
        / ".cache/huggingface/hub/models--kakaocorp--kanana-1.5-2.1b-instruct-2505/snapshots"
        / "7df4bc35ccd610e451809d7106e1c3cf82bfd44c"
    )
    if not (cache / "tokenizer.json").is_file():
        pytest.skip("Pinned local Kanana tokenizer unavailable")
    tokenizer = AutoTokenizer.from_pretrained(str(cache), local_files_only=True)
    data = build_token_enforcer_tokenizer_data(tokenizer)
    operation = "restaurant_extraction"
    schema = mask_collection_schema(
        build_schema(operation, "greeting", conditioned=True), "다섯 명인데 저녁 8시로요."
    )
    result = dict(_FLAT[operation].defaults)
    result.update(user_action="continue_collecting", party_size="다섯 명", time="저녁 8시")
    payload = json.dumps(result, ensure_ascii=False)
    enforcer = build_hangul_complete_prefix_fn(schema, data).token_enforcer
    prompt_token = tokenizer.bos_token_id
    if prompt_token is None:
        prompt_token = tokenizer.eos_token_id
    sequence = [prompt_token]
    for token in tokenizer.encode(payload, add_special_tokens=False):
        assert token in enforcer.get_allowed_tokens(sequence).allowed_tokens
        sequence.append(token)
    assert tokenizer.eos_token_id in enforcer.get_allowed_tokens(sequence).allowed_tokens
    assert enforcer.prefix_states[tuple(sequence)].parser.can_end()
