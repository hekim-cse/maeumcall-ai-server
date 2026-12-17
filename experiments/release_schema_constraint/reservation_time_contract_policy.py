"""Recover a narrow collection-time action/field mismatch for RT20 only."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _SCOPE_BLOCKERS,
    _THIRD_PARTY,
    _is_collecting,
    _sentences,
    _withdrawn,
)
from experiments.release_schema_constraint.reservation_cross_sentence_policy import (
    _OTHER_ROLE,
    _clauses,
    _withdraws,
)
from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    _source_mentions,
    normalize_typed_value,
)
from experiments.release_schema_constraint.schema import _FLAT
from experiments.release_schema_constraint.semantic_gates import _CONTEXT

_TIME_TARGETS = {
    "hospital_extraction": "time",
    "restaurant_extraction": "time",
    "hair_salon_extraction": "time",
    "study_room_extraction": "start_time",
}
_OPERATION_ROLE = {
    "hospital_extraction": r"진료(?:\s*(?:시각|시간))?",
    "restaurant_extraction": r"식사(?:\s*예약)?(?:\s*(?:시각|시간))?",
    "hair_salon_extraction": (
        r"시술(?:\s*(?:시각|시간))?|미용실\s*예약|"
        r"(?:염색|커트|펌|클리닉)\s*받는\s*(?:시각|시간)"
    ),
    "study_room_extraction": (
        r"(?:스터디룸|방|대관)(?:\s*(?:이용\s*)?(?:시작|입실)(?:\s*(?:시각|시간))?)?|"
        r"(?:시작|입실)\s*(?:시각|시간)"
    ),
}
_TIME_ROLES = {
    operation: rf"(?:{role}|예약\s*(?:시각|시간))" for operation, role in _OPERATION_ROLE.items()
}
_TIME_PREFIX = {
    operation: re.compile(rf"(?<![0-9A-Za-z가-힣]){role}\s*(?:은|는|을|를|이|가|만|에는|만은)?\s*$")
    for operation, role in _TIME_ROLES.items()
}
_TIME_POSTPOSED_ROLE = {
    operation: re.compile(rf"^\s*으?로\s*{role}\s*(?:은|는|을|를|이|가|만)?\s*")
    for operation, role in _TIME_ROLES.items()
}
_ASSIGN_TIME = r"\s*(?:으?로|에\s*시작하는\s*걸로)\s*"
_TIME_CHANGE = re.compile(r"변경|정정|수정|바(?:꾸|꿀|꿔)|옮(?:기|길|겨)")
_TIME_REQUEST = re.compile(
    rf"{_ASSIGN_TIME}(?:(?:변경|정정|수정)\s*해|바꿔|옮겨)\s*주세[요욥]"
    r"(?:\s*(?:감사합니다|고맙습니다))?\s*$"
)
_NEGATED_CHANGE = re.compile(r"(?<![가-힣])(?:안|못)\s*(?:옮겨|바꿔|변경|수정)")
_RETAIN_PREVIOUS_TIME = re.compile(
    r"^\s*(?:그|방금|앞서)\s*(?:변경|수정|정정|요청)(?:은|는|을|를)?\s*"
    r"(?:취소|철회)하고\s*(?:원래|기존)(?:\s*잡은\s*(?:시각|시간))?"
    r"\s*(?:으?로\s*)?(?:둘게요|할게요|진행해\s*주세[요욥])\s*$"
)
_FAMILY_BOOKING_OWNER = re.compile(
    r"(?<![0-9A-Za-z가-힣])(?:아내|남편|배우자|어머니|아버지|엄마|아빠|부모님|자녀|아들|딸|누나|언니|형|오빠|동생)"
    r"(?:의\s*|\s+)(?:미용실\s*|진료\s*|식사\s*|스터디룸\s*)?예약"
)
_LOCAL_WITHDRAWAL = re.compile(
    r"^(?:(?:이|그)\s*(?:건|거는|것은|걸|거를|것을)|"
    r"(?:방금|앞서)\s*말한\s*(?:변경|수정|정정)(?:\s*요청)?(?:은|는|을|를)?)"
    r"\s*(?:다시\s*)?(?:취소|철회|없던\s*일)"
)
_DECLINED_CHANGE = re.compile(r"^아니\s*됐어요\s*$")
_COMMA = re.compile(r"([,，]+)")


def _adjacent_withdrawal(utterance: str) -> bool:
    """Resolve a short retraction only against the immediately preceding correction."""
    declined = False
    for clause, mark in _clauses(utterance):
        text = clause.strip()
        if not text or text in {"아", "어", "음", "잠깐만요"}:
            continue
        if "?" in mark or "？" in mark:
            return False
        if text == "아니" and not declined:
            declined = True
            continue
        return bool(
            _DECLINED_CHANGE.fullmatch(text)
            or (declined and text == "됐어요")
            or (_LOCAL_WITHDRAWAL.search(text) and _withdraws(text))
        )
    return False


def _time_evidence(operation: str, field: str, utterance: str) -> dict[object, bool]:
    """Track the latest commitment per value while retaining distinct candidates."""
    candidates: dict[object, bool] = {}
    fields = _CONTEXT[operation][3]
    for sentence, mark, later, quoted in _sentences(utterance):
        parts = _COMMA.split(sentence)
        for index in range(0, len(parts), 2):
            clause = parts[index]
            if (
                _OTHER_ROLE.search(clause)
                or _THIRD_PARTY.search(clause)
                or _FAMILY_BOOKING_OWNER.search(clause)
            ):
                continue
            following = "".join(parts[index + 1 :]) + mark + later
            blocked = (
                quoted
                or "?" in mark
                or "？" in mark
                or _SCOPE_BLOCKERS.search(sentence)
                or _NEGATED_CHANGE.search(sentence)
                or _withdrawn(field, fields, following)
                or _adjacent_withdrawal(following)
                or any(
                    "?" not in punctuation
                    and "？" not in punctuation
                    and _RETAIN_PREVIOUS_TIME.fullmatch(text)
                    for text, punctuation in _clauses(following)
                )
            )
            mentions = _source_mentions(field, clause)
            for source, value in mentions:
                for match in re.finditer(r"(?<![0-9A-Za-z가-힣])" + re.escape(source), clause):
                    prefix, suffix = clause[: match.start()], clause[match.end() :]
                    if not (
                        (_TIME_PREFIX[operation].search(prefix) and re.match(_ASSIGN_TIME, suffix))
                        or _TIME_POSTPOSED_ROLE[operation].match(suffix)
                    ):
                        continue
                    if not _TIME_CHANGE.search(suffix):
                        continue
                    if blocked or len(mentions) != 1:
                        candidates[value] = False
                    elif _TIME_REQUEST.fullmatch(suffix):
                        candidates[value] = True
    return candidates


def _could_be_grounded(field: str, value: str, utterance: str) -> bool:
    """Avoid removing a sibling when the utterance plausibly supports it."""
    words = value.strip().split()
    literal = r"\s+".join(map(re.escape, words))
    if re.search(r"(?<![0-9A-Za-z가-힣])" + literal, utterance):
        return True
    if field not in TYPED_FIELDS:
        return False
    candidate = normalize_typed_value(field, value)
    return candidate is not None and any(
        parsed == candidate for _, parsed in _source_mentions(field, utterance)
    )


def recover_collection_time_contract(
    operation: str, state: str, utterance: str, raw: Any, error: Exception
) -> tuple[dict[str, Any], str] | None:
    """Emit a single-time update or all-null abstention, for native revalidation."""
    if type(error) is not ValueError or operation not in _TIME_TARGETS:
        return None
    if not _is_collecting(operation, state):
        return None
    field = _TIME_TARGETS[operation]
    spec = _FLAT[operation]
    if not isinstance(raw, Mapping) or raw.keys() != spec.defaults.keys():
        return None
    if any(value is not None and not isinstance(value, str) for value in raw.values()):
        return None
    if raw["intent"] != "reservation" and (
        raw["intent"] is not None or not spec.allows_null_intent
    ):
        return None
    action = raw["user_action"]
    selected = (raw["selected_time"] or "").strip()
    if action == f"change_{field}":
        allowed = spec.actions_by_state[state]
        expected_error = f"user_action must be one of {sorted(allowed)}"
    elif action == "continue_collecting" and selected:
        expected_error = (
            "continue_collecting must not include current-turn fields: ['selected_time']"
        )
    else:
        return None
    if str(error) != expected_error:
        return None
    proposal = normalize_typed_value(field, raw[field])
    if proposal is None or (selected and normalize_typed_value(field, selected) != proposal):
        return None
    siblings = spec.field_names - {field, "selected_time"}
    if any(
        (raw[key] or "").strip() and _could_be_grounded(key, raw[key], utterance)
        for key in siblings
    ):
        return None

    candidates = _time_evidence(operation, field, utterance)
    if candidates.keys() != {proposal}:
        return None
    repaired = {**raw, **dict.fromkeys(spec.field_names)}
    if not candidates[proposal]:
        return {**repaired, "user_action": "unknown"}, "collection_time_hold"
    return {
        **repaired,
        field: raw[field].strip(),
        "user_action": "continue_collecting",
    }, "collection_time_correction"
