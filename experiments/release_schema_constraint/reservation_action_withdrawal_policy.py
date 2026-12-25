"""Source-proven reservation action recovery and inquiry withdrawal experiments."""

from __future__ import annotations

import re
from collections.abc import Mapping

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _CLOCK,
    _COMMA,
    _clock_value,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _SCOPE_BLOCKERS,
    _THIRD_PARTY,
    _sentences,
)
from experiments.release_schema_constraint.reservation_inquiry_withdrawal_policy import (
    _INQUIRY_WITHDRAWAL,
)
from experiments.release_schema_constraint.reservation_other_time_intent_policy import (
    _CONDITIONAL_MARKER,
    _CONDITIONAL_PREFIX,
    _DETACHED_CONDITION,
    _EXAMPLE_PREFIX,
    _OUTSIDE_CONTEXT,
    _proves_other_time_inquiry,
)
from experiments.release_schema_constraint.reservation_reask_hold_policy import (
    _OTHER_SPEAKER,
    _RELATIVE_SLOT,
    _other_booking,
)
from experiments.release_schema_constraint.reservation_validation_failures_policy import (
    _DOMAIN,
    _EXAMPLE_ATTRIBUTION,
    _FOREIGN_ATTRIBUTION,
    _INQUIRY_END,
    _REFERENCE,
    _expanded_inquiry,
)
from experiments.release_schema_constraint.schema import _FLAT

ACTION_REASON = "reservation_wrong_action_recovered"
WITHDRAWAL_REASON = "reservation_inquiry_scope_withdrawn"

_STATE = "reservation_unavailable"
_ASK = "ask_other_time"
_SELECT = "select_alternative_time"
_COLLECT = "continue_collecting"
_LOOKUP = r"(?:확인|조회|알아보|알아봐)"
_STOP = re.compile(
    rf"(?:(?:더|따로|다시)\s*)?{_LOOKUP}"
    r"(?:하?지\s*(?:말아\s*주(?:세요|실래요)|마세요|않으셔도\s*(?:돼요|괜찮(?:습니다|아요))))$"
    rf"|(?:(?:더|따로|다시)\s*)?{_LOOKUP}(?:은|는|을)?\s*"
    r"(?:안\s*해\s*주셔도\s*돼요|됐어요|건너뛰어\s*주세요)$"
    rf"|(?:(?:더|따로|다시)\s*)?{_LOOKUP}(?:해|\s*주지)?\s*"
    r"(?:주실\s*)?필요(?:는|가)?\s*없(?:어요|습니다)$"
)
_TARGET = re.compile(
    r"^(?:(?:그|이)\s*(?:시간|시각)|"
    r"(?:방금|아까)\s*(?:물어본|문의한|말씀드린)\s*(?:시간|시각))"
)
_TARGET_DETAIL = re.compile(
    r"^\s*(?:은|는|을|에|의)?\s*"
    r"(?:(?:빈\s*)?(?:자리|방|좌석|진료|접수|가능(?:한지|\s*여부)|"
    r"(?:시술|(?:뿌리\s*)?염색)이\s*되는지)"
    r"\s*(?:(?:가|이)\s*있는지)?(?:은|는|을|를)?\s*)?"
)
_INQUIRY_ANCHOR = re.compile(
    r"(?:있는지|되는지|가능한지).{0,32}(?:여쭤보|여쭤봤|물어보|물어봤|문의하|문의했)"
)
_RESTAURANT_PARTY = re.compile(r"(?:일행|어른|아이|[0-9]+\s*명|[한두세네]\s*명).{0,30}들어갈\s*수")
_HAIR_ACTIVITY = (
    r"(?:(?:여성|남성|여자|남자|어린이|학생)\s*)?커트|"
    r"(?:(?:뿌리|전체|부분|새치)\s*)?염색|다운펌|볼륨매직|펌|클리닉"
)
_PARTY_NUMBER = r"(?:[0-9]{1,3}|한|두|세|네)"
_ADULT = r"(?:어른|성인)"
_CHILD = r"(?:아이|어린이)"
_ADULT_CHILD_PARTY = (
    rf"{_ADULT}\s*(?P<adults>{_PARTY_NUMBER})\s*명\s*(?:과|하고|및)\s*"
    rf"{_CHILD}\s*(?P<children>{_PARTY_NUMBER})\s*명"
)
_ACTIVITY = {
    "hospital_extraction": r"물리치료|진료|초진",
    "restaurant_extraction": rf"식사|{_PARTY_NUMBER}\s*자리|{_ADULT_CHILD_PARTY}",
    "hair_salon_extraction": rf"{_HAIR_ACTIVITY}|시술",
    "study_room_extraction": r"(?:이용할|쓸)\s*방(?:으로)?|스터디룸",
}
_DISTINCT_ACTIVITY = {
    "hospital_extraction": re.compile(r"물리치료|진료|초진"),
    "restaurant_extraction": re.compile(r"식사|테이블"),
    "hair_salon_extraction": re.compile(r"염색|커트"),
    "study_room_extraction": re.compile(r"스터디룸|입실"),
}
_ACCEPT_PREFIX = re.compile(
    r"\s*(?:(?:첫\s*번째로|두\s*번째로)\s*)?"
    r"(?:(?:말씀|안내|제시)(?:하신|해\s*주신)\s*)?"
)
_CHOICE = re.compile(
    rf"\s*(?:으?로|부터)\s*(?:(?P<activity>{'|'.join(_ACTIVITY.values())})\s+)?"
    r"(?:예약(?:해\s*주세요|\s*부탁드(?:려요|립니다)|할게요)|잡아\s*주세요)$"
)
_OTHER_CHANGE = re.compile(
    r"(?:바꿔|변경해|정정해|취소해)\s*주|"
    r"(?<![가-힣])(?:내일|모레|다음\s*주|[0-9]+월\s*[0-9]+일)(?:에|로|부터)?(?![가-힣])"
)
_COMPETING_FIELD_REQUEST = re.compile(
    r"(?:담당(?:자|선생님)?|디자이너|인원(?:수)?|예약자|이용\s*시간)"
    r"\s*(?:은|는|을|를)?\s*[^,.?!。！？]{1,28}(?:으?로)\s*"
    r"(?:하고\s*싶|해도\s*(?:되|돼|될)|해\s*줄|해\s*주|할게|하겠습니다)"
)
_PARKING_LOOKUP = re.compile(r"(?:주차|발렛)\s*(?:할\s*자리|할\s*수|공간|가능|되나요)")
_COURTESY = re.compile(r"(?:감사(?:합니다|드려요)|고맙습니다)$")
_HAIR_SERVICE = re.compile(_HAIR_ACTIVITY)
_PARTY = re.compile(
    rf"(?<![0-9가-힣])(?:(?P<role>{_ADULT}|{_CHILD})\s*)?"
    rf"(?P<count>{_PARTY_NUMBER})\s*(?:명|자리)(?![0-9])"
)
_PARTY_COMPOSITION = re.compile(_ADULT_CHILD_PARTY)
_PARTY_UNCERTAIN = re.compile(r"\s*(?:쯤|정도|남짓|내외|(?:이나|이거나|또는|혹은|아니면)(?=\s|$))")
_PARTY_INCREASE = re.compile(
    rf"추가(?:로|해서)?\s*{_PARTY_NUMBER}\s*명|"
    r"명(?:이|을|도)?\s*더\s*(?:와|오|가|갈|올|참석|늘|추가)"
)
_PARTY_RESTATEMENT = re.compile(
    r"(?:(?:저희|일행|예약\s*인원|총원)(?:은|는|이|가)\s*|총\s*)"
    rf"(?:총\s*)?{_PARTY_NUMBER}\s*명\s*(?:이에요|입니다|이거든요)\s*$"
)
_PARTY_WORDS = dict(zip("한두세네", (1, 2, 3, 4), strict=True))


def _source_clauses(utterance):
    clauses = []
    for sentence, mark, _, quoted in _sentences(utterance):
        if quoted or _EXAMPLE_PREFIX.search(sentence):
            return None
        parts = [part.strip() for part in _COMMA.split(sentence) if part.strip()]
        for index, clause in enumerate(parts):
            if (
                _THIRD_PARTY.search(clause)
                or _OTHER_SPEAKER.search(clause)
                or _other_booking(clause)
                or _COMPETING_FIELD_REQUEST.search(clause)
                or _CONDITIONAL_MARKER.search(clause)
                or _DETACHED_CONDITION.match(clause)
                or _EXAMPLE_ATTRIBUTION.match(clause)
                or _FOREIGN_ATTRIBUTION.match(clause)
            ):
                return None
            if not _COURTESY.fullmatch(clause):
                clauses.append((clause, mark if index == len(parts) - 1 else ""))
    return clauses


def _withdrawal_target(clause):
    named = _TARGET.match(clause)
    mentions = list(_CLOCK.finditer(clause))
    if named and not mentions:
        target = None
        rest = clause[named.end() :]
    elif len(mentions) == 1 and mentions[0].start() == 0:
        target = _clock_value(mentions[0])
        if target is None:
            return None
        rest = clause[mentions[0].end() :]
    else:
        return None

    explicit = _TARGET_DETAIL.sub("", rest, count=1)
    if _STOP.fullmatch(explicit) or _INQUIRY_WITHDRAWAL.fullmatch(clause):
        return (target,)
    return None


def _shape(operation, state, raw):
    spec = _FLAT.get(operation)
    if (
        spec is None
        or operation not in _DOMAIN
        or state != _STATE
        or not isinstance(raw, Mapping)
        or raw.keys() != spec.defaults.keys()
        or any(value is not None and not isinstance(value, str) for value in raw.values())
    ):
        return None
    if raw["intent"] in ("reservation", state) or (
        raw["intent"] is None and spec.allows_null_intent
    ):
        return spec
    return None


def _candidate(spec, action, selected_time=None):
    return {
        **spec.defaults,
        "intent": "reservation",
        "user_action": action,
        "selected_time": selected_time,
    }


def _has_other_activity(operation, utterance):
    return any(
        context.search(utterance)
        for other, context in _DISTINCT_ACTIVITY.items()
        if other != operation
    )


def _has_outside_inquiry(utterance):
    return any(
        (_OUTSIDE_CONTEXT.search(sentence) or _PARKING_LOOKUP.search(sentence))
        and ("?" in mark or "？" in mark or _CLOCK.search(sentence))
        for sentence, mark, _, _ in _sentences(utterance)
    )


def _actual_inquiry(operation, utterance, options, offered):
    if _has_other_activity(operation, utterance) or _has_outside_inquiry(utterance):
        return False
    return _proves_other_time_inquiry(operation, utterance, options) or _expanded_inquiry(
        operation, utterance, offered
    )


def _offered_choice(operation, clauses, offered):
    if len(clauses) not in {1, 2}:
        return None
    if len(clauses) == 2:
        withdrawal = _withdrawal_target(clauses[0][0])
        if withdrawal is None or withdrawal[0] is None or withdrawal[0] in offered:
            return None
    clause, mark = clauses[-1]
    clocks = list(_CLOCK.finditer(clause))
    if (
        len(clocks) != 1
        or "?" in mark
        or "？" in mark
        or _RELATIVE_SLOT.search(clause)
        or _SCOPE_BLOCKERS.search(clause)
        or _CONDITIONAL_PREFIX.search(clause)
    ):
        return None
    clock = clocks[0]
    choice = _CHOICE.fullmatch(clause[clock.end() :])
    if not _ACCEPT_PREFIX.fullmatch(clause[: clock.start()]) or choice is None:
        return None
    activity = choice["activity"]
    if activity and not re.fullmatch(_ACTIVITY[operation], activity):
        return None
    return offered.get(_clock_value(clock))


def _party_count(value):
    match = _PARTY.fullmatch(value)
    token = match["count"] if match else value
    return (
        int(token)
        if len(token) <= 3 and token.isascii() and token.isdecimal()
        else _PARTY_WORDS.get(token)
    )


def _matches_existing_scope(operation, utterance, existing):
    if operation == "hair_salon_extraction":
        requested = {re.sub(r"\s+", "", item) for item in _HAIR_SERVICE.findall(utterance)}
        current = re.sub(r"\s+", "", existing.get("service_type") or "")
        return not requested or requested == {current}
    if operation in {"restaurant_extraction", "study_room_extraction"}:
        if _PARTY_INCREASE.search(utterance):
            return False
        current = _party_count(str(existing.get("party_size") or "").strip())
        compositions = list(_PARTY_COMPOSITION.finditer(utterance))
        if compositions:
            if len(compositions) != 1 or current is None:
                return False
            (found,) = compositions
            if (
                _PARTY_UNCERTAIN.match(utterance, found.end())
                or _PARTY.search(utterance[: found.start()])
                or _PARTY.search(utterance[found.end() :])
            ):
                return False
            return _party_count(found["adults"]) + _party_count(found["children"]) == current
        mentions = list(_PARTY.finditer(utterance))
        if not mentions:
            return True
        if current is None:
            return False
        if len(mentions) > 1:
            clauses = _source_clauses(utterance)
            if not clauses or any(mention["role"] for mention in mentions):
                return False
            counted = [clause for clause, _ in clauses if _PARTY.search(clause)]
            if len(counted) != len(mentions):
                return False
            # A separate count can only repeat the total or belong to the actual inquiry.
            inquiries = [clause for clause in counted if not _PARTY_RESTATEMENT.fullmatch(clause)]
            if len(inquiries) > 1 or any(
                not (
                    (_CLOCK.search(clause) or _REFERENCE.match(clause))
                    and _DOMAIN[operation].search(clause)
                    and _INQUIRY_END.search(clause)
                )
                for clause in inquiries
            ):
                return False
        return all(
            not _PARTY_UNCERTAIN.match(utterance, mention.end())
            and _party_count(mention["count"]) == current
            for mention in mentions
        )
    return True


def recover_wrong_reservation_action(operation, state, utterance, options, raw, error, *, existing):
    """Discard a malformed collection delta only when the source proves the replacement."""
    spec = _shape(operation, state, raw)
    if spec is None or raw["user_action"] != _COLLECT or type(error) is not ValueError:
        return None
    expected = f"user_action must be one of {sorted(spec.actions_by_state[state])}"
    if raw["intent"] == state:
        expected = "intent must be reservation" + (" or null" if spec.allows_null_intent else "")
    if str(error) != expected:
        return None
    offered = _offered_clocks(options)
    clauses = _source_clauses(utterance)
    if not offered or not clauses or _OTHER_CHANGE.search(utterance):
        return None
    selection = _offered_choice(operation, clauses, offered)
    if selection is not None:
        if not _matches_existing_scope(operation, clauses[-1][0], existing):
            return None
        return _candidate(spec, _SELECT, selection), ACTION_REASON
    if any(
        _CHOICE.fullmatch(clause[clock.end() :])
        for clause, _ in clauses
        for clock in _CLOCK.finditer(clause)
    ):
        return None
    withdrawals = [_withdrawal_target(clause) for clause, _ in clauses]
    if any(withdrawals):
        # The new request must name a clock distinct from the explicit first withdrawal.
        if len(clauses) != 2 or withdrawals[0] is None or withdrawals[1] is not None:
            return None
        target = withdrawals[0][0]
        inquiry, mark = clauses[1]
        clocks = list(_CLOCK.finditer(inquiry))
        if target is None or len(clocks) != 1 or _clock_value(clocks[0]) == target:
            return None
        utterance = inquiry + mark
    if _matches_existing_scope(operation, utterance, existing) and _actual_inquiry(
        operation, utterance, options, offered
    ):
        return _candidate(spec, _ASK), ACTION_REASON
    return None


def preserve_withdrawn_reservation_inquiry(operation, state, utterance, options, raw):
    """Hold only when one source-proven inquiry is followed by its explicit withdrawal."""
    spec = _shape(operation, state, raw)
    if spec is None or raw["user_action"] not in {_ASK, _COLLECT}:
        return None
    offered = _offered_clocks(options)
    clauses = _source_clauses(utterance)
    if not offered or clauses is None or len(clauses) != 2 or _OTHER_CHANGE.search(utterance):
        return None
    (inquiry, mark), (withdrawal, _) = clauses
    if _has_other_activity(operation, inquiry) or _has_outside_inquiry(inquiry + mark):
        return None
    clocks = list(_CLOCK.finditer(inquiry))
    if len(clocks) != 1:
        return None
    time = _clock_value(clocks[0])
    if time is None or time in offered:
        return None
    target = _withdrawal_target(withdrawal)
    if target is None or target[0] not in (None, time):
        return None
    inquiry_context = _DOMAIN[operation].search(inquiry) or (
        operation == "restaurant_extraction" and _RESTAURANT_PARTY.search(inquiry)
    )
    if not (
        _actual_inquiry(operation, inquiry + mark, options, offered)
        or (inquiry_context and _INQUIRY_ANCHOR.search(inquiry))
    ):
        return None
    return _candidate(spec, "unknown"), WITHDRAWAL_REASON
