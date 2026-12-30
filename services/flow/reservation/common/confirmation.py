"""Recognize explicit control turns without relaxing the reservation schemas."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

_LOOKUP = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?:맞습니다|맞아요|정확합니다)[.,!]?\s*"
    r"(?:예약\s*)?(?:가능한지|가능\s*여부를?)\s*(?:확인|조회)해\s*주세요[.!]?"
)
_BOOK = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?P<time>(?:오전|오후|저녁)\s*(?:1[0-2]|[1-9])시"
    r"(?:\s*(?:반|[1-5]?[0-9]분))?)(?:로|에)\s*예약(?:해\s*주세요|하겠습니다|할게요)[.!]?"
)


def explicit_confirmation(
    state: Mapping[str, Any],
    *,
    schema: Mapping[str, Any],
    validator: Callable[..., dict[str, Any]],
    lookup_action: str = "confirm",
    accept_action: str = "confirm_reservation",
) -> dict[str, Any] | None:
    """Keep lookup and acceptance separate. Never fill or modify a booking field."""
    stage = state.get("conversation_state")
    if stage not in ("confirming_info", "reservation_available"):
        return None
    message = (state.get("user_message") or "").strip()
    if stage == "confirming_info" and _LOOKUP.fullmatch(message):
        action = lookup_action
    elif match := _BOOK.fullmatch(message):
        requested = match["time"].replace(" ", "")
        if stage == "confirming_info":
            # Even a direct booking request can only initiate a lookup here.
            reference = state.get("start_time" if "start_time" in schema else "time")
            action = lookup_action
        else:
            reference = (
                state.get("available_time")
                if state.get("availability_status") == "available"
                else None
            )
            action = accept_action
        if not isinstance(reference, str) or reference.replace(" ", "") != requested:
            action = "unknown"
    else:
        return None

    return validator(
        {**schema, "intent": "reservation", "user_action": action},
        conversation_state=stage,
        alternative_times=state.get("alternative_times") or [],
    )
