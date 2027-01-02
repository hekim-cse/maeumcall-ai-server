"""Recognize explicit control turns without relaxing the reservation schemas."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from core.clock_evidence import KOREAN_CLOCK as _KOREAN_CLOCK
from core.clock_evidence import clock_minutes as _clock_minutes

from .spoken_confirmation import ACK, GOODBYE, duration_selection, spoken_action, spoken_offers

_THANKS = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?:(?:확인했습니다|알겠습니다)[.,!]?\s*)?"
    r"(?:감사합니다|고맙습니다|감사해요|고마워요)[.!]?"
)
_HANGUP = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?:이만\s*)?(?:전화(?:를)?\s*)?"
    r"(?:끊겠습니다|끊을게요|끊습니다|마치겠습니다)[.,!]?\s*(?:안녕히\s*계세요[.!]?)?"
)
_LOOKUP = re.compile(
    r"(?:(?:네|예)[,，.]?\s*)?(?:맞습니다|맞아요|정확합니다)[.,!]?\s*"
    r"(?:예약\s*)?(?:가능한지|가능\s*여부를?)\s*(?:확인|조회)해\s*주세요[.!]?"
)
_BOOK = re.compile(
    rf"(?:(?:네|예)[,，.]?\s*)?(?P<time>{_KOREAN_CLOCK.pattern})"
    r"(?:로|에)\s*예약(?:해\s*주세요|하겠습니다|할게요)[.!]?"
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
    message = (state.get("user_message") or "").strip()
    alternatives = state.get("alternative_times") or []
    selected = None
    compact = re.sub(r"\s+", "", message)
    if stage == "reservation_confirmed" and (_THANKS.fullmatch(message) or ACK.fullmatch(compact)):
        action = "go_closing"
    elif stage == "closing" and (_HANGUP.fullmatch(message) or GOODBYE.fullmatch(compact)):
        action = "end_call"
    elif stage == "confirming_info" and _LOOKUP.fullmatch(message):
        action = lookup_action
    elif stage in {"confirming_info", "reservation_available", "reservation_unavailable"} and (
        match := _BOOK.fullmatch(message)
    ):
        requested = _clock_minutes(match["time"])
        if stage == "confirming_info":
            # Even a direct booking request can only initiate a lookup here.
            reference = state.get("start_time" if "start_time" in schema else "time")
            if requested is None or requested != _clock_minutes(reference):
                # A different time may be a correction. Preserve normal intent analysis.
                return None
            action = lookup_action
        elif stage == "reservation_unavailable":
            matches = [
                v for v in alternatives if requested is not None and _clock_minutes(v) == requested
            ]
            if requested is not None and state.get("availability_status") == "unavailable":
                if not matches:
                    # A request for a new time needs the native ask_other_time path.
                    return None
                if len(matches) == 1:
                    selected = matches[0]
            action = "select_alternative_time" if selected else "unknown"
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
    elif stage == "reservation_unavailable" and (choice := duration_selection(state, compact)):
        selected = None if choice == "unknown" else choice
        action = "select_alternative_time" if selected else "unknown"
    else:
        action = spoken_action(state, compact, lookup_action, accept_action)
        if action is None:
            return None

    return validator(
        {**schema, "intent": "reservation", "user_action": action, "selected_time": selected},
        conversation_state=stage,
        alternative_times=alternatives,
    )


def eligible_alternatives(message: str, offers: list[str] | None) -> list[str] | None:
    """For explicit booking requests, validate model choices against the named time too."""
    match = _BOOK.fullmatch(message.strip())
    if not offers:
        return offers
    if not match:
        return spoken_offers(message, offers)
    requested = _clock_minutes(match["time"])
    if requested is None:
        return []
    return [offer for offer in offers if _clock_minutes(offer) == requested]
