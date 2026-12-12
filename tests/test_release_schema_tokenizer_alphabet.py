"""Offline parser/tokenizer regression for LMFE 0.11.3, no model weights loaded."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from experiments.release_schema_constraint.alphabet import (
    build_alphabet_prefix_fn,
    configured_json_parser,
)

SCHEMA = {
    "type": "object",
    "properties": {
        "fields": {
            "type": "object",
            "properties": {"value": {"type": "string", "minLength": 1, "maxLength": 1000}},
            "required": ["value"],
            "additionalProperties": False,
        }
    },
    "required": ["fields"],
    "additionalProperties": False,
}


def test_parser_initializes_cached_alphabet_before_enforcer_creation():
    pytest.importorskip("lmformatenforcer")
    from lmformatenforcer import JsonSchemaParser
    from lmformatenforcer.consts import COMPLETE_ALPHABET

    data = SimpleNamespace(tokenizer_alphabet=COMPLETE_ALPHABET + "가나다")
    old = JsonSchemaParser(SCHEMA)
    new = configured_json_parser(SCHEMA, data)
    assert "가" not in old.context.alphabet_without_quotes
    assert "가" in new.context.alphabet_without_quotes
    for char in '{"fields":{"value":"가나다"}}':
        assert char in new.get_allowed_characters()
        new = new.add_character(char)
    assert new.can_end()


def test_invalid_tokenizer_alphabet_rejected():
    pytest.importorskip("lmformatenforcer")
    with pytest.raises(ValueError, match="nonempty string"):
        configured_json_parser(SCHEMA, SimpleNamespace(tokenizer_alphabet=""))


@pytest.fixture(scope="module")
def kanana_tokenizer_data():
    """Use the existing pinned HF cache only; skip in offline CI without it."""
    pytest.importorskip("lmformatenforcer")
    pytest.importorskip("transformers")
    from lmformatenforcer.integrations.transformers import build_token_enforcer_tokenizer_data
    from transformers import AutoTokenizer

    cache = (
        Path.home()
        / ".cache/huggingface/hub/models--kakaocorp--kanana-1.5-2.1b-instruct-2505/snapshots"
        / "7df4bc35ccd610e451809d7106e1c3cf82bfd44c"
    )
    if not (cache / "tokenizer.json").is_file():
        pytest.skip("Pinned local Kanana tokenizer unavailable")
    tokenizer = AutoTokenizer.from_pretrained(str(cache), local_files_only=True)
    return tokenizer, build_token_enforcer_tokenizer_data(tokenizer)


@pytest.mark.parametrize("value_prefix", ["가", "나", "다"])
def test_kanana_partial_korean_text_cannot_end_early(kanana_tokenizer_data, value_prefix):
    from lmformatenforcer import JsonSchemaParser
    from lmformatenforcer.integrations.transformers import (
        build_transformers_prefix_allowed_tokens_fn,
    )

    tokenizer, data = kanana_tokenizer_data
    incomplete = '{"fields":{"value":"' + value_prefix
    ids = tokenizer.encode(incomplete, add_special_tokens=False)
    prompt_token = tokenizer.bos_token_id
    if prompt_token is None:
        prompt_token = tokenizer.eos_token_id
    old = build_transformers_prefix_allowed_tokens_fn(data, JsonSchemaParser(SCHEMA)).token_enforcer
    new = build_alphabet_prefix_fn(SCHEMA, data).token_enforcer
    outcomes = []
    for enforcer in (old, new):
        sequence = [prompt_token]
        for token in ids:
            allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
            assert token in allowed
            sequence.append(token)
        allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
        parser = enforcer.prefix_states[tuple(sequence)].parser
        outcomes.append((parser.can_end(), tokenizer.eos_token_id in allowed))
    # Same pinned tokenizer and schema; only the initial alphabet differs.
    assert outcomes == [(True, True), (False, False)]


def test_hangul_alphabet_extension_is_deterministic_and_does_not_modify_original():
    from experiments.release_schema_constraint.alphabet import hangul_complete_tokenizer_data

    original = SimpleNamespace(tokenizer_alphabet="가a", tokenizer_tree=object())
    extended = hangul_complete_tokenizer_data(original)
    assert original.tokenizer_alphabet == "가a"
    assert extended.tokenizer_tree is original.tokenizer_tree
    assert "눌" in extended.tokenizer_alphabet and "꽃" in extended.tokenizer_alphabet
    assert len(set(extended.tokenizer_alphabet)) == len(extended.tokenizer_alphabet)
    assert (
        hangul_complete_tokenizer_data(extended).tokenizer_alphabet == extended.tokenizer_alphabet
    )


@pytest.mark.parametrize("value", ["눌", "꽃", "덟"])
def test_kanana_split_byte_korean_prefix_and_completion(kanana_tokenizer_data, value):
    from experiments.release_schema_constraint.alphabet import build_hangul_complete_prefix_fn

    tokenizer, data = kanana_tokenizer_data
    assert value not in data.tokenizer_alphabet
    incomplete = '{"fields":{"value":"' + value
    prefix_ids = tokenizer.encode(incomplete, add_special_tokens=False)
    suffix_ids = tokenizer.encode('"}}', add_special_tokens=False)
    prompt_token = tokenizer.bos_token_id
    if prompt_token is None:
        prompt_token = tokenizer.eos_token_id
    old = build_alphabet_prefix_fn(SCHEMA, data).token_enforcer
    new = build_hangul_complete_prefix_fn(SCHEMA, data).token_enforcer
    outcomes = []
    for enforcer in (old, new):
        sequence = [prompt_token]
        for token in prefix_ids:
            assert token in enforcer.get_allowed_tokens(sequence).allowed_tokens
            sequence.append(token)
        allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
        parser = enforcer.prefix_states[tuple(sequence)].parser
        outcomes.append((parser.can_end(), tokenizer.eos_token_id in allowed))
        if enforcer is new:
            for token in suffix_ids:
                assert token in enforcer.get_allowed_tokens(sequence).allowed_tokens
                sequence.append(token)
            allowed = enforcer.get_allowed_tokens(sequence).allowed_tokens
            assert tokenizer.eos_token_id in allowed
            assert enforcer.prefix_states[tuple(sequence)].parser.can_end()
            assert tokenizer.decode(sequence[1:], skip_special_tokens=True) == incomplete + '"}}'
    assert outcomes == [(True, True), (False, False)]
