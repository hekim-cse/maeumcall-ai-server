"""Proof-gated alternative choice for the AT24 experiment."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _SCOPE_BLOCKERS,
    _THIRD_PARTY,
    _sentences,
)
from experiments.release_schema_constraint.reservation_cross_sentence_policy import _OTHER_ROLE
from experiments.release_schema_constraint.reservation_time_contract_policy import (
    _FAMILY_BOOKING_OWNER,
)
from experiments.release_schema_constraint.schema import _FLAT

_HOURS = {
    word: hour
    for hour, word in enumerate(
        ("한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한", "열두"), 1
    )
}
_DIGITS = dict(zip("일이삼사오육칠팔구", range(1, 10), strict=True))
_CLOCK = re.compile(
    r"(?<![0-9A-Za-z가-힣:])(?:(?P<period>오전|오후|저녁)\s*)?"
    r"(?:(?P<colon_hour>[0-9]{1,2}):(?P<colon_minute>[0-9]{2})(?![0-9:])|"
    r"(?P<hour>[0-9]{1,2}|열\s*[한두]|다섯|여섯|일곱|여덟|아홉|[한두세네열])\s*시(?!간|각|점)"
    r"(?:\s*(?:(?P<minute>[0-9]{1,2}|[일이삼사오육칠팔구십]{1,3})\s*분|(?P<half>반)))?)"
)
_AFFIRM = re.compile(
    r"(?:(?:할|받을|방문할|잡을|선택할|쓰겠|하겠|선택하겠)\s*게?요|"
    r"(?:하|쓰|선택하)겠습니다|(?:잡아|해|정해|선택해)\s*주세[요욥])"
    r"(?:\s*(?:감사합니다|고맙습니다))?\s*$"
)
_AVAILABILITY = re.compile(
    r"가능(?:하|할|한|해)|(?:자리|시간|방)(?:도|이|가|은|는)?\s*있|"
    r"(?:갈|받을|방문할|쓸|예약할)\s*수\s*있|"
    r"(?:알아봐|확인해|봐)\s*주실(?:래|\s*수)|(?:다른\s*시간|시간대).*(?:있|알려)"
)
_APPROXIMATE = re.compile(r"^\s*(?:쯤|정도|가량|전후|무렵)")
_SETTLED_SLOT = re.compile(r"^\s*이면(?=\s+[^,，]{1,30}\s*수\s*있어서\s*그\s*(?:시각|시간))")
_NEGATED_SELECTION = re.compile(
    r"(?<![가-힣])(?:안|못)\s+(?:할|갈|받을|쓰겠|하겠|방문하|선택하|잡아)"
)
_FOREIGN_BOOKING = re.compile(
    r"(?<![0-9A-Za-z가-힣])(?:동료|친구|지인|보호자|다른\s*분)\s*(?:의\s*)?예약"
)
_WITHDRAW_TARGET = re.compile(
    r"(?:(?:시간|시각|자리|입실)\s*(?:시간\s*)?선택|"
    r"(?:방금|지금\s*말씀드린)\s*(?:고른|선택한|말한)?\s*(?:시각|시간|선택))"
)
_SHORT_TARGET = re.compile(r"^(?:그|이)\s*(?:건|거는|것은|(?:시각|시간|자리)(?:은|는|을|를)?)")
_WITHDRAW_ACTION = re.compile(
    r"(?:취소|보류|철회)\s*(?:할[게래]요|합니다|하겠습니다|해요|해\s*주세[요욥]|"
    r"하고\s*다시\s*확인할게요)\s*$"
)
_NEGATE_WITHDRAWAL = re.compile(r"(?<![가-힣])(?:안|못)\s*$")
_ADJACENT_HOLD = re.compile(
    r"(?:아니\s*됐어요|아직\s*(?:(?:시간|시각)\s*선택은\s*)?"
    r"확정(?:은|이|한\s*건|된\s*건)?\s*아니(?:에요|예요))"
)
_ADJACENT_REFUSAL = re.compile(
    r"(?:그|이)\s*(?:시각|시간|자리)\s*(?:선택(?:은|이|을)\s*하지|(?:은|는|을|를)?\s*선택하지)"
    r"\s*말아\s*주세[요욥]"
)
_DECLINE_COMMA = re.compile(r"아니\s*[,，]\s*(?=됐어요\s*$)")
_SLOT_ECHO = re.compile(r"^(?:그|해당)\s*(?:시각|시간|자리)(?:으?로|부터)")
_FILLER = frozenset({"아", "어", "음", "잠시만요", "잠깐만요"})
_ACTIONS = frozenset(
    {"select_alternative_time", "ask_other_time", "unknown", "continue_collecting"}
)
_COMMA = re.compile(r"[,，]+")

_SELECTION = "select_alternative_time"
_OTHER = "ask_other_time"
_HOLD = "unknown"


def _minute_value(text: str) -> int | None:
    if text.isascii() and text.isdigit():
        return int(text)
    tens, separator, units = text.partition("십")
    if not separator:
        return _DIGITS.get(text)
    tens_value = 1 if not tens else _DIGITS.get(tens)
    units_value = 0 if not units else _DIGITS.get(units)
    return None if tens_value is None or units_value is None else 10 * tens_value + units_value


def _clock_value(match: re.Match[str]) -> tuple[int, int] | None:
    colon = match["colon_hour"] is not None
    if colon:
        hour, minute = int(match["colon_hour"]), int(match["colon_minute"])
    else:
        token = re.sub(r"\s+", "", match["hour"])
        hour = int(token) if token.isascii() and token.isdigit() else _HOURS[token]
        minute = _minute_value(match["minute"]) if match["minute"] else (30 if match["half"] else 0)
    period = match["period"]
    if period:
        afternoon = period in {"오후", "저녁"}
        if period == "저녁" and hour == 12:
            return None
        if 1 <= hour <= 12:
            hour = hour % 12 + (12 if afternoon else 0)
        elif not colon or (hour >= 12) != afternoon:
            # A contradictory period on an explicit 24-hour clock is unresolved.
            return None
    elif not colon and 1 <= hour <= 12:
        # An unqualified "5시" can mean either half of the day.
        return None
    return (hour, minute) if minute is not None and 0 <= hour < 24 and 0 <= minute < 60 else None


def _normalize_clock(value: str) -> tuple[int, int] | None:
    match = _CLOCK.fullmatch(value.strip())
    return _clock_value(match) if match else None


def _offered_clocks(options: Sequence[str]) -> dict[tuple[int, int], str]:
    # Equal normalized values at different list positions are ambiguous.
    if isinstance(options, (str, bytes)) or not options:
        return {}
    if any(not isinstance(option, str) for option in options):
        return {}
    indexed = {canonical: option for option in options if (canonical := _normalize_clock(option))}
    return indexed if len(indexed) == len(options) else {}


def _withdraw_selection(clause: str, *, follows_selection: bool) -> bool:
    if follows_selection and (
        _ADJACENT_HOLD.fullmatch(clause) or _ADJACENT_REFUSAL.fullmatch(clause)
    ):
        return True
    action = _WITHDRAW_ACTION.search(clause)
    if action is None or _NEGATE_WITHDRAWAL.search(clause[: action.start()]):
        return False
    target = clause[: action.start()]
    return bool(
        _WITHDRAW_TARGET.search(target) or (follows_selection and _SHORT_TARGET.match(target))
    )


def _intent(utterance: str, offered: Mapping[tuple[int, int], str]) -> tuple[str, str | None]:
    """Identify an explicit choice, an off-list question or a current choice withdrawal."""
    choices: set[tuple[int, int]] = set()
    off_list = withdrew = ambiguous = adjacent_choice = False
    for sentence, mark, _, quoted in _sentences(utterance):
        if quoted:
            adjacent_choice = False
            continue
        parts = _COMMA.split(_DECLINE_COMMA.sub("아니 ", sentence))
        for index, clause in enumerate(parts):
            clause = clause.strip()
            if not clause or clause in _FILLER:
                continue
            follows_choice, adjacent_choice = adjacent_choice, False
            if _OTHER_ROLE.search(clause) or _THIRD_PARTY.search(clause):
                continue
            if _FAMILY_BOOKING_OWNER.search(clause) or _FOREIGN_BOOKING.search(clause):
                continue
            interrogative = index == len(parts) - 1 and bool(set(mark) & {"?", "？"})
            if not interrogative and _withdraw_selection(clause, follows_selection=follows_choice):
                choices.clear()
                withdrew, off_list, ambiguous = True, False, False
                continue
            mentions = list(_CLOCK.finditer(clause))
            if not mentions:
                adjacent_choice = bool(
                    follows_choice
                    and not interrogative
                    and _SLOT_ECHO.match(clause)
                    and _AFFIRM.search(clause)
                    and not _NEGATED_SELECTION.search(clause)
                )
                continue
            values = {_clock_value(mention) for mention in mentions}
            last_tail = clause[mentions[-1].end() :]
            if _AVAILABILITY.search(last_tail) and (interrogative or not _AFFIRM.search(clause)):
                if len(values) == 1 and all(
                    value is not None and value not in offered for value in values
                ):
                    off_list = True
                continue
            if not interrogative and _AFFIRM.search(last_tail):
                # "이 시간이면 방문할 수 있어서 그 시간으로 할게요" confirms
                # the named option. A separate conditional remains a blocker.
                end = mentions[-1].end()
                scope = ", ".join([*parts[:index], clause[:end] + _SETTLED_SLOT.sub("", last_tail)])
                if (
                    len(values) != 1
                    or None in values
                    or _SCOPE_BLOCKERS.search(scope)
                    or _NEGATED_SELECTION.search(scope)
                ):
                    ambiguous = True
                    continue
                if _APPROXIMATE.match(last_tail):
                    ambiguous = True
                    continue
                value = _clock_value(mentions[0])
                if value is None or value not in offered:
                    ambiguous = True
                else:
                    choices.add(value)
                    withdrew = False
                    adjacent_choice = True
    if len(choices) == 1 and not off_list and not ambiguous:
        return _SELECTION, offered[next(iter(choices))]
    if off_list and not choices and not ambiguous:
        return _OTHER, None
    return (_HOLD if withdrew and not ambiguous else "unproven"), None


def _known_native_error(spec, state: str, raw: Mapping[str, Any], error: ValueError) -> bool:
    action = raw["user_action"]
    intent = raw["intent"]
    if intent == state and action == _SELECTION:
        expect = (
            "intent must be reservation or null"
            if spec.allows_null_intent
            else "intent must be reservation"
        )
        return str(error) == expect
    if action == "continue_collecting":
        return str(error) == f"user_action must be one of {sorted(spec.actions_by_state[state])}"
    populated = {field for field in spec.field_names if (raw[field] or "").strip()}
    forbidden = populated - spec.rules[action].allowed_fields
    return str(error) in {
        f"{action} must not include current-turn fields: {sorted(forbidden)}",
        "selected_time must exactly match one of the offered alternatives",
        "select_alternative_time and selected_time must be provided together",
    }


def adapt_alternative_selection(
    operation: str,
    state: str,
    utterance: str,
    alternative_times: Sequence[str],
    raw: Any,
    *,
    error: ValueError | None = None,
) -> tuple[dict[str, Any], str] | None:
    """Return a minimal proven delta to pass through the native state validator."""
    spec = _FLAT.get(operation)
    if spec is None or state not in spec.alternative_states:
        return None
    if not isinstance(raw, Mapping) or raw.keys() != spec.defaults.keys():
        return None
    if any(value is not None and not isinstance(value, str) for value in raw.values()):
        return None
    if raw["user_action"] not in _ACTIONS:
        return None
    allowed_intents = {"reservation", state}
    if spec.allows_null_intent:
        allowed_intents.add(None)
    if raw["intent"] not in allowed_intents:
        return None
    if error is not None and (
        type(error) is not ValueError or not _known_native_error(spec, state, raw, error)
    ):
        return None

    time_field = "start_time" if operation == "study_room_extraction" else "time"
    selected = (raw["selected_time"] or "").strip()
    proposal = _normalize_clock(selected)
    duplicate = (raw[time_field] or "").strip()
    if duplicate and (proposal is None or _normalize_clock(duplicate) != proposal):
        return None

    decision, slot = _intent(utterance, _offered_clocks(alternative_times))
    if decision == _SELECTION:
        if raw["user_action"] not in {_SELECTION, "continue_collecting"} or proposal is None:
            return None
        if slot is None or _normalize_clock(slot) != proposal:
            if error is not None:
                return None
            decision = "unproven"
        else:
            reason = (
                "alternative_selection_recovered" if error else "alternative_selection_normalized"
            )
            repaired = {
                **spec.defaults,
                "intent": "reservation",
                "user_action": _SELECTION,
                "selected_time": slot,
            }
            return (repaired, reason) if repaired != raw else None
    if decision == _OTHER:
        repaired = {**spec.defaults, "intent": "reservation", "user_action": _OTHER}
        return (repaired, "alternative_off_list") if repaired != raw else None
    if decision == _HOLD or raw["user_action"] == _SELECTION:
        reason = "alternative_withdrawn" if decision == _HOLD else "alternative_unproven"
        repaired = {**spec.defaults, "intent": "reservation", "user_action": _HOLD}
        return (repaired, reason) if repaired != raw else None
    return None
