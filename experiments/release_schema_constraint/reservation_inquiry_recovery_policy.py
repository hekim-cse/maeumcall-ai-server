"""Compare source evidence and output repair for invalid reservation alternatives."""

from __future__ import annotations

import re

from experiments.release_schema_constraint.reservation_action_withdrawal_policy import (
    _actual_inquiry,
    _candidate,
    _has_other_activity,
    _has_outside_inquiry,
    _matches_existing_scope,
    _offered_choice,
    _party_count,
    _shape,
    _source_clauses,
    _withdrawal_target,
)
from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _CLOCK,
    _clock_value,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_validation_failures_policy import (
    _REFERENCE,
)

EVIDENCE_REASON = "rq_inquiry_evidence"
FIELD_REASON = "rq_field_conflict"
COMBINED_REASON = "rq_combined"

_ASK = "ask_other_time"
_SELECT = "select_alternative_time"
_CONTEXT = re.compile(
    r"(?:은|는)?\s*(?:일단\s*)?(?:후보로\s*남겨\s*둘게요|기억해\s*둘게요|"
    r"메모했어요|적어\s*뒀어요|적어\s*뒀습니다|안내받았고요|진료\s*시작\s*시각이죠|"
    r"으로\s*바로\s*잡기\s*전에)"
)
_ANCHOR = re.compile(
    r"(?:이면\s*(?:매장에\s*)?도착해요|에도\s*접수가\s*되는지\s*여쭤보고\s*싶어요)"
)
_ARRIVAL = re.compile(r"(?:검사\s*결과가\s*나오는\s*시간이|(?:제가\s*)?매장에\s*도착하는\s*건)\s*$")
_KEEP_STAFF = re.compile(r"담당\s*선생님은\s*그대로\s*두고")
_ACCESSORY = {
    "restaurant_extraction": re.compile(r"유아\s*의자\s*요청만\s*취소해\s*주세요"),
    "study_room_extraction": re.compile(r"빔\s*프로젝터\s*대여만\s*취소할게요"),
}
_QUERY = re.compile(
    r"(?:있(?:나요|을까요|는지(?:도)?|을지도)|가능(?:한지|할까요|한가요)|되는지)"
    r"(?:\s*(?:확인해|알려|봐|알아봐)\s*주(?:실래요|세요)|"
    r"\s*확인\s*부탁드(?:려요|립니다)|\s*궁금해요)?$"
)
_BOOKING_EVIDENCE = {
    "hospital_extraction": re.compile(
        rf"(?:진료|물리치료|접수)(?:를|가)?\s*(?:{_CLOCK.pattern}에\s*)?(?:받|볼|되)"
    ),
    "restaurant_extraction": re.compile(r"앉을\s*(?:자리|수)|식사\s*가능|테이블이?\s*있"),
    "hair_salon_extraction": re.compile(r"(?:염색|커트|시술|펌)(?:을|이)?\s*(?:받|시작|할|되)"),
    "study_room_extraction": re.compile(r"(?:쓸|이용할|입실할\s*수\s*있는)\s*방"),
}
_CONFLICT = re.compile(
    r"주차|발렛|택시|셔틀|대여|예시|가정|다른\s*(?:날|예약)|"
    r"내일|모레|다음\s*주|\d+\s*월|\d+\s*일|"
    r"바꿔|변경|정정|취소|예약(?:해|할|하겠|\s*부탁)|잡아\s*주|"
    r"말고|대신|아니면|이나\s|또는|혹은|아직|미정|보류|"
    r"(?:안|못)\s+|(?:더\s*)?확인하지|알아보지|조회하지|"
    r"담당(?:자|\s*선생님)?(?:은|는|을|를)?\s*[^.?!]{1,24}(?:으로|로)\s*"
    r"(?:하고|해|예약)"
)


def _extended_target(operation, clauses, offered):
    if len(clauses) == 2:
        if operation == "hair_salon_extraction" and _KEEP_STAFF.fullmatch(clauses[0][0]):
            clauses = clauses[1:]
        elif operation in _ACCESSORY and _ACCESSORY[operation].fullmatch(clauses[1][0]):
            clauses = clauses[:1]
    if len(clauses) not in {1, 2}:
        return None
    inquiry, _ = clauses[-1]
    if _CONFLICT.search(inquiry) or not (
        _QUERY.search(inquiry) or inquiry.endswith("방이 남았나요")
    ):
        return None
    if not _BOOKING_EVIDENCE[operation].search(inquiry):
        return None
    clocks = list(_CLOCK.finditer(inquiry))
    if len(clocks) > 1:
        return None
    target = _clock_value(clocks[0]) if clocks else None
    if len(clauses) == 2:
        previous, mark = clauses[0]
        earlier = list(_CLOCK.finditer(previous))
        if len(earlier) != 1:
            return None
        prior = _clock_value(earlier[0])
        if prior is None or _CONFLICT.search(previous) and not _withdrawal_target(previous):
            return None
        suffix = previous[earlier[0].end() :]
        if not clocks:
            anchored = _ANCHOR.fullmatch(suffix) or (
                suffix in {"이에요", "입니다"}
                and _ARRIVAL.fullmatch(previous[: earlier[0].start()])
            )
            if not _REFERENCE.match(inquiry) or not anchored:
                return None
            target = prior
        elif prior == target or not (
            (prior in offered and _CONTEXT.fullmatch(suffix))
            or (_withdrawal_target(previous) == (prior,) and "?" not in mark)
        ):
            return None
    return target if target not in offered else None


def _contract_failure(spec, raw, state, error):
    action = raw["user_action"]
    if raw["intent"] == state:
        expected = "intent must be reservation" + (" or null" if spec.allows_null_intent else "")
        return str(error) == expected
    if action not in spec.actions_by_state[state]:
        return str(error) == f"user_action must be one of {sorted(spec.actions_by_state[state])}"
    populated = {name for name in spec.field_names if (raw[name] or "").strip()}
    forbidden = populated - spec.rules[action].allowed_fields
    return bool(forbidden) and str(error) == (
        f"{action} must not include current-turn fields: {sorted(forbidden)}"
    )


def _confirmed_choice(operation, clauses, offered, raw, existing):
    """Only discard a redundant confirmation if all material fields agree."""
    if operation != "restaurant_extraction":
        return None
    slot = _offered_choice(operation, clauses, offered)
    if not slot or raw["time"] != slot or raw["selected_time"] not in {None, slot}:
        return None
    if raw["user_name"] not in {None, existing.get("user_name")}:
        return None
    if raw["date"] not in {None, existing.get("date"), "오늘"}:
        return None
    if not _party_matches(raw, existing):
        return None
    return slot


def _party_matches(raw, existing):
    if not raw.get("party_size"):
        return True
    count = _party_count(raw["party_size"])
    return count is not None and count == _party_count(str(existing.get("party_size") or ""))


def recover_inquiry(
    operation, state, utterance, options, raw, error, *, existing, inquiry_evidence, field_conflict
):
    """Require independent source proof before discarding a conflicting model delta."""
    spec = _shape(operation, state, raw)
    if (
        spec is None
        or type(error) is not ValueError
        or raw["user_action"] not in {_ASK, _SELECT, "continue_collecting", "confirm"}
        or not _contract_failure(spec, raw, state, error)
    ):
        return None
    clauses = _source_clauses(utterance)
    offered = _offered_clocks(options)
    if not clauses or not offered or not _matches_existing_scope(operation, utterance, existing):
        return None
    action = raw["user_action"]
    if action == "confirm":
        slot = _confirmed_choice(operation, clauses, offered, raw, existing)
        if field_conflict and slot:
            return _candidate(spec, _SELECT, slot), FIELD_REASON
        return None
    if _has_other_activity(operation, utterance) or _has_outside_inquiry(utterance):
        return None
    legacy = _actual_inquiry(operation, utterance, options, offered)
    target = _extended_target(operation, clauses, offered)
    if target is None or not (legacy or inquiry_evidence):
        return None
    needs_fields = action != _ASK or any(raw[name] for name in spec.field_names)
    if needs_fields:
        if not field_conflict:
            return None
        if any(
            raw[name]
            for name in spec.field_names
            if name not in {"time", "selected_time", "service_type", "party_size", "start_time"}
        ):
            return None
        if raw.get("service_type") and raw["service_type"] not in utterance:
            return None
        if not _party_matches(raw, existing):
            return None
        for name in ("time", "start_time"):
            if raw.get(name) and raw[name] not in (existing.get(name), *options):
                clock = _CLOCK.fullmatch(raw[name])
                if clock is None or _clock_value(clock) != target:
                    return None
        if raw["selected_time"]:
            chosen = _CLOCK.fullmatch(raw["selected_time"])
            if chosen is None or _clock_value(chosen) in offered:
                return None
        return _candidate(spec, _ASK), FIELD_REASON if legacy else COMBINED_REASON
    if not legacy and inquiry_evidence:
        return _candidate(spec, _ASK), EVIDENCE_REASON
    return None
