"""Bound the model's collection delta when one complete request has a known grammar."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from core.clock_evidence import KOREAN_CLOCK as _KOREAN_CLOCK
from core.clock_evidence import clock_minutes as _clock_minutes

_WHEN = re.compile(
    r"(?:안녕하세요[.!]?\s*)?(?P<year>[0-9]{4})년\s*(?P<month>[0-9]{1,2})월\s*"
    rf"(?P<day>[0-9]{{1,2}})일(?:에)?\s*(?P<time>{_KOREAN_CLOCK.pattern})(?:에|로)?\s*"
    r"(?:(?P<meal>식사|식당)|(?P<room>스터디룸|스터디 룸)|"
    r"(?P<hair>(?:(?:앞머리|남성|여성)\s*)?(?:커트|컷|펌|염색)))"
    r"(?:을|를)?\s*(?P<request>예약(?:을)?\s*(?:하고\s*싶어요|하려고요|할게요|해\s*주세요)|"
    r"(?:쓰고|이용하고)\s*싶어요)[.!]?"
)
_COUNT = r"(?:[1-9][0-9]?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)"
_NAME = r"(?:예약\s*(?:자|이름|성함)|이름|성함)(?:은|는)\s*(?P<name>[가-힣]{2,5})(?:입니다|이에요|예요)[.!]?"
_GROUP = re.compile(
    rf"(?P<count>{_COUNT}\s*명)(?:이고|입니다|이|이요)?\s*"
    rf"(?:(?P<duration>{_COUNT}\s*(?:시간|분))\s*(?:이용|사용)(?:할 예정입니다|할게요|합니다))?"
    rf"[.,!]?\s*{_NAME}"
)
_DESIGNER = re.compile(
    rf"(?:디자이너|담당자)(?:는|를)?\s*지정하지\s*않(?:겠습니다|아요|을게요)[.,!]?\s*{_NAME}"
)


def _explicit_fields(message: str, keys: set[str]) -> dict[str, str] | None:
    if m := _WHEN.fullmatch(message):
        if _clock_minutes(m["time"]) is None or (
            not m["room"] and not m["request"].startswith("예약")
        ):
            return None
        if not (
            (m["room"] and "start_time" in keys)
            or (m["meal"] and "party_size" in keys and "time" in keys)
            or (m["hair"] and "service_type" in keys)
        ):
            return None
        try:
            day = date(int(m["year"]), int(m["month"]), int(m["day"]))
        except ValueError:
            return None
        time_key = "start_time" if m["room"] else "time"
        fields = {"date": day.isoformat(), time_key: " ".join(m["time"].split())}
        if m["hair"]:
            fields["service_type"] = m["hair"]
        return fields
    if "party_size" in keys and (m := _GROUP.fullmatch(message)):
        result = {"party_size": m["count"], "user_name": m["name"]}
        if m["duration"]:
            if "duration" not in keys:
                return None
            result["duration"] = m["duration"]
        return result
    if "designer" in keys and (m := _DESIGNER.fullmatch(message)):
        return {"designer": "지정 없음", "user_name": m["name"]}
    return None


_HOURS = "한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 열한 열두".split()
_SPOKEN = re.compile(rf"(?P<spoken_period>오전|오후|저녁)\s*(?P<word>{'|'.join(_HOURS)})\s*시")
_CLOCK = re.compile(rf"(?:{_KOREAN_CLOCK.pattern}|{_SPOKEN.pattern})(?!간)")
_GUESTS = re.compile(
    r"(?:명|분|인|혼자|일행|둘|셋|넷|단체|사람|저만|나만|홀로|(?:저|나|본인)\s*밖에|단독|일행\s*없)"
)
_SERVICE = re.compile(r"(?:전체|뿌리|부분|앞머리|남성|여성)\s*(?:염색|커트|컷|펌)")


def _ground_initial_slots(parsed: dict[str, Any], message: str) -> dict[str, Any]:
    """Preserve a unique equivalent surface clock; a clock is not a guest count."""
    if re.search(r"정정|취소|말고|아니|대신|미정|보류|혹은|또는|[?？]", message):
        return parsed
    clocks = list(_CLOCK.finditer(message))
    if len(clocks) != 1:
        return parsed
    clock = clocks[0].group()
    if re.match(r"\s*(?:반|[0-9]+\s*분|[가-힣]+\s*분)", message[clocks[0].end() :]):
        return parsed
    normalized = _SPOKEN.sub(
        lambda m: f"{m['spoken_period']} {_HOURS.index(m['word']) + 1}시", clock
    )
    minutes = _clock_minutes(normalized)
    key = "start_time" if "start_time" in parsed else "time"
    if minutes is None or minutes != _clock_minutes(parsed.get(key)):
        return parsed
    # Keep the resulting slot readable by the downstream confirmation parser.
    surface = _KOREAN_CLOCK.fullmatch(normalized)
    if surface and minutes % 60 == 0:
        normalized = f"{surface['period']} {int(surface['hour'])}시"
    result = parsed | {key: normalized}
    if (
        parsed.get("party_size") in {"1", "1명", "한 명", "한명"}
        and not _GUESTS.search(_CLOCK.sub("", message))
        and re.search(r"예약|빌리|이용", message)
    ):
        result["party_size"] = None
    services = _SERVICE.findall(message)
    if (
        len(services) == 1
        and parsed.get("service_type")
        and services[0].endswith(parsed["service_type"])
    ):
        result["service_type"] = services[0]
    return result


def ground_collection(
    parsed: dict[str, Any], *, message: str, state: str, current: dict[str, Any]
) -> dict[str, Any]:
    """Use only explicit new fields and never repurpose a collection turn as an edit."""
    if (
        state not in {"greeting", "collecting_reservation_info"}
        or parsed.get("user_action") != "continue_collecting"
    ):
        return parsed
    evidence = _explicit_fields(message.strip(), set(current))
    if not evidence:
        if state == "greeting" and not any(current.values()):
            return _ground_initial_slots(parsed, message)
        return parsed
    # A new value for a populated slot can be an explicit correction.
    # Preserve the native interpretation of the entire turn in that case.
    if any(current.get(k) and current[k] != v for k, v in evidence.items()):
        return parsed
    delta = {k: v for k, v in evidence.items() if not current.get(k)}
    return {
        **parsed,
        **dict.fromkeys(current),
        **delta,
        "user_action": "continue_collecting" if delta else "unknown",
    }
