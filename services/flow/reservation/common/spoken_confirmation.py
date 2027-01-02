"""Closed, full-turn Korean requests referring to the current reservation."""

import re
from collections.abc import Mapping
from typing import Any

from core.clock_evidence import clock_minutes

_HOURS = "한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 열한 열두".split()
_NUMBER = rf"(?:{'|'.join(_HOURS)}|1[0-2]|0?[1-9])"
_TIME = rf"(?P<period>오전|오후|저녁)?(?P<hour>{_NUMBER})시(?P<half>반)?"
_QUERY = re.compile(
    r"(?:네|예|맞아요|맞습니다|모두맞아요|다맞습니다)[,.!]?(?:그날)?"
    rf"(?:(?:해당시각|그시간|그때|{_TIME})(?:에)?|그조건으로)?"
    r"(?:(?P<doctor>진료를?볼수있는지)|(?P<table>자리가?(?:있는지|남아있는지))|"
    r"(?P<room>방이?(?:있는지|남아있는지))|(?P<designer>[가-힣]{2,5}선생님)일정이?비어있는지|예약가능한지)"
    r"(?:먼저)?(?:알아봐|봐|확인해|조회해)(?:주세요|주시겠어요)[?.!]?"
)
_REQUEST = re.compile(
    rf"(?:(?:네|예|좋아요|그럼)[,.!]?)?(?:그날)?{_TIME}"
    rf"(?:(?P<doctor>진료)로|부터(?P<duration>{_NUMBER}시간)으로|로|에)"
    r"(?:예약(?:하겠습니다|할게요|해주세요|부탁드립니다)|(?P<table>자리)?잡아주(?:세요|시면됩니다))[.!]?"
)
ACK = re.compile(
    r"(?:(?:네|예)[,.!]?)?(?:안내해주신)?(?:진료|염색|커트|식사|이용)?(?:예약)?"
    r"(?:일정|내용|시간)(?:은|을)?(?:다)?(?:확인했어요|확인했습니다|기억해둘게요)[,.!]?"
    r"(?:감사합니다|고맙습니다|감사해요|고마워요)[.!]?"
)
GOODBYE = re.compile(
    r"(?:그럼|이제|이만)?(?:여기서)?전화[는를]?(?:이쯤에서)?"
    r"(?:끊겠습니다|끊을게요|마치겠습니다|마칠게요)[,.!]?"
    r"(?:안녕히계(?:세요|십시오)|좋은하루되세요)[.!]?"
)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _HOURS.index(word) + 1


def _duration_minutes(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(rf"({_NUMBER}|[1-9][0-9]{{0,3}})\s*(시간|분)", value.strip())
    return _number(match[1]) * (60 if match[2] == "시간" else 1) if match else None


def duration_selection(state: Mapping[str, Any], message: str) -> str | None:
    """Check repeated duration before forwarding an alternative to model validation."""
    request = _REQUEST.fullmatch(message)
    if not request or not request["duration"]:
        return None
    if (
        not request["period"]
        or state.get("availability_status") != "unavailable"
        or _duration_minutes(request["duration"]) != _duration_minutes(state.get("duration"))
    ):
        return "unknown"
    matches = [v for v in state.get("alternative_times") or [] if _same_time(request, v)]
    if not matches:
        return None
    return matches[0] if len(matches) == 1 else "unknown"


def _same_time(match: re.Match[str], reference: object) -> bool:
    value = clock_minutes(reference)
    if value is None:
        return False
    hour = _number(match["hour"])
    if period := match["period"]:
        return value == clock_minutes(f"{period} {hour}시{match['half'] or ''}")
    # An omitted period can only echo the single clock already in context.
    return value % 720 == hour % 12 * 60 + (30 if match["half"] else 0)


def _single_offer(state: Mapping[str, Any], reference: object, offer: object) -> bool:
    minutes = clock_minutes(offer)
    if minutes is None or clock_minutes(reference) != minutes:
        return False
    alternatives = state.get("alternative_times") or []
    selected = state.get("selected_time")
    if not alternatives:
        return selected is None or clock_minutes(selected) == minutes
    if selected not in alternatives or clock_minutes(selected) != minutes:
        return False
    for value in alternatives:
        other = clock_minutes(value)
        if other is None or (other != minutes and other % 720 == minutes % 720):
            return False
    return True


def spoken_action(state: Mapping[str, Any], message: str, lookup: str, accept: str) -> str | None:
    stage = state.get("conversation_state")
    reference = state.get("start_time") or state.get("time")
    if stage == "confirming_info" and (query := _QUERY.fullmatch(message)):
        if query["doctor"] and lookup != "confirm_reservation_info":
            return None
        if query["room"] and not state.get("start_time"):
            return None
        if query["table"] and not state.get("party_size"):
            return None
        if query["designer"] and query["designer"] != re.sub(
            r"\s+", "", state.get("designer") or ""
        ):
            return None
        if not reference or (query["hour"] and not _same_time(query, reference)):
            return None
        return lookup
    if stage != "reservation_available" or not (request := _REQUEST.fullmatch(message)):
        return None
    offer = state.get("available_time")
    if (
        state.get("availability_status") != "available"
        or not _same_time(request, offer)
        or (request["doctor"] and lookup != "confirm_reservation_info")
        or (request["table"] and not state.get("party_size"))
        or (not request["period"] and not _single_offer(state, reference, offer))
    ):
        return "unknown"
    if duration := request["duration"]:
        if _duration_minutes(duration) != _duration_minutes(state.get("duration")):
            return "unknown"
    return accept


def spoken_offers(message: str, offers: list[str]) -> list[str]:
    """Never disambiguate an alternative without an explicit period."""
    request = _REQUEST.fullmatch(re.sub(r"\s+", "", message))
    if not request:
        return offers
    if not request["period"] or request["duration"]:
        return []
    return [value for value in offers if _same_time(request, value)]
