"""Lossless repairs before domain validation. Never infer an action or user value."""

from collections.abc import Collection
from typing import Any

from llm.structured_output import require_exact_keys


def complete_nullable_keys(
    data: dict[str, Any], *, expected: Collection[str], nullable: Collection[str]
) -> dict[str, Any]:
    """Only explicitly omittable keys can be restored. Never discard extra keys."""
    missing = set(expected).difference(data)
    if not missing.issubset(nullable):
        require_exact_keys(data, expected)
    candidate = data | dict.fromkeys(missing)
    require_exact_keys(candidate, expected)
    return candidate
