"""Experiment-only checks for explicit corrections and designer name storage.

Both options run after the CS24 reference resolver. The correction option
keeps an existing model proposal only when the same field and value have a
direct, committed request. Designer normalization checks the full source span
before changing the stored representation.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

from experiments.release_schema_constraint.reservation_contract_recovery_policy import (
    _candidate_sources,
    _canonical,
    _supports_correction,
)
from experiments.release_schema_constraint.reservation_cross_sentence_policy import (
    _COLLECTION_ACTIONS,
    _OTHER_ROLE,
    _clauses,
    _later_withdraws,
    apply_context_field_evidence,
)
from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    _source_mentions,
)
from experiments.release_schema_constraint.reservation_transition_policy import (
    _FIELD_ROLE,
    _UNCONFIRMED,
    _evidence_rejection,
    _has_role,
)
from experiments.release_schema_constraint.schema import _FLAT
from experiments.release_schema_constraint.semantic_gates import _CONTEXT

# Commas are deliberately retained for conditional scope.
_SENTENCE_BOUNDARY = re.compile(r"([.!?。！？;；\n]+)")
_QUOTES = re.compile(r"""["'“”‘’「」『』]""")
_EXPLICIT_ASSIGNMENT = re.compile(
    r"(?:으?로)(?:만)?\s*(?P<verb>정정\s*해|늘려)\s*주세[요욥]"
    r"(?:\s*(?:감사합니다|고맙습니다))?\s*$"
)
_SCOPE_BLOCKERS = re.compile(
    rf"{_UNCONFIRMED.pattern}|\b만약|(?:면|을지)(?=[,，])|는\s*전제|지\s*마세|않|보류|"
    r"(?<![가-힣])(?:안|못)\s+(?:정정|늘려)|(?:정할|결정할)게요"
)
_PENDING_TAIL = re.compile(
    r"^(?:아\s*[,，]\s*)?(?:아직|우선|일단)\s*"
    r"(?:(?:확정|결정|정한\s*건|변경|정정)(?:은|는|이)?\s*(?:아니|안|하지\s*않)|"
    r"(?:고민|검토)\s*중(?:이에요|입니다)?\s*$)"
)
_KEEP_BOOKING = re.compile(
    r"^(?:제\s+|이번\s*)?예약(?:은|을)\s*(?:원래\s*)?(?:그대로|기존대로)\s*"
    r"(?:둘게요|두세요|유지해\s*주세요|진행해\s*주세요)\s*$"
)
_COURTESY_NAME = re.compile(r"(?P<name>[가-힣]{2,4})\s*선생님")
_ROLE_ONLY = frozenset(
    {"선생님", "원장님", "실장님", "부원장님", "디자이너", "디자이너님", "스타일리스트"}
)
_NON_NAMES = frozenset(
    {"가능한", "근무하는", "아무", "어느", "다른", "담당", "원장", "실장", "부원장"}
)
_THIRD_PARTY = re.compile(
    r"(?:동료|보호자|가족|동생|형제|친구|지인|다른\s*(?:사람|예약))\s*(?:의|은|는|이|가)"
)


def _is_collecting(operation: str, state: str) -> bool:
    return (
        operation in _CONTEXT
        and _FLAT[operation].actions_by_state.get(state) == _COLLECTION_ACTIONS
    )


def _sentences(utterance: str) -> Iterator[tuple[str, str, str, bool]]:
    parts = _SENTENCE_BOUNDARY.split(utterance)
    open_quote: str | None = None
    quote_pairs = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"', "'": "'"}
    for index in range(0, len(parts), 2):
        clause = parts[index]
        quoted = open_quote is not None
        for quote in _QUOTES.findall(clause):
            if open_quote == quote:
                open_quote = None
            elif open_quote is None:
                open_quote = quote_pairs.get(quote)
        mark = parts[index + 1] if index + 1 < len(parts) else ""
        later = "".join(parts[index + 2 :])
        yield clause, mark, later, quoted or bool(_QUOTES.search(clause))


def _withdrawn(field: str, fields: tuple[str, ...], later: str) -> bool:
    clauses = _clauses(later)
    if _later_withdraws(field, fields, clauses):
        return True
    # A later field mention can set the topic for a following pending answer,
    # including when that field was introduced in a question.
    topic = {field}
    for clause, mark in clauses:
        topic = {key for key in fields if _FIELD_ROLE[key].search(clause)} or topic
        if set(mark) & {"?", "？"}:
            continue
        if _KEEP_BOOKING.fullmatch(clause.strip()) or (
            topic == {field} and _PENDING_TAIL.match(clause.strip())
        ):
            return True
    return False


def _explicit_candidates(
    operation: str, field: str, utterance: str
) -> tuple[dict[object, tuple[str, str | None]], set[object]]:
    """Separate current-booking assignments from values scoped to other roles."""
    if field not in TYPED_FIELDS:
        return {}, set()
    fields = _CONTEXT[operation][3]
    candidates = {}
    foreign_values = set()
    for clause, mark, later, quoted in _sentences(utterance):
        mentions = _source_mentions(field, clause)
        if len(mentions) != 1 or mentions[0][1] is None:
            continue
        source, value = mentions[0]
        for occurrence in re.finditer(r"(?<![0-9A-Za-z가-힣])" + re.escape(source), clause):
            prefix, suffix = clause[: occurrence.start()], clause[occurrence.end() :]
            assignment = _EXPLICIT_ASSIGNMENT.fullmatch(suffix)
            if not (
                assignment
                and _FIELD_ROLE[field].search(prefix)
                and _has_role(operation, field, prefix, suffix, clause, asked=False)
            ):
                continue
            verb = assignment["verb"]
            if verb == "늘려" and field not in {"party_size", "duration"}:
                continue
            if _OTHER_ROLE.search(clause) or _THIRD_PARTY.search(clause):
                foreign_values.add(value)
                continue
            blocked = quoted or set(mark) & {"?", "？"} or _SCOPE_BLOCKERS.search(clause)
            withdrawn = _withdrawn(field, fields, later)
            status = "withdrawn" if withdrawn else "unconfirmed" if blocked else None
            candidates[value] = (verb, status)
    return candidates, foreign_values


def recover_explicit_correction(
    operation: str, state: str, utterance: str, raw: Any, error: Exception
) -> tuple[dict[str, Any], str] | None:
    """Repair only an out-of-state change action for a proven direct correction."""
    if type(error) is not ValueError or not _is_collecting(operation, state):
        return None
    spec = _FLAT[operation]
    if str(error) != f"user_action must be one of {sorted(_COLLECTION_ACTIONS)}":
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
    if not isinstance(action, str) or not action.startswith("change_") or action not in spec.rules:
        return None
    field = action.removeprefix("change_")
    value = _canonical(field, raw[field]) if isinstance(raw.get(field), str) else None
    if value is None or (raw["selected_time"] or "").strip():
        return None
    candidates, _ = _explicit_candidates(operation, field, utterance)
    if set(candidates) != {value} or candidates[value][1] is not None:
        return None
    siblings = {key for key in spec.field_names - {field} if (raw[key] or "").strip()}
    for key in siblings:
        alternatives, _ = _explicit_candidates(operation, key, utterance)
        if (
            _canonical(key, raw[key]) in _candidate_sources(key, utterance)
            or _supports_correction(operation, key, raw[key], utterance)
            or any(status is None for _, status in alternatives.values())
        ):
            return None
    return {
        **raw,
        **dict.fromkeys(siblings),
        "user_action": "continue_collecting",
    }, "explicit_correction"


def _normalize_designer(
    operation: str, utterance: str, proposal: str
) -> tuple[str | None, str | None]:
    proposal = proposal.strip()
    if proposal in _ROLE_ONLY:
        return None, "designer_title_only"
    matched = _COURTESY_NAME.fullmatch(proposal)
    name = matched["name"] if matched else proposal
    if not re.fullmatch(r"[가-힣]{2,4}", name) or name in _NON_NAMES or name in _ROLE_ONLY:
        return None, None
    fields = _CONTEXT[operation][3]
    pattern = re.compile(rf"(?<![0-9A-Za-z가-힣]){re.escape(name)}\s*선생님")
    for clause, mark, later, quoted in _sentences(utterance):
        if (
            quoted
            or _SCOPE_BLOCKERS.search(clause)
            or _OTHER_ROLE.search(clause)
            or _THIRD_PARTY.search(clause)
        ):
            continue
        if _withdrawn("designer", fields, later):
            continue
        for source in pattern.finditer(clause):
            if (
                _evidence_rejection(operation, "designer", source[0], [clause, mark], asked=False)
                is None
            ):
                return name, "designer_honorific_normalized"
    return None, "designer_honorific_unverified" if matched else None


def apply_correction_honorific_evidence(
    operation: str,
    state: str,
    utterance: str,
    prior: Mapping[str, Any],
    native: Mapping[str, Any],
    link_statuses: Mapping[str, str],
    *,
    explicit_correction: bool,
    normalize_designer: bool,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Compose the frozen field gate and two independently enabled checks."""
    result, evidence = apply_context_field_evidence(
        operation, state, utterance, prior, native, link_statuses
    )
    if not _is_collecting(operation, state) or native.get("user_action") != "continue_collecting":
        return result, evidence
    for field in _CONTEXT[operation][3]:
        proposal = native.get(field)
        if not isinstance(proposal, str) or link_statuses.get(field) == "linked":
            continue
        if explicit_correction and field in TYPED_FIELDS:
            candidates, foreign_values = _explicit_candidates(operation, field, utterance)
            value = _canonical(field, proposal)
            if value in candidates:
                verb, status = candidates[value]
                previous = (
                    _canonical(field, prior[field]) if isinstance(prior.get(field), str) else None
                )
                if len(candidates) > 1:
                    status = "ambiguous_correction"
                elif (
                    verb == "늘려"
                    and isinstance(previous, int)
                    and isinstance(value, int)
                    and value <= previous
                ):
                    status = "inconsistent_increase"
                result[field] = None if status else proposal
                evidence[field] = status or "explicit_correction"
            elif value in foreign_values:
                result[field] = None
                evidence[field] = "ungrounded_role"
        if normalize_designer and operation == "hair_salon_extraction" and field == "designer":
            name, status = _normalize_designer(operation, utterance, proposal)
            if status is not None:
                result[field] = name
                evidence[field] = status
    if evidence:
        result["user_action"] = (
            "continue_collecting"
            if any(result.get(field) is not None for field in _CONTEXT[operation][3])
            else "unknown"
        )
    return result, evidence
