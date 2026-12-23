"""Keep the current reservation when the source turn proves no new inquiry."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _AVAILABILITY,
    _CLOCK,
    _COMMA,
    _FILLER,
    _FOREIGN_BOOKING,
    _clock_value,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _THIRD_PARTY,
    _sentences,
)
from experiments.release_schema_constraint.reservation_time_contract_policy import (
    _FAMILY_BOOKING_OWNER,
)
from experiments.release_schema_constraint.schema import _FLAT

_ACTION = "ask_other_time"
_HOLD = "unknown"
_STATE = "reservation_unavailable"

_FOCUS = r"(?:시간|시각|자리)"
_QUESTION = r"(?:문의|질문)"
_PREVIOUS = r"(?:방금|아까|앞서|지금)(?:\s*(?:여쭤본|물어본|말씀(?:드린|하신)|말한))?\s*"
_WITHDRAW_TARGET = (
    rf"(?:{_PREVIOUS}(?:시작\s*)?(?:{_FOCUS}\s*)?{_QUESTION}|"
    rf"{_PREVIOUS}(?:시작\s*)?{_FOCUS}|"
    rf"(?:그|이)\s*(?:{_FOCUS}\s*{_QUESTION}|{_QUESTION}|{_FOCUS}|건)|"
    rf"(?:{_FOCUS}\s*)?{_QUESTION})"
    r"\s*(?:은|는|이|가|을|를)?\s*"
)
_WITHDRAW_ACTION = (
    r"(?:(?:확인|조회)(?:을|를)?\s*)?"
    r"(?:(?:취소|철회|보류)\s*(?:할[게래]요|합니다|하겠습니다|해요|해\s*주세[요욥])|"
    r"없던\s*(?:걸로|것으로)\s*해\s*주세[요욥]|"
    r"(?:확인|조회)\s*하지\s*(?:말아\s*주세[요욥]|마세[요욥]|"
    r"않으셔도\s*(?:돼요|됩니다)|않아도\s*(?:돼요|됩니다))|"
    r"됐어요)"
)
_NAMED_WITHDRAWAL = re.compile(rf"{_WITHDRAW_TARGET}{_WITHDRAW_ACTION}")
_ADJACENT_WITHDRAWAL = re.compile(rf"(?:{_WITHDRAW_TARGET})?{_WITHDRAW_ACTION}")

_MEANING_QUESTION = re.compile(
    r"(?:시각|시간)(?:인가요|입니까|이라는\s*말씀인가요)|"
    r"(?:시작|종료|도착|입실|접수)(?:하는|해야\s*하는|하면\s*되는)\s*"
    r"(?:건가요|거예요)|같은\s*테이블에\s*앉는\s*건가요"
)
_READBACK = re.compile(
    r"(?:맞나요|맞죠|이었죠|였죠|제대로\s*들었는지|잘\s*들었는지)|"
    r"다시\s*(?:한\s*번\s*)?(?:말씀해|알려)\s*주(?:세[요욥]|실래요)"
)
_MEMBERSHIP_ENDING = r"(?:는지|나요|을까요|어(?:요)?|습니까|죠|지요)"
_OFFERED_MEMBERSHIP = re.compile(
    r"(?:선택지|목록|대안|후보)(?:\s*(?:목록|리스트))?\s*(?:안\s*)?에(?:도|는)?\s*"
    rf"(?:(?:들어\s*)?있(?:었)?{_MEMBERSHIP_ENDING}|"
    rf"포함\s*(?:(?:돼|되어)\s*있(?:었)?{_MEMBERSHIP_ENDING}|"
    rf"(?:됐|되었){_MEMBERSHIP_ENDING}))"
)
_TIME_OFFSET = (
    r"(?:(?:약|한)\s*)?(?:[0-9]{1,4}|[한두세네다섯여섯일이삼사오육칠팔구십반열스무]{1,8})"
    r"\s*(?:분|시간)"
)
_RELATIVE_SLOT = re.compile(
    rf"(?:(?P<anchor>보다|에서|기준(?:으로)?)\s*(?:{_TIME_OFFSET})?|{_TIME_OFFSET})\s*"
    r"(?:더\s*)?(?:앞|뒤|전|후|이전|이후|일찍|늦(?:은|게)?|"
    r"빠[르른를]|이[르른를]|당[기긴길겨겼]|미[루룬룰뤄뤘])"
)
_EXPLICIT_TARGET_PREFIX = re.compile(r"\s*(?:인\s*)?")
_TOPIC_PARTICLE = re.compile(r"\s*[은는이가](?![가-힣])")
_EXCLUDED_SLOT = re.compile(
    r"\s*(?:[은는을를이가]\s*)?(?:말고|빼(?:고|면)|제외(?:하|한)|뺀|아닌|외에)"
)
_ORDINAL_OPTION = re.compile(
    r"(?:첫\s*(?:번째|시간|시각)|(?:두|세)\s*번째)|"
    r"(?:안내|제시|제안)\s*(?:해\s*)?(?:주신|하신)?\s*(?:두|세)\s*(?:시간|시각)"
)
_NEW_ALTERNATIVE = re.compile(
    r"(?:다른|새로운|별도)\s*(?:시간대?|시각|자리)|"
    r"(?:시간대?|시각|자리)\s*(?:를|을)?\s*(?:더|추가로)\s*(?:알려|찾아)|"
    r"(?:그|두)\s*(?:시간대?|시각|자리)\s*말고"
)
_ACTIVE_QUESTION = re.compile(
    r"(?:되는지|되나요|될까요|가능한지|가능한가요|가능할까요)|"
    r"(?:있나요|있을까요|있는지)|(?:다른\s*시간|시간대).*(?:있|알려)"
)
_COMMITMENT = re.compile(
    r"(?:으로|로|부터)\s*(?:예약해|예약\s*잡아|잡아|확정해|변경해|바꿔|선택해)"
    r"\s*주(?:세[요욥]|실래요)|"
    r"(?:으로|로|부터)\s*(?:예약\s*(?:할게요|하겠습니다)|부탁드(?:려요|립니다)|"
    r"(?:할|갈|쓸|잡을|진행할|정할|선택할)게요|(?:하|가|쓰|진행하|정하|선택하)겠습니다)|"
    r"(?:날짜|예약일)(?:은|는|을|를)?\s*(?:변경해|바꿔)\s*주(?:세[요욥]|실래요)"
)
_OTHER_SPEAKER = re.compile(
    r"(?:다른|옆|앞)\s*(?:팀|모임|손님)|"
    r"(?:앞|옆)에\s*계신\s*(?:분|손님)|"
    r"옆방(?:을\s*(?:쓰|이용하)는)?\s*(?:팀|모임)|"
    r"(?:아버지|어머니|부모님|배우자|형제|동생|언니|누나|형|오빠|아내|남편)"
    r"\s*(?:께서|가|이|은|는|의)"
)
_REPORTED_INQUIRY = re.compile(r"문의|질문|알아보고|물어봤|되냐|가능한지|되는지|쓸\s*수")
_REPORTED_SCOPE = re.compile(
    r"자기\s*(?:예약|진료|시술|방|염색|커트)|공지에|"
    r"(?:있|했|됐|좋)대요|더라고요|(?:문의|질문)이\s*있었어요"
)
_OWN_BOOKING = re.compile(r"(?<![가-힣])(?:제|내|저희|우리)\s*(?:예약|진료|시술|식사|방|스터디룸)")


def _other_booking(clause: str) -> bool:
    if _OWN_BOOKING.search(clause):
        return False
    return bool(
        _FAMILY_BOOKING_OWNER.search(clause)
        or _FOREIGN_BOOKING.search(clause)
        or (
            _REPORTED_SCOPE.search(clause)
            and (_THIRD_PARTY.search(clause) or _OTHER_SPEAKER.search(clause))
        )
    )


def _hold_reason(
    utterance: str,
    offered: Mapping[tuple[int, int], str],
    *,
    additional_lookup: re.Pattern[str] | None = None,
) -> str | None:
    """Require a positive hold cue and no competing request in the speaker's turn."""
    reason = None
    active_inquiries = 0
    adjacent_inquiry = False
    for sentence, mark, _, quoted in _sentences(utterance):
        # A quoted booking, withdrawal or inquiry cannot establish the speaker's scope.
        if quoted:
            return None
        clauses = [part.strip() for part in _COMMA.split(sentence) if part.strip()]
        scoped = [(clause, _other_booking(clause)) for clause in clauses]
        own_text = " ".join(clause for clause, other_booking in scoped if not other_booking)
        sentence_values, relative_slot = _question_time_targets(own_text)
        only_offered = bool(sentence_values) and sentence_values <= offered.keys()
        for index, (clause, other_booking) in enumerate(scoped):
            if clause in _FILLER:
                continue
            follows_inquiry, adjacent_inquiry = adjacent_inquiry, False
            interrogative = index == len(clauses) - 1 and bool(set(mark) & {"?", "？"})
            values = {_clock_value(match) for match in _CLOCK.finditer(clause)}
            own_booking = _OWN_BOOKING.search(clause)
            if other_booking:
                if values and _REPORTED_INQUIRY.search(clause) and reason is None:
                    reason = "reask_hold_third_party"
                continue
            if not interrogative and _COMMITMENT.search(clause):
                return None
            if not interrogative and (
                _NAMED_WITHDRAWAL.fullmatch(clause)
                or (follows_inquiry and _ADJACENT_WITHDRAWAL.fullmatch(clause))
            ):
                if active_inquiries <= 1:
                    active_inquiries = 0
                    reason = "reask_hold_withdrawal"
                continue
            new_alternative = _NEW_ALTERNATIVE.search(clause)
            # A list membership question is a single cue. Strip only its span
            # so a separate availability question in the same clause survives.
            remaining, membership_checks = _OFFERED_MEMBERSHIP.subn(" ", clause)
            availability_question = _ACTIVE_QUESTION.search(remaining)
            renewed_lookup = (
                reason == "reask_hold_withdrawal"
                and additional_lookup is not None
                and additional_lookup.search(remaining)
            )
            option_check = (
                membership_checks or _MEANING_QUESTION.search(clause) or _READBACK.search(clause)
            )
            if (only_offered or (not sentence_values and _ORDINAL_OPTION.search(clause))) and (
                not relative_slot
                and not new_alternative
                and not availability_question
                and not renewed_lookup
                and option_check
            ):
                if reason is None:
                    reason = "reask_hold_offered_check"
                continue
            # An explicit availability question can use a relative time or omit
            # a time entirely. The prior option check does not cancel that inquiry.
            if (
                (relative_slot and option_check)
                or availability_question
                or renewed_lookup
                or (
                    (new_alternative or own_booking or values - offered.keys() or interrogative)
                    and _AVAILABILITY.search(remaining)
                )
            ):
                active_inquiries += 1
                adjacent_inquiry = True
    return reason if active_inquiries == 0 else None


def _question_time_targets(text: str) -> tuple[set[tuple[int, int] | None], bool]:
    clocks = list(_CLOCK.finditer(text))
    reference_positions: set[int] = set()
    subject_positions: set[int] = set()
    clock_index = 0
    implicit_target = any(_EXCLUDED_SLOT.match(text, clock.end()) for clock in clocks)
    for modifier in _RELATIVE_SLOT.finditer(text):
        while clock_index < len(clocks) and clocks[clock_index].end() <= modifier.start():
            clock = clocks[clock_index]
            if _TOPIC_PARTICLE.match(text, clock.end()):
                subject_positions.add(clock.start())
            clock_index += 1
        if modifier.group("anchor") is not None and clock_index:
            reference = clocks[clock_index - 1]
            if not text[reference.end() : modifier.start()].strip():
                reference_positions.add(reference.start())
                subject_positions.discard(reference.start())
        prefix = _EXPLICIT_TARGET_PREFIX.match(text, modifier.end())
        assert prefix is not None
        # A target may follow the comparison or precede its reference as the subject.
        named_target = _CLOCK.match(text, prefix.end()) is not None or bool(subject_positions)
        implicit_target |= not named_target
    return {
        _clock_value(clock) for clock in clocks if clock.start() not in reference_positions
    }, implicit_target


def guard_reask_hold(
    operation: str,
    state: str,
    utterance: str,
    alternative_times: Sequence[str],
    raw: Any,
    *,
    additional_lookup: re.Pattern[str] | None = None,
) -> tuple[dict[str, Any], str] | None:
    """Return a minimal validated-action candidate for a proven hold before transition."""
    spec = _FLAT.get(operation)
    if (
        spec is None
        or state != _STATE
        or not {_ACTION, _HOLD} <= spec.actions_by_state.get(state, ())
        or not isinstance(raw, Mapping)
        or raw.keys() != spec.defaults.keys()
        or raw["user_action"] != _ACTION
        or (
            raw["intent"] != "reservation"
            and not (spec.allows_null_intent and raw["intent"] is None)
        )
        or any(raw[field] is not None for field in spec.field_names)
    ):
        return None
    offered = _offered_clocks(alternative_times)
    if not offered:
        return None
    reason = _hold_reason(utterance, offered, additional_lookup=additional_lookup)
    return ({**raw, "user_action": _HOLD}, reason) if reason else None
