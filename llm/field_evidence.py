"""Validate surface evidence for proposed replacements on mixed collection turns."""

import re

from core.clock_evidence import clock_mentions, clock_minutes

_NUMBERS = {
    word: n for n, word in enumerate("한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 열한 열두".split(), 1)
}
_NUMBERS.update({"하나": 1, "둘": 2, "셋": 3, "넷": 4})
_PARTY = re.compile(
    rf"(?<![가-힣0-9])(?P<count>[0-9]+|{'|'.join(_NUMBERS)})\s*(?P<unit>명|인(?!분)|분(?!\s*(?:간|뒤|후|전(?!부|원)|동안|가량|늦|일찍)))"
)


def _quantity(value: str) -> int | None:
    text = re.sub(r"\s*(?:명|인|분)$", "", value.strip())
    return int(text) if re.fullmatch(r"[0-9]{1,3}", text) else _NUMBERS.get(text)


def mentions_replacement(message: str, key: str, value: str) -> bool:
    """Look for a replacement within its own clause, not across unrelated contrasts."""
    literal = re.escape(value)
    if day := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value):
        year, month, date = map(int, day.groups())
        literal = rf"(?:{literal}|{year}년\s*0?{month}월\s*0?{date}일)"
    minutes = clock_minutes(value) if key in {"time", "start_time"} else None
    for fragment in re.split(
        r"[.!?,\n]|(?:바꾸고|변경하고)\s+(?=(?:이름|성함|인원|날짜|시간|진료과|담당자|디자이너|예약자))",
        message,
    ):
        clause = re.split(r"말고|아니라|대신", fragment)[-1]
        if re.search(r"고민|철회|보류|미정|말아|취소|할까|안\s*해", clause):
            continue
        if (
            key == "designer"
            and value == "지정 없음"
            and re.search(
                r"(?:담당자|디자이너)(?:는|를)?\s*지정하지\s*않(?:겠습니다|아요|을게요)", clause
            )
        ):
            return True
        if "않" in clause:
            continue
        if minutes is not None:
            # Only a pair of clock expressions can delimit a time correction.
            clocks = clock_mentions(clause)
            if len(clocks) == 2 and "에서" in clause:
                before, after = clause.rsplit("에서", 1)
                if (
                    len(clock_mentions(before)) == 1
                    and re.match(r"\s*(?:오전|오후|저녁|[0-9])", after)
                    and re.search(r"(?:시|분|반|:\d{2})\s*(?:으로|로)", after)
                ):
                    clocks = clock_mentions(after)
            if clocks == [minutes]:
                return True
            continue
        if key == "party_size":
            target = _quantity(value)
            counts = [
                _quantity(m["count"])
                for m in _PARTY.finditer(clause)
                if not re.match(r"\s*에서\s*", clause[m.end() :])
                or not _PARTY.match(clause[m.end() :].split("에서", 1)[1].lstrip())
                if m["unit"] != "분"
                or (
                    re.search(r"인원|일행|손님|참석", clause)
                    and not re.search(r"시\s*$", clause[: m.start()])
                )
            ]
            if target and counts == [target]:
                return True
            if target:
                continue
        if re.search(rf"(?<![0-9A-Za-z]){literal}(?![0-9A-Za-z])", clause):
            return True
    return False
