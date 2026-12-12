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
