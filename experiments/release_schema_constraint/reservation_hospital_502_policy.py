"""Recover a hospital intent contract error only for a source-supported hold."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_reask_hold_policy import guard_reask_hold
from experiments.release_schema_constraint.schema import _FLAT

_OPERATION = "hospital_extraction"
_STATE = "reservation_unavailable"
RECOVERY_REASON = "hospital_hold_intent_recovered"


def recover_hospital_hold_intent(
    operation: str,
    state: str,
    utterance: str,
    alternative_times: Sequence[str],
    raw: Any,
    error: ValueError,
    *,
    additional_lookup: re.Pattern[str] | None = None,
) -> tuple[dict[str, Any], str] | None:
    """Build an intent-and-action recovery candidate for native revalidation."""
    spec = _FLAT[_OPERATION]
    if (
        operation != _OPERATION
        or state != _STATE
        or type(error) is not ValueError
        or str(error) != "intent must be reservation or null"
        or not isinstance(raw, Mapping)
        or raw.keys() != spec.defaults.keys()
        or raw["intent"] != state
        or raw["user_action"] != "ask_other_time"
        or any(raw[field] is not None for field in spec.field_names)
    ):
        return None
    candidate = guard_reask_hold(
        operation,
        state,
        utterance,
        alternative_times,
        {**raw, "intent": "reservation"},
        additional_lookup=additional_lookup,
    )
    if candidate is None:
        return None
    draft, _ = candidate
    return draft, RECOVERY_REASON
