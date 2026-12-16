"""Experiment-only evidence mask for current-turn reservation deltas.

The policy checks a value, its role, and the user's commitment within one
clause. It can only withhold a proposal. No gold labels or case identifiers
are inputs. Korean role and scope checks are lexical and intentionally narrow.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from experiments.release_schema_constraint.multiturn_reconfirm import (
    _CLAUSE_BOUNDARY,
    _COMMITMENT,
    _FIELD_CUES,
    _SCENARIO_CUES,
    _TENTATIVE,
)
from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    _source_mentions,
    normalize_typed_value,
)
from experiments.release_schema_constraint.semantic_gates import _CONTEXT

_UNCONFIRMED = re.compile(
    rf"{_TENTATIVE.pattern}|[가-힣]+\s*수도|아직|미정|확인\s*중|모르|몰라|"
    r"(?:면|을지)(?=\s|$)|아니(?:라|고)|않|생각해\s*보|가능(?:한지|할까요)|"
    r"[\"'“”‘’「」『』]|(?:라고|다고)\s*(?:했|하셨|들었|말|적혀)"
)
_ASSIGNMENT = re.compile(r"^\s*(?:으?로|은|는|이|가|에|부터|을|를|님)(?:\s|$)")
_DECLARATION = re.compile(r"^\s*(?:입니|이에|예요|이요|요$)")
_BARE_ANSWER = re.compile(r"^\s*(?:입니[다]|이에요|예요|이요|요)?\s*$")
_CLAUSE_WITH_MARK = re.compile(f"({_CLAUSE_BOUNDARY.pattern})")
_FIELD_ROLE = {
    **_FIELD_CUES,
    "department": re.compile(r"진료과|진료\s*과목"),
    "date": re.compile(r"(?:예약|진료|식사|시술|이용|대관)\s*(?:날짜|일)"),
    "party_size": re.compile(r"(?:예약|식사|착석|이용|실제|전체|동행|방\s*이용)\s*인원"),
    "service_type": re.compile(r"시술\s*(?:종류|메뉴|내용|을|은|로)|받을\s*시술"),
    "user_name": re.compile(r"(?:예약|접수)\s*(?:자(?:\s*(?:이름|성명|명의))?|이름|성명|명의)"),
}
_RESERVATION_ROLE = re.compile(r"(?:이번\s*)?예약(?:은|을|으로|에)\s*")
_NAME_ROLE = re.compile(r"^\s*(?:님\s*)?(?:이름|명의)(?:으?로|입니다|이에요)")
_SELF_NAME = re.compile(r"(?:저는|제\s*이름은|제가)\s*$")
_ROLE_CONFLICT = re.compile(
    r"(?:마감|제출|발급|문의|배송|도착|준비|반납)\s*(?:시간|시각|날짜|일|일정)|"
    r"(?:출입|정원|최대|최소|대기|제한)(?:\s|인원|은|이|[0-9])|"
    r"(?:안내|설명서|제품|표기|케이크|예약금|사은품)"
)
_HOSPITAL_QUESTION_FIELDS = {
    "asking_department": "department",
    "asking_date": "date",
    "asking_time": "time",
    "asking_user_name": "user_name",
}


def _sources(field: str, value: str, clause: str) -> list[str]:
    if field in TYPED_FIELDS:
        normalized = normalize_typed_value(field, value)
        if normalized is not None:
            mentions = _source_mentions(field, clause)
            if len(mentions) != 1:
                return []
            return [source for source, parsed in mentions if parsed == normalized]
    # Free-text and unnormalized typed expressions need literal evidence.
    return [value] if value in clause else []


def _has_role(
    operation: str, field: str, prefix: str, suffix: str, clause: str, *, asked: bool
) -> bool:
    if asked and not prefix.strip() and _BARE_ANSWER.fullmatch(suffix):
        return True
    # Only the closest preceding role is informative if a clause names more
    # than one field. A declaration immediately after the candidate is local.
    roles = [
        (match.end(), name)
        for name in _CONTEXT[operation][3]
        for match in _FIELD_ROLE[name].finditer(prefix)
    ]
    if roles:
        nearest = max(end for end, _ in roles)
        if {name for end, name in roles if end == nearest} == {field}:
            return bool(
                not _ROLE_CONFLICT.search(prefix[nearest:])
                and (_ASSIGNMENT.match(suffix) or _DECLARATION.match(suffix))
            )
    if _ROLE_CONFLICT.search(clause):
        return False
    in_reservation = _SCENARIO_CUES[operation].search(clause) or _RESERVATION_ROLE.search(prefix)
    if field == "user_name":
        return bool(
            (in_reservation and _NAME_ROLE.match(suffix))
            or (asked and _SELF_NAME.search(prefix) and _DECLARATION.match(suffix))
        )
    if field in TYPED_FIELDS or field == "service_type":
        return bool(in_reservation and _ASSIGNMENT.match(suffix) and not roles)
    return False


def _evidence_rejection(
    operation: str, field: str, value: str, clauses: list[str], *, asked: bool
) -> str | None:
    saw_role = False
    for clause, terminator in zip(clauses[::2], clauses[1::2], strict=False):
        for source in _sources(field, value, clause):
            pattern = r"(?<![0-9A-Za-z가-힣])" + re.escape(source)
            for match in re.finditer(pattern, clause):
                prefix, suffix = clause[: match.start()], clause[match.end() :]
                if not _has_role(operation, field, prefix, suffix, clause, asked=asked):
                    continue
                saw_role = True
                bare_answer = asked and not prefix.strip() and _BARE_ANSWER.fullmatch(suffix)
                assignment_request = _COMMITMENT.search(suffix)
                assertion = _DECLARATION.match(suffix) and _BARE_ANSWER.fullmatch(suffix)
                if not (
                    _UNCONFIRMED.search(clause) or "?" in terminator or "？" in terminator
                ) and (bare_answer or assignment_request or assertion):
                    return None
    return "unconfirmed" if saw_role else "ungrounded_role"


def validate_field_evidence(
    operation: str,
    state: str,
    utterance: str,
    prior: Mapping[str, Any],
    delta: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Mask only reservation proposals from a shape-valid native response.

    Callers run the native validator before and after masking. All-null change
    actions must be withheld too because native routing can clear the old slot
    even when the proposal is null. Metadata and unrelated fields are copied.
    """
    masked = dict(delta)
    context = _CONTEXT.get(operation)
    action = delta.get("user_action")
    if context is None or not isinstance(action, str):
        return masked, {}
    fields = context[3]
    change_target = action.removeprefix("change_") if action.startswith("change_") else None
    if action != "continue_collecting" and change_target not in fields:
        return masked, {}
    missing = [field for field in fields if field in prior and prior[field] is None]
    asked = _HOSPITAL_QUESTION_FIELDS.get(state)
    if asked is None and state == "collecting_reservation_info" and len(missing) == 1:
        asked = missing[0]
    if asked is not None and prior.get(asked) is not None:
        asked = None

    clauses = [*_CLAUSE_WITH_MARK.split(utterance), ""]
    withheld = {}
    for field in fields:
        value = delta.get(field)
        if not isinstance(value, str):
            continue
        rejection = _evidence_rejection(operation, field, value, clauses, asked=field == asked)
        if rejection is not None:
            masked[field] = None
            withheld[field] = rejection
    if change_target is not None and masked.get(change_target) is None:
        masked["user_action"] = "unknown"
        withheld.setdefault(change_target, "missing_proposal")
    elif withheld and not any(masked.get(field) is not None for field in fields):
        masked["user_action"] = "unknown"
    return masked, withheld
