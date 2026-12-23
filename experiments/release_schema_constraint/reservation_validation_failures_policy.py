"""Source-proven recovery of reservation validation failures in the VF experiment."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _CLOCK,
    _COMMA,
    _clock_value,
    _intent,
    _normalize_clock,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _SCOPE_BLOCKERS,
    _THIRD_PARTY,
    _sentences,
)
from experiments.release_schema_constraint.reservation_inquiry_withdrawal_policy import (
    _INQUIRY_WITHDRAWAL,
    guard_with_inquiry_withdrawal,
)
from experiments.release_schema_constraint.reservation_other_time_intent_policy import (
    _CONDITIONAL_MARKER,
    _CONDITIONAL_PREFIX,
    _DETACHED_CONDITION,
    _EXAMPLE_PREFIX,
    _INQUIRY_AS_EXAMPLE,
    _OUTSIDE_CONTEXT,
    _TERMINATED_INQUIRY,
    _proves_other_time_inquiry,
    _withdraws_inquiry,
)
from experiments.release_schema_constraint.reservation_reask_hold_policy import (
    _RELATIVE_SLOT,
    _other_booking,
)
from experiments.release_schema_constraint.schema import _FLAT

FIELD_CONFLICT_REASON = "validation_field_conflict_recovered"
INQUIRY_EVIDENCE_REASON = "validation_inquiry_evidence_recovered"
COMBINED_REASON = "validation_conflict_and_evidence_recovered"

_STATE = "reservation_unavailable"
_ASK = "ask_other_time"
_SELECT = "select_alternative_time"
_HOLD = "unknown"
_DOMAIN = {
    "hospital_extraction": re.compile(r"진료|초진|외래|접수"),
    "restaurant_extraction": re.compile(r"좌석|테이블|앉|식사|자리"),
    "hair_salon_extraction": re.compile(r"커트|염색|시술|펌|다운펌|손님"),
    "study_room_extraction": re.compile(r"입실|스터디룸|방"),
}
_INQUIRY_END = re.compile(
    r"(?:있(?:나요|을까요|는지(?:도)?)|(?:가능한지|되는지)(?:도)?|"
    r"(?:가능|될|있을)(?:한가요|한지|한지도|할까요|까요))"
    r"(?:\s*(?:확인|조회)(?:해\s*주(?:세요|실래요)|\s*부탁드(?:려요|립니다))|"
    r"\s*(?:봐|알아봐|알려)\s*주(?:세요|실래요))?\s*$"
)
_REFERENCE = re.compile(r"^(?:그때|그\s*(?:시간|시각)\s*(?:에|부터)?)\s*")
_REFERENCE_ANCHOR = re.compile(r"(?:갈|도착할|모일)\s*수\s*있|도착하면|모일\s*수\s*있는")
_CHANGE = re.compile(r"(?:바꿔|변경해|정정해|취소해)\s*주|말고|대신")
_WITHDRAWAL = re.compile(
    r"(?:(?:방금\s*)?(?:물어본|문의한)\s*(?:시간|시각)|그\s*(?:시간|시각))"
    r"(?:은|는)?\s*(?:더|따로)?\s*(?:확인|조회|알아보).*"
    r"(?:말아\s*주세요|않으셔도\s*(?:돼요|괜찮아요)|건너뛰고|멈춰\s*주세요)\s*$"
)
_EXPLICIT_TIME_WITHDRAWAL = re.compile(
    r"(?:은|는|도)?\s*(?:(?:좌석|자리|진료|입실|방)(?:은|는)?\s*)?"
    r"(?:조회|확인)\s*(?:하지\s*않으셔도|안\s*해\s*주셔도)\s*돼요|"
    r"(?:은|는|도)?\s*알아봐\s*주지\s*않으셔도\s*돼요"
)
_ACCEPT_END = re.compile(
    r"\s*(?:으?로|부터)\s*.*(?:예약\s*부탁드(?:려요|립니다)|(?:예약해|잡아)\s*주세요)\s*$"
)
_EXAMPLE_ATTRIBUTION = re.compile(
    r"^(?:(?:이|그)\s*(?:건|거는|것은)|(?:방금|아까)\s*(?:말한|물어본)\s*(?:건|거는|것은))"
    r"\s*(?:그냥\s*)?(?:예시|가정)(?:예요|였어요|입니다|이었어요)\s*$"
)
_FOREIGN_ATTRIBUTION = re.compile(
    r"^(?:(?:이|그)\s*(?:건|문의는|질문은)\s*)?"
    r"(?:친구|지인|동료|보호자|가족|동생|형제|부모님|누나|언니|형|오빠)(?:의)?\s*"
    r"(?:(?:진료|식사|시술|커트|방|예약)\s*)?(?:문의|질문)(?:예요|였어요|입니다|이었어요)\s*$"
)


def _expanded_inquiry(operation, utterance, offered):
    active = []
    reference = None
    for sentence, mark, _, quoted in _sentences(utterance):
        if quoted or _EXAMPLE_PREFIX.search(sentence):
            return False
        for clause in _COMMA.split(sentence.strip()):
            clause = clause.strip()
            if not clause:
                continue
            if _DETACHED_CONDITION.match(clause) or (
                active
                and (
                    _INQUIRY_AS_EXAMPLE.search(clause)
                    or _EXAMPLE_ATTRIBUTION.fullmatch(clause)
                    or _FOREIGN_ATTRIBUTION.fullmatch(clause)
                )
            ):
                return False
            if _other_booking(clause):
                reference = None
                continue
            if (
                _INQUIRY_WITHDRAWAL.fullmatch(clause)
                or _WITHDRAWAL.fullmatch(clause)
                or (active and _withdraws_inquiry(clause))
            ):
                if len(active) != 1:
                    return False
                active.clear()
                reference = None
                continue
            if (
                _TERMINATED_INQUIRY.search(clause)
                or _CHANGE.search(clause)
                or _CONDITIONAL_MARKER.search(clause)
            ):
                return False
            mentions = list(_CLOCK.finditer(clause))
            value = _clock_value(mentions[0]) if len(mentions) == 1 else None
            question = _DOMAIN[operation].search(clause) and _INQUIRY_END.search(clause)
            if _ACCEPT_END.search(clause):
                return False
            if question:
                if (
                    _CONDITIONAL_PREFIX.search(clause)
                    or _OUTSIDE_CONTEXT.search(clause)
                    or _THIRD_PARTY.search(clause)
                ):
                    return False
                target = value if mentions else reference if _REFERENCE.match(clause) else None
                if target is None or target in offered:
                    return False
                active.append(target)
            reference = (
                value
                if value
                and not question
                and _REFERENCE_ANCHOR.search(clause)
                and not _CONDITIONAL_PREFIX.search(clause)
                and not _OUTSIDE_CONTEXT.search(clause)
                and not _THIRD_PARTY.search(clause)
                and "?" not in mark
                else None
            )
    return len(active) == 1


def _legacy_decision(operation, utterance, options, offered, probe):
    if guard_with_inquiry_withdrawal(operation, _STATE, utterance, options, probe):
        return _HOLD, None
    action, slot = _intent(utterance, offered)
    if action == _SELECT:
        return action, slot
    if _proves_other_time_inquiry(operation, utterance, options):
        return _ASK, None
    return None, None


def _offered_acceptance(operation, utterance, options, offered):
    """Require an explicit same-clause acceptance of exactly one offered clock."""
    clauses = [
        (clause, mark)
        for sentence, mark, _, quoted in _sentences(utterance)
        if sentence and not quoted
        for part in _COMMA.split(sentence)
        if (clause := part.strip())
    ]
    if not clauses or any(quoted for _, _, _, quoted in _sentences(utterance)):
        return None
    clause, mark = clauses[-1]
    mentions = list(_CLOCK.finditer(clause))
    if (
        len(mentions) != 1
        or "?" in mark
        or _other_booking(clause)
        or _SCOPE_BLOCKERS.search(clause)
        or _CONDITIONAL_PREFIX.search(clause)
        or not _ACCEPT_END.match(clause[mentions[0].end() :])
    ):
        return None
    prior = clauses[:-1]
    if len(prior) == 1:
        withdrawal, withdrawal_mark = prior[0]
        clocks = list(_CLOCK.finditer(withdrawal))
        if (
            "?" in withdrawal_mark
            or len(clocks) != 1
            or _clock_value(clocks[0]) in offered
            or _other_booking(withdrawal)
            or not _EXPLICIT_TIME_WITHDRAWAL.fullmatch(withdrawal[clocks[0].end() :])
        ):
            return None
    elif prior:
        if len(prior) != 2:
            return None
        (question, question_mark), (withdrawal, withdrawal_mark) = prior
        if (
            not _proves_other_time_inquiry(operation, question + question_mark, options)
            or "?" in withdrawal_mark
            or not (_INQUIRY_WITHDRAWAL.fullmatch(withdrawal) or _WITHDRAWAL.fullmatch(withdrawal))
        ):
            return None
    return offered.get(_clock_value(mentions[0]))


def recover_validation_failure(
    operation: str,
    state: str,
    utterance: str,
    options: Sequence[str],
    raw: Any,
    error: ValueError,
    *,
    field_conflict: bool,
    inquiry_evidence: bool,
) -> tuple[dict[str, Any], str] | None:
    """Build a narrowly proven candidate for the existing validator to recheck."""
    spec = _FLAT.get(operation)
    if (
        spec is None
        or operation not in _DOMAIN
        or state != _STATE
        or not isinstance(raw, Mapping)
        or raw.keys() != spec.defaults.keys()
        or any(value is not None and not isinstance(value, str) for value in raw.values())
        or raw["user_action"] not in {_ASK, _SELECT}
        or type(error) is not ValueError
        or raw["intent"] not in {"reservation", state}
    ):
        return None
    expected_intent = "intent must be reservation" + (" or null" if spec.allows_null_intent else "")
    action = raw["user_action"]
    populated = {key for key in spec.field_names if (raw[key] or "").strip()}
    forbidden = populated - spec.rules[action].allowed_fields
    intent_invalid = raw["intent"] == state
    if intent_invalid:
        if str(error) != expected_intent:
            return None
    elif str(error) not in {
        f"{action} must not include current-turn fields: {sorted(forbidden)}",
        "selected_time must exactly match one of the offered alternatives",
        "select_alternative_time and selected_time must be provided together",
    }:
        return None
    offered = _offered_clocks(options)
    if not offered:
        return None
    probe = {**spec.defaults, "intent": "reservation", "user_action": _ASK}
    decision, slot = _legacy_decision(operation, utterance, options, offered, probe)
    used_evidence = False
    if decision is None and inquiry_evidence and _expanded_inquiry(operation, utterance, offered):
        decision = _ASK
        used_evidence = True
    needs_field_repair = bool(forbidden or action == _SELECT)
    if not needs_field_repair:
        if used_evidence and intent_invalid:
            return probe, INQUIRY_EVIDENCE_REASON
        return None
    if not field_conflict:
        return None
    if action == _ASK and forbidden - {"selected_time"}:
        return None
    if action == _SELECT:
        time_field = "start_time" if operation == "study_room_extraction" else "time"
        if forbidden - {time_field, "service_type"} or _CHANGE.search(utterance):
            return None
        if raw.get("service_type") and (
            operation != "hair_salon_extraction" or raw["service_type"].strip() not in utterance
        ):
            return None
        time = (raw[time_field] or "").strip()
        if time and _normalize_clock(time) not in {
            _clock_value(mention) for mention in _CLOCK.finditer(utterance)
        }:
            return None
        if decision is None:
            slot = _offered_acceptance(operation, utterance, options, offered)
            if slot is not None:
                decision = _SELECT
        elif (
            decision == _SELECT
            and sum(
                bool(part.strip())
                for sentence, _, _, _ in _sentences(utterance)
                for part in _COMMA.split(sentence)
            )
            > 1
            and _offered_acceptance(operation, utterance, options, offered) != slot
        ):
            return None
    if decision is None or (decision == _SELECT and action != _SELECT):
        return None
    if decision == _SELECT and (slot is None or _RELATIVE_SLOT.search(utterance)):
        return None
    reason = COMBINED_REASON if used_evidence else FIELD_CONFLICT_REASON
    return {**probe, "user_action": decision, "selected_time": slot}, reason
