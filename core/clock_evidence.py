"""Shared unambiguous Korean and numeric clock readings."""

import re

KOREAN_CLOCK = re.compile(
    r"(?P<period>오전|오후|저녁)\s*(?P<hour>1[0-2]|0?[1-9])시"
    r"(?:\s*(?:(?P<half>반)|(?P<minute>[0-5]?[0-9])분))?"
)
_SERVER_CLOCK = re.compile(
    r"(?P<hour>00?|1[3-9]|2[0-3])시"
    r"(?:\s*(?:(?P<half>반)|(?P<minute>[0-5]?[0-9])분))?"
)
_DIGITAL_CLOCK = re.compile(r"(?P<hour>[01]?[0-9]|2[0-3]):(?P<minute>[0-5][0-9])")


def clock_minutes(value: object) -> int | None:
    """Compare only unambiguous clock readings, retaining the original server string."""
    if not isinstance(value, str):
        return None
    if match := _DIGITAL_CLOCK.fullmatch(value.strip()):
        return int(match["hour"]) * 60 + int(match["minute"])
    if match := _SERVER_CLOCK.fullmatch(value.strip()):
        hour = int(match["hour"])
    elif match := KOREAN_CLOCK.fullmatch(value.strip()):
        if match["period"] == "저녁" and match["hour"] == "12":
            return None
        hour = int(match["hour"]) % 12 + (0 if match["period"] == "오전" else 12)
    else:
        return None
    minute = 30 if match["half"] else int(match["minute"] or 0)
    return hour * 60 + minute


def clock_mentions(clause: str) -> list[int | None]:
    readings = []
    for pattern in (KOREAN_CLOCK, _SERVER_CLOCK, _DIGITAL_CLOCK):
        for match in pattern.finditer(clause):
            if match.start() and clause[match.start() - 1].isdigit():
                continue
            tail = clause[match.end() :]
            if re.match(r"간|\d|\s*(?:반|(?:\d+|[영공일이삼사오육칠팔구십]+)\s*분)", tail):
                continue
            readings.append(clock_minutes(match.group()))
    return readings
