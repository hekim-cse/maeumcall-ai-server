"""Resolve a single active booking request from scoped questions and withdrawals."""

from __future__ import annotations

import re

from experiments.release_schema_constraint.reservation_action_withdrawal_policy import (
    _candidate,
    _matches_existing_scope,
    _party_count,
    _shape,
    _source_clauses,
    _withdrawal_target,
)
from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _CLOCK,
    _clock_value,
    _known_native_error,
    _normalize_clock,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_inquiry_recovery_policy import (
    _booking_question,
    _contract_failure,
    _party_matches,
)

ACCEPTANCE_REASON = "fs_acceptance"
SCOPE_REASON = "fs_scope"
COMBINED_REASON = "fs_combined"

_ACCEPT = "select_alternative_time"
_ASK = "ask_other_time"
_HOLD = "unknown"
_STAFF = re.compile(r"(?:담당\s*)?선생님은\s*그대로\s*두고")
_MEMO = re.compile(
    r"(?:은|는)\s*(?:일단\s*)?(?:수첩에\s*)?(?:적었어요|적어\s*뒀어요|메모해?\s*뒀어요|메모했어요|후보로\s*남겨\s*둘게요)"
)
_PREFIX = re.compile(
    r"(?:(?:처음에|먼저|앞서)\s*)?(?:말씀하신|알려\s*주신|안내받은|안내하신|제시하신)?\s*"
)
_STOP = re.compile(
    r"(?:은|는|에)?\s*(?:대한\s*)?(?:확인만\s*취소할게요|"
    r"확인하실\s*필요\s*없어요|(?:조회|확인)하지\s*(?:마시고|마세요)|"
    r"빈자리가\s*있는지\s*묻는\s*건\s*취소할게요|"
    r"빈자리가\s*있는지는\s*확인하지\s*말아\s*주세요|"
    r"방이\s*있는지는\s*확인하지\s*말아\s*주세요|"
    r"자리가\s*있는지는\s*따로\s*확인하지\s*말아\s*주세요)"
)
_REFERENCE = re.compile(r"(?:(?:방금\s*(?:여쭤본|문의한)|그)\s*(?:시간|시각))")
_ACCESSORY = {
    "restaurant_extraction": re.compile(
        r"유아(?:용\s*식기|\s*의자)\s*요청만\s*취소(?:할게요|해\s*주세요)"
    ),
    "study_room_extraction": re.compile(r"화이트보드\s*요청만\s*취소할게요"),
}
_EXTRA_QUESTION = {
    "restaurant_extraction": re.compile(
        r"(?:일행\s*셋이\s*식사할\s*수\s*있는지\s*알아봐\s*주세요|"
        r"(?:빈\s*)?자리가\s*있는지도?\s*(?:확인해|봐)\s*주세요|"
        r"(?:[한두세네]|\d+)\s*명이\s*앉을\s*수\s*있는지\s*한\s*번만\s*확인해\s*주세요|"
        r"예약할\s*수\s*있는지만\s*알려\s*주세요)"
    ),
    "hair_salon_extraction": re.compile(r"뿌리\s*염색\s*예약이\s*가능한지만\s*알려\s*주세요"),
    "study_room_extraction": re.compile(r"두\s*시간\s*쓸\s*방이\s*있는지만\s*확인해\s*주세요"),
}
_BOOK = re.compile(r"(?:예약(?:할게요|해\s*주세요|\s*부탁드(?:려요|립니다))|부탁드려요)")


def _parts(utterance):
    clauses = _source_clauses(utterance)
    if not clauses:
        return
    # A trailing hesitation has no subsequent instruction resolving it.
    if clauses[-1][0] in {"아", "잠깐만요"}:
        return
    for clause, mark in clauses:
        if clause in {"아", "잠깐만요"}:
            continue
        split = re.split(r"(?<=마시고)\s+|(?<=그대로 두고)\s+", clause, maxsplit=1)
        for index, part in enumerate(split):
            yield part, mark if index == len(split) - 1 else ""


def _accepts(operation, tail, existing):
    match = re.fullmatch(r"(?:으로|로|부터)\s*(.*?)\s*" + _BOOK.pattern, tail)
    if not match:
        return False
    activity = match[1].strip()
    if not activity:
        return tail.endswith(("예약해 주세요", "예약할게요"))
    if operation == "restaurant_extraction":
        return (
            _party_count(activity) == _party_count(existing.get("party_size", ""))
            and _party_count(activity) is not None
        )
    if operation == "hair_salon_extraction":
        return activity == existing.get("service_type")
    if operation == "hospital_extraction":
        return activity.removesuffix("를") in {"진료", f"{existing.get('department')} 진료"}
    return activity == "두 시간 쓸 방으로" and existing.get("duration") in {"120분", "2시간"}


def _asks(operation, tail, existing):
    extra = _EXTRA_QUESTION.get(operation)
    body = re.sub(r"^(?:으로|에|부터)\s*", "", tail)
    if extra and extra.fullmatch(body):
        if "셋이" in body:
            return _party_count(existing.get("party_size", "")) == 3
        return operation != "study_room_extraction" or existing.get("duration") in {
            "120분",
            "2시간",
        }
    question = re.sub(r"확인\s*부탁드립니다$", "확인해 주세요", tail)
    return _booking_question(
        operation, "그때 " + re.sub(r"^(?:에도|에|부터)\s*", "", question), None, existing
    )


def _decision(operation, utterance, offered, existing):
    """Track active questions by clock. An unrelated cancellation cannot clear them."""
    active = set()
    mentioned = set()
    last = selected = None
    withdrawn = set()
    for clause, mark in _parts(utterance):
        if not _matches_existing_scope(operation, clause, existing):
            return None
        if selected is not None:
            return None
        if operation == "hair_salon_extraction" and _STAFF.fullmatch(clause) and not mentioned:
            continue
        accessory = _ACCESSORY.get(operation)
        if accessory and accessory.fullmatch(clause) and active:
            continue
        clocks = list(_CLOCK.finditer(clause))
        reference = _REFERENCE.match(clause)
        if len(clocks) == 1 and _PREFIX.fullmatch(clause[: clocks[0].start()]):
            clock = _clock_value(clocks[0])
            tail = clause[clocks[0].end() :].strip()
        elif reference and not clocks and last is not None:
            clock = last
            tail = clause[reference.end() :].strip()
        else:
            return None
        if clock is None:
            return None
        if (
            "?" not in mark
            and "？" not in mark
            and (_withdrawal_target(clause) or _STOP.fullmatch(tail))
        ):
            if reference and clock not in active:
                return None
            active.discard(clock)
            withdrawn.add(clock)
        elif clock in offered and _MEMO.fullmatch(tail):
            pass
        elif clock in offered and withdrawn and tail == "도 아직 결정하지 않았어요":
            pass
        elif _asks(operation, tail, existing):
            active.add(clock)
        elif (
            clock in offered
            and not active
            and not set(mark) & {"?", "？"}
            and _accepts(operation, tail, existing)
        ):
            selected = offered[clock]
        else:
            return None
        mentioned.add(clock)
        last = clock
    if selected:
        return _ACCEPT, selected, mentioned, bool(withdrawn)
    if len(active) == 1:
        # A new active inquiry supersedes a withdrawn clock, even when the
        # model repeats it. Retain non-withdrawn context such as an offered memo.
        grounded = mentioned - (withdrawn - active)
        return (_HOLD if active.pop() in offered else _ASK), None, grounded, bool(withdrawn)
    if not active and withdrawn:
        return _HOLD, None, mentioned, True
    return None


def recover_scope(operation, state, utterance, options, raw, error, *, existing, acceptance, scope):
    """Repair only known contract conflicts or valid deltas with a proven source."""
    spec = _shape(operation, state, raw)
    if spec is None or raw["user_action"] not in {
        _ASK,
        _ACCEPT,
        "continue_collecting",
        "confirm",
        _HOLD,
    }:
        return None
    if error is not None and (
        type(error) is not ValueError
        or not (
            _contract_failure(spec, raw, state, error)
            or raw["user_action"] in {_ASK, _ACCEPT, _HOLD}
            and _known_native_error(spec, state, raw, error)
        )
    ):
        return None
    offered = _offered_clocks(options)
    if not offered:
        return None
    decision = _decision(operation, utterance, offered, existing)
    if not decision:
        return None
    action, slot, mentioned, withdrawn = decision
    if not (acceptance if slot else scope):
        return None
    if not _party_matches(raw, existing):
        return None
    for key in spec.field_names:
        value = raw[key]
        if value is None or key == "party_size":
            continue
        if key in {"time", "start_time", "selected_time"}:
            clock = _normalize_clock(value)
            # A spurious offered slot may be discarded only for a proven inquiry
            # or its withdrawal with a separate clock grounded in the source.
            if (
                key == "selected_time"
                and not slot
                and clock in offered
                and _normalize_clock(raw.get("time") or raw.get("start_time") or "")
                in mentioned - offered.keys()
            ):
                continue
            if clock not in mentioned or slot and clock != _normalize_clock(slot):
                return None
        elif key == "date" and value == "오늘" and slot and operation == "restaurant_extraction":
            continue
        elif key == "service_type" and value in utterance and value in existing.get(key, ""):
            continue
        elif value != existing.get(key):
            return None
    if slot and not (raw["selected_time"] or raw.get("time") or raw.get("start_time")):
        return None
    candidate = _candidate(spec, action, slot)
    if candidate == raw:
        return None
    reason = ACCEPTANCE_REASON if slot else SCOPE_REASON
    if slot and withdrawn and scope:
        reason = COMBINED_REASON
    return candidate, reason
