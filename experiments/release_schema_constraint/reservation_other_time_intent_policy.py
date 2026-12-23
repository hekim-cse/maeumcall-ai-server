"""Repair the state name copied into intent on a proven off-list inquiry."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _ADJACENT_HOLD,
    _AFFIRM,
    _AVAILABILITY,
    _CLOCK,
    _COMMA,
    _FILLER,
    _FOREIGN_BOOKING,
    _SHORT_TARGET,
    _WITHDRAW_ACTION,
    _clock_value,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _THIRD_PARTY,
    _sentences,
)
from experiments.release_schema_constraint.reservation_cross_sentence_policy import _OTHER_ROLE
from experiments.release_schema_constraint.reservation_time_contract_policy import (
    _FAMILY_BOOKING_OWNER,
)
from experiments.release_schema_constraint.schema import _FLAT

_ACTION = "ask_other_time"
_REASON = "other_time_intent_recovered"
_TIME_SUFFIX = r"\s*(?:쯤|경)?\s*(?:부터(?:도|는)?|에도|에는|에|도|은|는)?\s*"
_CONTINUED_AVAILABILITY = r"(?:(?:아직(?:도)?|여전히)\s*)?"
_DIRECT_QUESTION = r"(?:가능(?:하나요|한가요|할까요|합니까)|있(?:나요|을까요|습니까)|되나요)"
_INDIRECT_QUESTION = (
    r"(?:가능(?:한지|할지)|있(?:는지|을지)|되는지)\s*"
    r"(?:확인해|알아봐|봐)\s*주(?:세[요욥]|실래요|실\s*수\s*있(?:나요|을까요))"
)
_BOOKING_CONTEXT = {
    "hospital_extraction": (
        rf"(?:(?:재활\s*)?진료(?:를|가)?\s*)?{_CONTINUED_AVAILABILITY}(?:받을\s*수\s*)?"
    ),
    "restaurant_extraction": r"(?:(?:[0-9]+|[한두세네]|다섯|여섯)\s*명이\s*앉을\s*)?(?:(?:식사|자리)(?:가|도|를)?\s*)?",
    "hair_salon_extraction": (
        r"(?:(?:시술|커트|염색|다운펌|펌)(?:을|를|이|가)?\s*)?"
        r"(?:(?:시술\s*)?받을\s*수\s*)?"
    ),
    "study_room_extraction": (
        r"(?:(?:시작할\s*수\s*있는\s*방(?:이|도)?|입실\s*가능한\s*방(?:이|도)?|"
        r"(?:입실할|쓸|이용할|시작할)\s*수)\s*)?"
    ),
}
_INQUIRY_TAILS = {
    operation: re.compile(
        rf"{_TIME_SUFFIX}{_CONTINUED_AVAILABILITY}{booking}"
        rf"{_CONTINUED_AVAILABILITY}(?:{_DIRECT_QUESTION}|{_INDIRECT_QUESTION})\s*$"
    )
    for operation, booking in _BOOKING_CONTEXT.items()
}
_TERMINATED_INQUIRY = re.compile(
    r"(?:문의|질문|확인|조회|확정)(?:은|는|을|를|이|도)?\s*"
    r"(?:취소|철회|보류|하지\s*(?:않|말)|안\s*해|(?:안|못)\s*하|아니)|"
    r"아니\s*[,，]?\s*됐어요"
)
_OUTSIDE_CONTEXT = re.compile(
    r"셔틀|픽업|택배|(?:자료|링크)\s*(?:전달|공유)|(?:케이크|안경|선물)\s*(?:수령|픽업|찾)|"
    r"(?:회의|면담|면접|발표|공연)\s*(?:의\s*)?(?:시각|시간|일정|시작)|"
    r"다른\s*팀|(?:있|되|가능하)냐(?:고|는)|(?:묻|물어봤|문의했|질문했)"
)
_EXAMPLE_PREFIX = re.compile(r"(?:^|\s)(?:예(?:를\s*들(?:어|면)|시로)|가령)(?=\s|[,，])")
_INQUIRY_REFERENCE = (
    r"^\s*(?:방금|아까|앞서|지금)\s*(?:(?:말씀드린|말한|물어본)\s*)?"
    r"(?:(?:다른\s*)?(?:시간|시각)\s*)?(?:문의|질문|말)(?:은|는|이|가)\s*"
)
_REFERENCED_INQUIRY = re.compile(_INQUIRY_REFERENCE)
_INQUIRY_AS_EXAMPLE = re.compile(
    _INQUIRY_REFERENCE + r"(?:그냥\s*)?"
    r"(?:예시(?:였|로\s*(?:말했|말씀드렸|든\s*거|여쭤봤))|예를\s*든\s*거)"
)
_RESTATED_BOOKING = re.compile(
    r"예약(?:\s*건)?(?:을|를)\s*(?:말씀드린|말한|여쭤본|물어본)\s*"
    r"(?:거(?:예요|에요|였습니다)|겁니다|것(?:이에요|입니다))\s*$"
)
_NO_FURTHER_CHECK = re.compile(
    r"(?:(?:더|다시|추가로)\s*)?(?:확인|조회)\s*(?:해\s*)?(?:주실\s*)?"
    r"필요(?:는|가)?\s*없(?:어요|습니다)\s*$"
)
_QUOTED_SPAN = re.compile(r""""[^"]*"|'[^']*'|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』""")
# Private-use marker carries only ownership through sentence and comma splitting.
_QUOTED_FOREIGN_OWNER = "\ue000"
_DISCOURSE_FILLER = _FILLER | {"아뇨", "아니요", "사실", "사실은", "실은", "그러니까", "정확히는"}
_OWN_BOOKING_HEAD = r"^\s*(?:제|내|저의|저희(?:의)?)\s*(?:예약|진료|식사|시술|스터디룸)"
_OWN_BOOKING = re.compile(_OWN_BOOKING_HEAD)
_INQUIRY_WORD = r"(?:문의|질문|여쭤본\s*(?:거|것|말)|물어본\s*(?:거|것|말))"
_INQUIRY_WORD_PATTERN = re.compile(_INQUIRY_WORD)
_NEGATED_OWN_BOOKING = re.compile(
    _OWN_BOOKING_HEAD + r"\s*(?:(?:은|는|이|가)?\s*(?:말고|아니|외에|빼고)|"
    r"(?:이?랑|과|와|하고)(?:은|는)?\s*(?:(?:상관|관계|관련)\s*(?:이|가)?\s*없|별개)|"
    rf"(?:에\s*(?:관한|대한)|관련)\s*{_INQUIRY_WORD}\s*(?:은|는|이|가)?\s*아니)"
)
_CONDITION_VERB = r"(?:맞|되|가능하|괜찮)(?:으)?(?:시)?면"
_CONDITIONAL_MARKER = re.compile(rf"만약|가정|조건부|미정|확인\s*중|{_CONDITION_VERB}")
_CONDITIONAL_PREFIX = re.compile(rf"(?:{_CONDITIONAL_MARKER.pattern}|(?:안|못)\s+)")
_NOT_YET = re.compile(r"(?<![가-힣])아직(?:도)?(?![가-힣])")
_DETACHED_CONDITION = re.compile(
    r"(?:만약\s*)?(?:(?:(?:제|저희|그날|기존)\s*)?"
    r"(?:일정|시간|시각|스케줄)\s*(?:이|가|만)?\s*)?"
    rf"{_CONDITION_VERB}(?=\s|요?$)"
)


def _unquoted_speech(quote: re.Match[str]) -> str:
    contents = quote[0][1:-1].strip()
    # Retain the ownership signal without admitting quoted questions or actions.
    if _FAMILY_BOOKING_OWNER.search(contents) or _FOREIGN_BOOKING.search(contents):
        return f" {_QUOTED_FOREIGN_OWNER} "
    return " "


def _withdraws_inquiry(target: str) -> bool:
    demonstrative = _SHORT_TARGET.match(target)
    if demonstrative:
        target = target[demonstrative.end() :].lstrip()
        if target == "됐어요":
            return True
    return bool(_NO_FURTHER_CHECK.fullmatch(target) or _WITHDRAW_ACTION.fullmatch(target))


def _proves_other_time_inquiry(
    operation: str, utterance: str, alternative_times: Sequence[str]
) -> bool:
    offered = _offered_clocks(alternative_times) if isinstance(alternative_times, Sequence) else {}
    if not offered:
        return False

    inquiries = 0
    adjacent_inquiry = False
    foreign_booking = False
    inquiry_tail = _INQUIRY_TAILS[operation]
    spoken = _QUOTED_SPAN.sub(_unquoted_speech, utterance)
    for sentence, mark, _, quoted in _sentences(spoken):
        if quoted:
            return False  # Unbalanced quotes leave the speaker's scope unclear.
        if _TERMINATED_INQUIRY.search(sentence) or _ADJACENT_HOLD.fullmatch(sentence.strip()):
            return False
        if inquiries and _INQUIRY_AS_EXAMPLE.search(sentence):
            return False
        if _EXAMPLE_PREFIX.search(sentence):
            adjacent_inquiry = False
            continue

        conditional = False
        continues_reference = False
        clauses = _COMMA.split(sentence)
        for index, clause in enumerate(clauses):
            clause = clause.strip()
            if not clause or clause in _DISCOURSE_FILLER:
                continue
            follows_inquiry, adjacent_inquiry = adjacent_inquiry, False
            reference = _REFERENCED_INQUIRY.match(clause) if inquiries else None
            target = clause[reference.end() :] if reference else clause
            same_inquiry = reference is not None or continues_reference
            continues_reference = reference is not None and not target
            interrogative = index == len(clauses) - 1 and bool(set(mark) & {"?", "？"})
            if (same_inquiry or follows_inquiry) and (
                _DETACHED_CONDITION.match(target)
                or (not interrogative and _withdraws_inquiry(target))
            ):
                return False
            foreign_mention = (
                _QUOTED_FOREIGN_OWNER in clause
                or _FAMILY_BOOKING_OWNER.search(clause)
                or _FOREIGN_BOOKING.search(clause)
            )
            if foreign_mention:
                if not interrogative and (
                    same_inquiry or (follows_inquiry and _RESTATED_BOOKING.search(clause))
                ):
                    return False
                foreign_booking = True
                continue
            if _NEGATED_OWN_BOOKING.match(clause):
                if not interrogative and (
                    same_inquiry or (follows_inquiry and _INQUIRY_WORD_PATTERN.search(clause))
                ):
                    return False
                foreign_booking = True
                continue
            if _OWN_BOOKING.match(clause):
                if foreign_booking:
                    conditional = False  # The caveat described the preceding booking.
                foreign_booking = False
            mentions = list(_CLOCK.finditer(clause))
            split_at = mentions[-1].end() if mentions else len(clause)
            tail = clause[split_at:]
            direct_inquiry = bool(inquiry_tail.fullmatch(tail))
            # '아직' inside the matched availability question asks if a slot
            # remains open. Elsewhere it can introduce unresolved context.
            caveat_text = clause[:split_at] if direct_inquiry else clause
            conditional = conditional or bool(
                _CONDITIONAL_PREFIX.search(clause) or _NOT_YET.search(caveat_text)
            )
            if (
                conditional
                or foreign_booking
                or _OTHER_ROLE.search(clause)
                or _THIRD_PARTY.search(clause)
                or _OUTSIDE_CONTEXT.search(clause)
            ):
                continue
            if not mentions:
                if _AFFIRM.search(clause):
                    return False
                continue
            if not direct_inquiry:
                if _AFFIRM.search(tail) or ("?" in mark and _AVAILABILITY.search(tail)):
                    return False
                continue
            if len(mentions) != 1:
                return False
            value = _clock_value(mentions[0])
            if value is None or value in offered:
                return False
            inquiries += 1
            adjacent_inquiry = True

    return inquiries == 1


def recover_other_time_intent(
    operation: str,
    state: str,
    utterance: str,
    alternative_times: Sequence[str],
    raw: Any,
    error: ValueError,
) -> tuple[dict[str, Any], str] | None:
    """Correct only intent, for subsequent validation by the native state contract."""
    spec = _FLAT.get(operation)
    if (
        operation not in _INQUIRY_TAILS
        or spec is None
        or state not in spec.alternative_states
        or _ACTION not in spec.actions_by_state.get(state, ())
    ):
        return None

    expected_error = (
        "intent must be reservation or null"
        if spec.allows_null_intent
        else "intent must be reservation"
    )
    if (
        type(error) is not ValueError
        or str(error) != expected_error
        or not isinstance(raw, Mapping)
        or raw.keys() != spec.defaults.keys()
        or raw["intent"] != state
        or raw["user_action"] != _ACTION
        or any(
            raw[field] is not None and (not isinstance(raw[field], str) or raw[field].strip())
            for field in spec.field_names
        )
        or not _proves_other_time_inquiry(operation, utterance, alternative_times)
    ):
        return None

    return {**raw, "intent": "reservation"}, _REASON
