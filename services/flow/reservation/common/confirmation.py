"""Recognize explicit control turns without relaxing the reservation schemas."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

_LOOKUP = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?:맞습니다|맞아요|정확합니다)[.,!]?\s*"
    r"(?:예약\s*)?(?:가능한지|가능\s*여부를?)\s*(?:확인|조회)해\s*주세요[.!]?"
)
_KOREAN_CLOCK = re.compile(
    r"(?P<period>오전|오후|저녁)\s*(?P<hour>1[0-2]|0?[1-9])시"
    r"(?:\s*(?:(?P<half>반)|(?P<minute>[0-5]?[0-9])분))?"
)
_DIGITAL_CLOCK = re.compile(r"(?P<hour>[01]?[0-9]|2[0-3]):(?P<minute>[0-5][0-9])")
_BOOK = re.compile(
    rf"(?:(?:네|예)[,，.]?\s*)?(?P<time>{_KOREAN_CLOCK.pattern})"
    r"(?:로|에)\s*예약(?:해\s*주세요|하겠습니다|할게요)[.!]?"
)


def _clock_minutes(value: object) -> int | None:
    """Compare only unambiguous clock readings, retaining the original server string."""
    if not isinstance(value, str):
        return None
    if match := _DIGITAL_CLOCK.fullmatch(value.strip()):
        return int(match["hour"]) * 60 + int(match["minute"])
    match = _KOREAN_CLOCK.fullmatch(value.strip())
    if not match or (match["period"] == "저녁" and match["hour"] == "12"):
        return None
    hour = int(match["hour"]) % 12 + (0 if match["period"] == "오전" else 12)
    minute = 30 if match["half"] else int(match["minute"] or 0)
    return hour * 60 + minute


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
        requested = _clock_minutes(match["time"])
        if stage == "confirming_info":
            # Even a direct booking request can only initiate a lookup here.
            reference = state.get("start_time" if "start_time" in schema else "time")
            if requested is None or requested != _clock_minutes(reference):
                # A different time may be a correction. Preserve normal intent analysis.
                return None
            action = lookup_action
        else:
            reference = (
                state.get("available_time")
                if state.get("availability_status") == "available"
                else None
            )
            action = (
                accept_action
                if requested is not None and requested == _clock_minutes(reference)
                else "unknown"
            )
    else:
        return None

    return validator(
        {**schema, "intent": "reservation", "user_action": action},
        conversation_state=stage,
        alternative_times=state.get("alternative_times") or [],
    )
