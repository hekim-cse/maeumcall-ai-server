"""Conservative, development-only provenance check for reservation collection deltas.

Checks recognized date/time/count/duration values against explicit current-turn
mentions. It does not infer intent, perform full Korean semantic grounding or
rewrite values. Relative dates and other unsupported formats are intentionally
out of scope. Any visible ambiguity or negation/conditional cue in the utterance
causes abstention for recognized typed fields, regardless of cue scope; this can
reject otherwise valid requests. The experiment must measure that tradeoff.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date

TYPED_FIELDS = frozenset({"date", "time", "start_time", "party_size", "duration"})
_METADATA_FIELDS = frozenset({"intent", "user_action"})

_KOREAN_COUNTS = {
    "한": 1,
    "두": 2,
    "세": 3,
    "네": 4,
    "다섯": 5,
    "여섯": 6,
    "일곱": 7,
    "여덟": 8,
    "아홉": 9,
    "열": 10,
}
_COUNT = r"(?:[0-9]+|" + "|".join(sorted(_KOREAN_COUNTS, key=len, reverse=True)) + r")"
# Whitespace or punctuation is required before a numeric/word mention to avoid
# accepting a suffix of a longer token. Korean particles may follow the unit.
_LEFT = r"(?<![0-9A-Za-z가-힣])"
# Distinct alternatives use named groups to make normalization unambiguous.
_DATE_BODY = (
    r"(?:(?P<year>[0-9]{4})년\s*(?P<month>[0-9]{1,2})월\s*(?P<day>[0-9]{1,2})일"
    r"|(?P<iso_year>[0-9]{4})-(?P<iso_month>[0-9]{2})-(?P<iso_day>[0-9]{2}))"
)
_TIME_BODY = (
    r"(?:(?P<period>오전|오후|저녁)\s*(?P<hour>[0-9]{1,2})\s*시(?!간)"
    r"(?:\s*(?P<minute>[0-9]{1,2})\s*분)?"
    r"|(?P<clock_hour>[0-9]{1,2}):(?P<clock_minute>[0-9]{2}))"
)
_PARTY_BODY = rf"(?P<count>{_COUNT})\s*명"
_DURATION_BODY = (
    rf"(?:(?P<hours>{_COUNT})\s*시간(?:\s*(?P<extra_minutes>[0-9]+)\s*분)?"
    r"|(?P<minutes>[0-9]+)\s*분)"
)

_PATTERNS = {
    "date": re.compile(_DATE_BODY),
    "time": re.compile(_TIME_BODY),
    "start_time": re.compile(_TIME_BODY),
    "party_size": re.compile(_PARTY_BODY),
    "duration": re.compile(_DURATION_BODY),
}
_SOURCE_PATTERNS = {
    "date": re.compile(_LEFT + _DATE_BODY + r"(?![0-9-])"),
    "time": re.compile(_LEFT + _TIME_BODY + r"(?![0-9:]|\s*반)"),
    "start_time": re.compile(_LEFT + _TIME_BODY + r"(?![0-9:]|\s*반)"),
    "party_size": re.compile(_LEFT + _PARTY_BODY + r"(?!분|씩)"),
    "duration": re.compile(_LEFT + _DURATION_BODY + r"(?![0-9]|\s*반)"),
}
# Unresolved but visible date/hour mentions prevent a supported classification
# based on just the one parseable value in a multi-value utterance.
_LOOSE_DATE = re.compile(
    _LEFT + r"(?:[0-9]{1,2}월\s*[0-9]{1,2}일|오늘|내일|모레|이번 주말|다음 주)"
)
# The clock unit 시 must not match the prefix of the duration unit 시간.
_LOOSE_TIME = re.compile(_LEFT + r"[0-9]{1,2}\s*시(?!간)(?:\s*반|\s*[0-9]{1,2}\s*분)?")
# This is deliberately a visible-cue abstention rule, not negation-scope NLU.
_AMBIGUITY_CUES = re.compile(
    r"말고|아니(?:라|고|요|면)|아닌|아닙|않|못\s*(?:하|가|되)|안\s+(?:되|가|할|하)"
    r"|만약|가정|이라면|라면|된다면|일\s*수도|미정|아직\s*정|쯤|정도|대략|가량|이상|이하"
    r"|혹은|또는|취소|모르겠|미확정|아마|일지도|아닐|확실하지|예상"
)


def _count(text: str) -> int:
    return _KOREAN_COUNTS[text] if text in _KOREAN_COUNTS else int(text)


def _matched_value(field: str, match: re.Match[str]) -> object | None:
    try:
        if field == "date":
            year = int(match.group("year") or match.group("iso_year"))
            month = int(match.group("month") or match.group("iso_month"))
            day = int(match.group("day") or match.group("iso_day"))
            return date(year, month, day)
        if field in {"time", "start_time"}:
            period = match.group("period")
            if period:
                hour = int(match.group("hour"))
                minute = int(match.group("minute") or 0)
                if not 1 <= hour <= 12 or (period == "저녁" and hour == 12):
                    return None
                hour = hour % 12 + (12 if period in {"오후", "저녁"} else 0)
            else:
                hour = int(match.group("clock_hour"))
                minute = int(match.group("clock_minute"))
            return (hour, minute) if 0 <= hour < 24 and 0 <= minute < 60 else None
        if field == "party_size":
            count = _count(match.group("count"))
            return count if count > 0 else None
        if field == "duration":
            if match.group("hours") is not None:
                minutes = _count(match.group("hours")) * 60 + int(match.group("extra_minutes") or 0)
            else:
                minutes = int(match.group("minutes"))
            return minutes if minutes > 0 else None
    except ValueError:
        return None
    return None


def normalize_typed_value(field: str, value: object) -> object | None:
    """Return a comparable canonical value, without changing the normalized output.

    Only this module's narrow typed grammar is supported; None is not a canonical
    value. A bare number is interpreted as a count only for party_size outputs,
    never as a source mention or as a duration/time/date.
    """
    if field not in TYPED_FIELDS or isinstance(value, bool):
        return None
    if field == "party_size" and isinstance(value, int):
        return value if value > 0 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if field == "party_size" and re.fullmatch(r"[0-9]+", text):
        try:
            count = int(text)
        except ValueError:
            return None
        return count if count > 0 else None
    match = _PATTERNS[field].fullmatch(text)
    return _matched_value(field, match) if match else None


def _source_mentions(field: str, text: str) -> list[tuple[str, object | None]]:
    matches = list(_SOURCE_PATTERNS[field].finditer(text))
    if field == "duration":
        # Minutes attached to an explicit clock value aren't a duration mention.
        times = list(_SOURCE_PATTERNS["time"].finditer(text)) + list(_LOOSE_TIME.finditer(text))
        matches = [
            match
            for match in matches
            if not any(
                match.start() < clock.end() and clock.start() < match.end() for clock in times
            )
        ]
    mentions = [(match.group(0), _matched_value(field, match)) for match in matches]
    loose_pattern = (
        _LOOSE_DATE if field == "date" else _LOOSE_TIME if field in {"time", "start_time"} else None
    )
    if loose_pattern:
        mentions.extend(
            (unresolved.group(0), None)
            for unresolved in loose_pattern.finditer(text)
            if not any(
                unresolved.start() < match.end() and match.start() < unresolved.end()
                for match in matches
            )
        )
    return mentions


def _source_values(field: str, text: str) -> list[object | None]:
    return [value for _, value in _source_mentions(field, text)]


def typed_source_candidates(field: str, user_message: str) -> list[str]:
    """Return finite, source-derived string representations or no candidates.

    Uses the exact same conservative mention and visible-cue rules as the
    post-generation gate. Canonical renderings are equivalent values, not new
    evidence. This supplies choices but does not require filling a field.
    """
    if field not in TYPED_FIELDS:
        raise ValueError("Unsupported typed candidate field")
    mentions = _source_mentions(field, user_message)
    if len(mentions) != 1 or _AMBIGUITY_CUES.search(user_message):
        return []
    surface, value = mentions[0]
    if value is None:
        return []

    candidates = [" ".join(surface.split())]
    if field == "date":
        assert isinstance(value, date)
        candidates.extend([value.isoformat(), f"{value.year}년 {value.month}월 {value.day}일"])
    elif field in {"time", "start_time"}:
        assert isinstance(value, tuple)
        hour, minute = value
        period = "오전" if hour < 12 else "오후"
        clock = f"{period} {hour % 12 or 12}시"
        if minute:
            clock += f" {minute}분"
        candidates.extend([f"{hour:02d}:{minute:02d}", clock])
    elif field == "party_size":
        assert isinstance(value, int)
        candidates.extend([f"{value}명", str(value)])
    elif field == "duration":
        assert isinstance(value, int)
        candidates.append(f"{value}분")
        hours, minutes = divmod(value, 60)
        if hours:
            candidates.append(f"{hours}시간" + (f" {minutes}분" if minutes else ""))

    # Preserve stable choice order, and independently check that all generated
    # renderings round trip to the unique observed value according to the gate.
    return [
        candidate
        for candidate in dict.fromkeys(candidates)
        if normalize_typed_value(field, candidate) == value
    ]


def grounding_checks(user_message: str, analysis: Mapping[str, object]) -> dict[str, str]:
    """Describe non-null collection delta fields, without a prior state or gold.

    supported: one recognized current-turn typed mention canonically matches;
    unsupported: no recognized mention, invalid format, or unequal value;
    ambiguous: multiple mentions or visible negation/conditional/approximation cue;
    unverified: free-text/non-typed field deliberately not checked.
    """
    if analysis.get("user_action") != "continue_collecting":
        return {}
    checks: dict[str, str] = {}
    for field, value in analysis.items():
        if field in _METADATA_FIELDS or value is None:
            continue
        if field not in TYPED_FIELDS:
            checks[field] = "unverified"
            continue
        sources = _source_values(field, user_message)
        if len(sources) > 1 or (sources and _AMBIGUITY_CUES.search(user_message)):
            checks[field] = "ambiguous"
        else:
            normalized = normalize_typed_value(field, value)
            checks[field] = (
                "supported" if normalized is not None and sources == [normalized] else "unsupported"
            )
    return checks


def validate_grounded_delta(user_message: str, analysis: Mapping[str, object]) -> dict[str, str]:
    """Reject an unsupported typed delta before mutation; never return a rewrite."""
    checks = grounding_checks(user_message, analysis)
    rejected = sorted(
        field for field, status in checks.items() if status in {"unsupported", "ambiguous"}
    )
    if rejected:
        raise ValueError(
            "Unsupported or ambiguous current-turn typed fields: " + ", ".join(rejected)
        )
    return checks
