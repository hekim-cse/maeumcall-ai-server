"""Tokenizer alphabet adapter for the pinned LM Format Enforcer diagnostic.

LMFE 0.11.3 snapshots the JSON free-text alphabet during parser construction.
Passing the tokenizer alphabet only later via TokenEnforcer leaves that
snapshot stale and can prematurely permit EOS on non-ASCII text.
"""

from __future__ import annotations

from typing import Any


def configured_json_parser(schema: dict[str, Any], tokenizer_data: Any) -> Any:
    """Construct the JSON parser with the runtime tokenizer's actual alphabet."""
    from lmformatenforcer import CharacterLevelParserConfig, JsonSchemaParser

    alphabet = tokenizer_data.tokenizer_alphabet
    if not isinstance(alphabet, str) or not alphabet:
        raise ValueError("LMFE tokenizer alphabet must be a nonempty string")
    return JsonSchemaParser(schema, config=CharacterLevelParserConfig(alphabet=alphabet))


def build_alphabet_prefix_fn(schema: dict[str, Any], tokenizer_data: Any) -> Any:
    """Create a fresh tokenizer-aware parser and prefix function per generation."""
    from lmformatenforcer.integrations.transformers import (
        build_transformers_prefix_allowed_tokens_fn,
    )

    return build_transformers_prefix_allowed_tokens_fn(
        tokenizer_data, configured_json_parser(schema, tokenizer_data)
    )


# Hangul syllables, modern/archaic Jamo, compatibility Jamo, extended A/B.
# This addresses Korean byte-fragment reconstruction, not all Unicode scripts.
_HANGUL_RANGES = (
    (0x1100, 0x11FF),
    (0x3130, 0x318F),
    (0xA960, 0xA97F),
    (0xAC00, 0xD7A3),
    (0xD7B0, 0xD7FF),
)


def hangul_complete_tokenizer_data(tokenizer_data: Any) -> Any:
    """Copy preprocessing metadata with a deterministic Hangul alphabet extension.

    LMFE derives its alphabet from singleton decoded tokens only. Byte-level
    token fragments can reconstruct Korean syllables absent from that alphabet.
    The token tree itself stays shared; only the alphabet string is replaced.
    """
    from copy import copy

    alphabet = tokenizer_data.tokenizer_alphabet
    if not isinstance(alphabet, str) or not alphabet:
        raise ValueError("LMFE tokenizer alphabet must be a nonempty string")
    complete = copy(tokenizer_data)
    hangul = "".join(
        chr(value) for first, last in _HANGUL_RANGES for value in range(first, last + 1)
    )
    complete.tokenizer_alphabet = "".join(dict.fromkeys(alphabet + hangul))
    return complete


def hangul_complete_json_parser(schema: dict[str, Any], tokenizer_data: Any) -> Any:
    """Construct a parser with complete Hangul before prefix-function creation.

    Caller must also pass extended tokenizer data to the enforcer: it resets
    parser configuration from that data. Prefer build_hangul_complete_prefix_fn.
    """
    return configured_json_parser(schema, hangul_complete_tokenizer_data(tokenizer_data))


def build_hangul_complete_prefix_fn(schema: dict[str, Any], tokenizer_data: Any) -> Any:
    """Keep parser initialization and enforcer configuration in agreement."""
    from lmformatenforcer.integrations.transformers import (
        build_transformers_prefix_allowed_tokens_fn,
    )

    complete = hangul_complete_tokenizer_data(tokenizer_data)
    return build_transformers_prefix_allowed_tokens_fn(
        complete, configured_json_parser(schema, complete)
    )
