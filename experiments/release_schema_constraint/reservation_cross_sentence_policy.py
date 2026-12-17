"""Experiment-only links from a booking reference to a literal in the same turn.

Role and commitment use conservative clause-local cues. Multiple plausible
antecedents cause abstention. The policy never reads an earlier turn or uses
an existing state value as a referent. Native validation remains mandatory.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from experiments.release_schema_constraint.reservation_contract_recovery_policy import (
    _candidate_sources,
    _canonical,
    _supports_correction,
)
from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    _source_mentions,
)
from experiments.release_schema_constraint.reservation_transition_policy import (
    _CLAUSE_WITH_MARK,
    _FIELD_ROLE,
    _UNCONFIRMED,
    validate_field_evidence,
)
from experiments.release_schema_constraint.schema import _FLAT
from experiments.release_schema_constraint.semantic_gates import _CONTEXT

_COLLECTION_ACTIONS = frozenset({"continue_collecting", "unknown"})
_UPDATE = re.compile(r"바꾸|바꿔|옮기|옮겨|변경|정정|수정|늘리|늘려|줄이|줄여|넣어|적어|예약")
_REQUEST = re.compile(
    r"(?:바꿔|옮겨|늘려|줄여|넣어|적어|(?:변경|정정|수정|확정|예약)\s*해)\s*주세[요욥]|"
    r"(?:변경|정정|수정|확정)\s*부탁"
)
# Use affirmative conjugation families at a clause ending. Prefix matches
# could mistake a request not to cancel (취소해 주시면 안 돼요) for a withdrawal.
_AFFIRMATIVE_HADA = (
    r"(?:해(?:요|\s*주세[요욥])|할(?:게|래)요|하겠(?:습니다|어요)|했(?:습니다|어요)|합니다)"
)
_WITHDRAWAL = re.compile(
    rf"(?:(?:취소|철회)\s*(?:{_AFFIRMATIVE_HADA}|부탁(?:합니다|드려요|드립니다)?)|"
    rf"없던\s*일로\s*{_AFFIRMATIVE_HADA}|"
    r"그대로\s*(?:두세요|둘게요|(?:유지|진행)해\s*주세[요욥])|"
    r"(?:바꾸지|변경하지)\s*(?:마세요|말아\s*주세[요욥]|않을게요))"
    r"(?:\s*(?:감사합니다|고맙습니다|감사해요|고마워요))?\s*$"
)
_PRE_ACTION_NEGATION = re.compile(r"(?<![가-힣])안\s*$")
_REFERENCE = re.compile(
    r"(?P<external>(?:자료|문서|안내문|첨부|사이트)\s*에\s*(?:적힌|쓰인|나온|표시된)\s*)"
    r"(?P<external_role>[가-힣\s]{1,20}?)(?:으?로)(?:만)?\s*"
    r"|(?P<pointing>그\s*(?:날(?:짜)?|인원|분|만큼|이름|시각|시간))"
    r"(?:으?로)(?:만)?\s*"
    r"|(?P<backward>(?:앞(?:에서|서)|아까|처음(?:에)?|먼저|위에서)\s*"
    r"(?:말씀\s*드린|말한|얘기한|적은|정한))\s*"
    r"(?P<backward_role>[가-힣\s]{1,20}?)(?:으?로)(?:만)?\s*"
)
_REFERENCE_FIELDS = {
    "날": ("date",),
    "날짜": ("date",),
    "인원": ("party_size",),
    "분": ("designer", "user_name"),
    "만큼": ("duration",),
    "이름": ("user_name",),
    "시각": ("time", "start_time"),
    "시간": ("time", "start_time", "duration"),
    "시술": ("service_type",),
    "진료과": ("department",),
}
_ROLE_CUES = {
    **_FIELD_ROLE,
    "party_size": re.compile(
        rf"{_FIELD_ROLE['party_size'].pattern}|(?:식사|방\s*이용)\s*(?:하러|할)\s*(?:올\s*)?사람"
    ),
    "duration": re.compile(
        rf"{_FIELD_ROLE['duration'].pattern}|(?:방|스터디룸)\s*을\s*(?:쓰|이용하)는\s*데\s*필요한\s*시간"
    ),
}
_OTHER_ROLE = re.compile(
    r"(?:회사|학교|직장)\s*(?:의\s*)?(?:면담|회의|발표|일정|예약)|"
    r"(?:서류|확인서)\s*(?:발급|제출|마감)|"
    r"(?:보호자|동생|형제|친구|다른\s*(?:사람|예약))\s*(?:의|은|는)|"
    r"(?:공연|영상|장비|수령|대기|마감|제출|설명서|참고\s*사진)"
)
_PERSON = re.compile(r"(?<![가-힣])[가-힣]{2,5}(?=\s*(?:선생님|디자이너|스타일리스트))")
_EXPLICIT_NAME = re.compile(
    r"^\s*(?:은|는|이|가)\s+(?P<name>[가-힣]{2,5})(?=\s*(?:입니다|이에요|예요))"
)
_CHOICE = re.compile(
    r"(?:또는|혹은|이랑|두\s*가지|중에|하나를\s*고르|(?<=[가-힣])(?:과|와)\s+[가-힣])"
)
_BACKWARD_WITHDRAWAL = re.compile(r"(?:그|방금|앞(?:서|에서))\s*(?:변경|정정|수정|요청)")
_SHORT_WITHDRAWAL = re.compile(r"^\s*(?:그건|그거는|그것은)\s*(?:취소|철회|없던\s*일)")
_COMPACT_DATE_ALTERNATIVE = re.compile(
    r"(?<=[0-9일])(?:이)?나\s*(?P<day>[0-9]{1,2}\s*일|[월화수목금토일]요일)"
)


@dataclass(frozen=True)
class _Link:
    status: str
    value: str | None = None


def _clauses(utterance: str) -> list[tuple[str, str]]:
    parts = _CLAUSE_WITH_MARK.split(utterance)
    return list(zip(parts[::2], [*parts[1::2], ""], strict=True))


def _withdraws(clause: str) -> bool:
    match = _WITHDRAWAL.search(clause)
    return match is not None and not _PRE_ACTION_NEGATION.search(clause[: match.start()])


def _reference_fields(
    match: re.Match[str], clause: str, fields: tuple[str, ...]
) -> tuple[str, ...]:
    role = match["external_role"] or match["backward_role"] or ""
    explicit = tuple(
        field for field in fields if _ROLE_CUES[field].search(clause[: match.start()] + role)
    )
    pointing = re.sub(r"\s+", "", match["pointing"] or "")
    words = [word for word in _REFERENCE_FIELDS if pointing == f"그{word}" or role.endswith(word)]
    possible = {field for word in words for field in _REFERENCE_FIELDS[word]}
    if not possible:
        return explicit
    return tuple(
        field for field in fields if field in possible and (not explicit or field in explicit)
    )


def _candidate_mentions(field: str, clause: str) -> list[tuple[object | None, str]]:
    anchor = _ROLE_CUES[field].search(clause)
    if anchor is None or _OTHER_ROLE.search(clause) or _REFERENCE.search(clause):
        return []
    tail = clause[anchor.end() :]
    if field in TYPED_FIELDS:
        mentions = [(value, source) for source, value in _source_mentions(field, tail)]
        if field == "date" and mentions:
            mentions.extend(
                (None, match["day"]) for match in _COMPACT_DATE_ALTERNATIVE.finditer(tail)
            )
        return mentions
    if field == "designer":
        return [(person[0], person[0]) for person in _PERSON.finditer(tail)]
    if field == "user_name" and (match := _EXPLICIT_NAME.match(tail)) is not None:
        return [(match["name"], match["name"])]
    return list(_candidate_sources(field, clause).items())


def _resolve_reference(
    field: str, before: list[tuple[str, str]], *, committed: bool, external: bool
) -> _Link:
    if not committed:
        return _Link("uncommitted")
    if external:
        return _Link("missing")
    candidates: dict[object, str] = {}
    unresolved = 0
    for clause, mark in before:
        mentions = _candidate_mentions(field, clause)
        if not mentions:
            continue
        if (
            "?" in mark
            or "？" in mark
            or _withdraws(clause)
            or (_UNCONFIRMED.search(clause) and not _CHOICE.search(clause))
        ):
            continue
        candidates.update((value, source) for value, source in mentions if value is not None)
        unresolved += sum(value is None for value, _ in mentions)
        if _CHOICE.search(clause) or len(candidates) + unresolved > 1:
            return _Link("ambiguous")
    if not candidates:
        return _Link("missing")
    return _Link("linked", next(iter(candidates.values())))


def _later_withdraws(field: str, fields: tuple[str, ...], later: list[tuple[str, str]]) -> bool:
    follows_reference = True
    adjacent = True
    for text, mark in later:
        if text.strip() in {"", "아", "어", "음"}:
            continue
        adjacent_withdrawal = adjacent and _SHORT_WITHDRAWAL.search(text)
        adjacent = False
        if "?" in mark or "？" in mark or _OTHER_ROLE.search(text):
            continue
        targets = {name for name in fields if _ROLE_CUES[name].search(text)}
        if _withdraws(text) and (
            field in targets
            or (
                not targets
                and follows_reference
                and (adjacent_withdrawal or _BACKWARD_WITHDRAWAL.search(text))
            )
        ):
            return True
        if _REQUEST.search(text):
            follows_reference = False
    return False


def _links(operation: str, state: str, utterance: str) -> dict[str, _Link]:
    if (
        operation not in _CONTEXT
        or _FLAT[operation].actions_by_state.get(state) != _COLLECTION_ACTIONS
    ):
        return {}
    fields = _CONTEXT[operation][3]
    clauses = _clauses(utterance)
    links: dict[str, _Link] = {}
    for index, (clause, mark) in enumerate(clauses):
        if _OTHER_ROLE.search(clause):
            continue
        for mention in _REFERENCE.finditer(clause):
            tail = clause[mention.end() :]
            if not (_UPDATE.search(tail) or _withdraws(tail)):
                continue
            targets = _reference_fields(mention, clause, fields)
            if len(targets) > 1:
                targets = tuple(
                    field
                    for field in targets
                    if any(_candidate_mentions(field, earlier) for earlier, _ in clauses[:index])
                )
            if len(targets) != 1:
                continue
            field = targets[0]
            later = clauses[index + 1 :]
            if any(
                _candidate_sources(field, text + mark) and _REQUEST.search(text)
                for text, mark in later
            ):
                continue
            withdrawn = _withdraws(clause) or _later_withdraws(field, fields, later)
            committed = bool(
                _REQUEST.search(tail)
                and not withdrawn
                and not _UNCONFIRMED.search(clause)
                and "?" not in mark
                and "？" not in mark
            )
            link = _resolve_reference(
                field, clauses[:index], committed=committed, external=bool(mention["external"])
            )
            previous = links.get(field)
            links[field] = link if previous is None or previous == link else _Link("ambiguous")
    return links


def apply_cross_sentence_reference(
    operation: str, state: str, utterance: str, native: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Replace or withhold only a reference target in a native collection delta."""
    result = dict(native)
    if native.get("user_action") not in _COLLECTION_ACTIONS:
        return result, {}
    links = _links(operation, state, utterance)
    for field, link in links.items():
        result[field] = link.value
    if links:
        fields = _CONTEXT[operation][3]
        if any(link.value is not None for link in links.values()):
            result["user_action"] = "continue_collecting"
        elif any(native.get(field) is not None for field in links) and not any(
            result.get(field) is not None for field in fields
        ):
            result["user_action"] = "unknown"
    return result, {field: link.status for field, link in links.items()}


def apply_context_field_evidence(
    operation: str,
    state: str,
    utterance: str,
    prior: Mapping[str, Any],
    native: Mapping[str, Any],
    link_statuses: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Run the existing field gate and accept only independently verified links."""
    result, withheld = validate_field_evidence(operation, state, utterance, prior, native)
    if "linked" not in link_statuses.values():
        return result, withheld
    for field, link in _links(operation, state, utterance).items():
        if link.status == link_statuses.get(field) == "linked" and link.value == native.get(field):
            result[field] = native[field]
            withheld.pop(field, None)
            result["user_action"] = native["user_action"]
    return result, withheld


def recover_referenced_correction(
    operation: str, state: str, utterance: str, raw: Any, error: Exception
) -> tuple[dict[str, Any], str] | None:
    """Recover only an out-of-state change action with a proven reference target."""
    if type(error) is not ValueError or operation not in _CONTEXT:
        return None
    spec = _FLAT[operation]
    allowed = spec.actions_by_state.get(state, frozenset())
    if (
        allowed != _COLLECTION_ACTIONS
        or str(error) != f"user_action must be one of {sorted(allowed)}"
    ):
        return None
    if not isinstance(raw, Mapping) or raw.keys() != spec.defaults.keys():
        return None
    if any(value is not None and not isinstance(value, str) for value in raw.values()):
        return None
    if raw["intent"] != "reservation" and (
        raw["intent"] is not None or not spec.allows_null_intent
    ):
        return None
    action = raw["user_action"]
    if not isinstance(action, str) or action not in spec.rules or not action.startswith("change_"):
        return None
    field = action.removeprefix("change_")
    links = _links(operation, state, utterance)
    if set(links) != {field} or links[field].value is None:
        return None
    if (raw["selected_time"] or "").strip():
        return None
    siblings = {key for key in spec.field_names - {field} if (raw[key] or "").strip()}
    if any(
        _canonical(key, raw[key]) in _candidate_sources(key, utterance)
        or _supports_correction(operation, key, raw[key], utterance)
        for key in siblings
    ):
        return None
    repaired = {
        **raw,
        **dict.fromkeys(siblings),
        field: links[field].value,
        "user_action": "continue_collecting",
    }
    return repaired, "referenced_correction"
