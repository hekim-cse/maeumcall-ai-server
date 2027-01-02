"""Lossless repairs before domain validation. Never infer an action or user value."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from llm.structured_output import ActionFieldRule, require_exact_keys, validate_action_field_delta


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


@dataclass(frozen=True)
class ActionScope:
    """Intersect state-specific actions with the fields writable on this attempt."""

    rules: Mapping[str, ActionFieldRule]
    writable: frozenset[str]

    def allowed(self, action: object) -> frozenset[str]:
        if not isinstance(action, str) or action not in self.rules:
            raise ValueError("action outside current repair scope")
        return self.rules[action].allowed_fields & self.writable

    def restore(
        self, action: object, fields: dict[str, Any], expected: Collection[str]
    ) -> dict[str, Any]:
        """Only omitted, non-writable keys may be filled. Never erase a proposed value."""
        allowed = self.allowed(action)
        restored = complete_nullable_keys(
            fields, expected=expected, nullable=set(expected) - allowed
        )
        if any(value is not None and key not in allowed for key, value in restored.items()):
            raise ValueError("field outside current repair scope")
        validate_action_field_delta(restored, user_action=action, contract=self.rules)
        return restored
