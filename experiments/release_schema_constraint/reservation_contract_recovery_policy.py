"""Experiment-only recovery and source-span selection for reservation deltas.

Recovery changes recognized action/field violations only. Span selection uses
local reservation role frames and overlapping source spans, never case labels.
The two policies can be run independently and require native validation after
any rewrite. These lexical frames do not model general Korean discourse.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from experiments.release_schema_constraint.reservation_grounding import (
    TYPED_FIELDS,
    _source_mentions,
    normalize_typed_value,
)
from experiments.release_schema_constraint.reservation_transition_policy import (
    _CLAUSE_WITH_MARK,
    _FIELD_ROLE,
    _RESERVATION_ROLE,
    _ROLE_CONFLICT,
    _UNCONFIRMED,
    _evidence_rejection,
)
from experiments.release_schema_constraint.schema import _FLAT
from experiments.release_schema_constraint.semantic_gates import _CONTEXT

_WORD = r"[0-9A-Za-z가-힣]+?(?:[-:][0-9A-Za-z가-힣]+?)*"
_VALUE = rf"(?P<value>{_WORD}(?:[ \t]+{_WORD}){{0,7}}?)"
_PARTICLE = r"(?:을|를|은|는|이|가)?\s+"
_ASSIGN = r"(?:으?로)(?:만)?\s*"
_REQUEST = r"(?:바꿔|옮겨|넣어|적어|잡아|(?:변경|정정|수정|확정|등록|예약)\s*해)\s*주세요"
_SUBMIT = rf"(?:{_REQUEST}|(?:부탁드립니다|부탁드려요))"
_ASSERT = r"(?:입니다|이에요|예요|이요)\s*$"
_SCOPED_VALUE = re.compile(
    rf"^\s*(?:(?:총|모두|정확히)\s+)?{_VALUE}(?:{_ASSIGN}{_SUBMIT}|{_ASSERT})"
)
_NAME_VALUE = re.compile(rf"^\s*{_VALUE}(?:이라는|라는)?\s+(?:이름|명의){_ASSIGN}{_SUBMIT}")
_POSTPOSITION_ROLE = re.compile(
    rf"^\s*(?:(?:이번에는|이번엔|다시|이번\s*예약은)\s+)?{_VALUE}{_ASSIGN}"
)
_POSTPOSITION_ACTION = re.compile(rf"^\s*(?:시술|시술\s*종류)(?:을|를)\s+{_REQUEST}")
_REPAIR_ACTION = re.compile(rf"{_REQUEST}|(?:변경|정정|수정|확정)\s*부탁")


def _clean(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def _committed_clauses(utterance: str) -> Iterable[str]:
    parts = _CLAUSE_WITH_MARK.split(utterance)
    for clause, mark in zip(parts[::2], [*parts[1::2], ""], strict=True):
        if not _UNCONFIRMED.search(clause) and "?" not in mark and "？" not in mark:
            yield clause


def _role_values(field: str, clause: str) -> Iterable[str]:
    for match in _FIELD_ROLE[field].finditer(clause):
        # A few field anchors already consume their particle (for example 시술을).
        tail = clause[match.end() :]
        delim = re.match(_PARTICLE, tail)
        if delim is not None:
            assignment = _SCOPED_VALUE.match(tail[delim.end() :])
            if assignment:
                yield assignment["value"]
    if _ROLE_CONFLICT.search(clause):
        return
    for reservation in _RESERVATION_ROLE.finditer(clause):
        tail = clause[reservation.end() :]
        if field == "user_name":
            name = _NAME_VALUE.match(tail)
            if name:
                yield name["value"]
        elif field == "service_type":
            assignment = _SCOPED_VALUE.match(tail)
            if assignment:
                yield assignment["value"]
    if field == "service_type":
        assignment = _POSTPOSITION_ROLE.match(clause)
        if assignment and _POSTPOSITION_ACTION.match(clause[assignment.end() :]):
            yield assignment["value"]


def _canonical(field: str, value: str) -> object | None:
    if field in TYPED_FIELDS:
        return normalize_typed_value(field, value)
    return _clean(value)


def _candidate_sources(field: str, utterance: str) -> dict[object, str]:
    sources: dict[object, str] = {}
    for clause in _committed_clauses(utterance):
        for value in _role_values(field, clause):
            canonical = _canonical(field, value)
            if canonical is not None:
                sources.setdefault(canonical, value)
    return sources


def _supports_correction(operation: str, field: str, value: str, utterance: str) -> bool:
    canonical = _canonical(field, value)
    for clause in _committed_clauses(utterance):
        if not _REPAIR_ACTION.search(clause):
            continue
        if canonical is not None and canonical in _candidate_sources(field, clause):
            return True
        if _evidence_rejection(operation, field, value, [clause, ""], asked=False) is None:
            return True
    return False


def recover_contract_delta(
    operation: str, state: str, utterance: str, raw: Any, error: Exception
) -> tuple[dict[str, Any], str] | None:
    """Repair only matching native validation errors in a collection state."""
    if type(error) is not ValueError or operation not in _CONTEXT:
        return None
    spec = _FLAT[operation]
    allowed = spec.actions_by_state.get(state, frozenset())
    if allowed != {"continue_collecting", "unknown"}:
        return None
    if not isinstance(raw, Mapping) or raw.keys() != spec.defaults.keys():
        return None
    intent = raw["intent"]
    if intent != "reservation" and (intent is not None or not spec.allows_null_intent):
        return None
    if any(value is not None and not isinstance(value, str) for value in raw.values()):
        return None
    action = raw["user_action"]
    present = {
        field for field in spec.field_names if isinstance(raw[field], str) and raw[field].strip()
    }
    if "selected_time" in present or not isinstance(action, str) or action not in spec.rules:
        return None
    rule = spec.rules[action]
    forbidden = present - rule.allowed_fields
    expected_forbidden = f"{action} must not include current-turn fields: {sorted(forbidden)}"
    expected_action = f"user_action must be one of {sorted(allowed)}"
    correction = action.removeprefix("change_")
    if action == "unknown" and forbidden and str(error) == expected_forbidden:
        if any(
            _supports_correction(operation, field, raw[field], utterance) for field in forbidden
        ):
            return None
        return {**raw, **dict.fromkeys(forbidden)}, "unknown_with_values"
    if (
        not action.startswith("change_")
        or correction not in _CONTEXT[operation][3]
        or str(error) != expected_action
    ):
        return None
    if correction not in present or not _supports_correction(
        operation, correction, raw[correction], utterance
    ):
        return None
    siblings = present - {correction}
    if any(
        _canonical(field, raw[field]) in _candidate_sources(field, utterance)
        or _supports_correction(operation, field, raw[field], utterance)
        for field in siblings
    ):
        return None
    reason = "sibling_values" if siblings else "unsupported_correction"
    return {**raw, **dict.fromkeys(siblings), "user_action": "continue_collecting"}, reason


def _as_prefix_values(field: str, source: str) -> set[object]:
    return {
        value
        for end in range(1, len(source))
        if (value := _canonical(field, source[:end])) is not None
    }


def _boundary_related(field: str, proposal: str, source: str, utterance: str) -> bool:
    old = _canonical(field, proposal)
    new = _canonical(field, source)
    if old is None or new is None or old == new:
        return False
    if field in {"time", "start_time", "duration"}:
        if old in _as_prefix_values(field, source):
            return True
        return any(
            value == old and new in _as_prefix_values(field, mention)
            for mention, value in _source_mentions(field, utterance)
        )
    if field in TYPED_FIELDS:
        return False
    if len(_clean(proposal)) > len(_clean(source)) and _clean(proposal) not in _clean(utterance):
        return False
    if field == "user_name":
        # Korean full names can share a two-syllable call name without spaces.
        return min(len(proposal), len(source)) >= 2 and (
            _clean(proposal).endswith(_clean(source)) or _clean(source).endswith(_clean(proposal))
        )
    left, right = sorted((_clean(proposal), _clean(source)), key=len)
    return f" {left} " in f" {right} "


def select_grounded_spans(
    operation: str,
    state: str,
    utterance: str,
    native: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Rewrite only a native proposal tied to one committed, overlapping span."""
    selected = dict(native)
    if operation not in _CONTEXT:
        return selected, {}
    spec = _FLAT[operation]
    action = native.get("user_action")
    fields = _CONTEXT[operation][3]
    if action not in spec.actions_by_state.get(state, ()):
        return selected, {}
    changes: dict[str, str] = {}
    for field in fields:
        proposal = native.get(field)
        if not isinstance(proposal, str):
            continue
        sources = _candidate_sources(field, utterance)
        canonical_proposal = _canonical(field, proposal)
        related = {
            canonical: source
            for canonical, source in sources.items()
            if canonical_proposal == canonical
            or _boundary_related(field, proposal, source, utterance)
        }
        if len(related) > 1:
            selected[field] = None
            changes[field] = "ambiguous_span"
        elif related and canonical_proposal not in related:
            selected[field] = next(iter(related.values()))
            changes[field] = "boundary_repair"
    if any(reason == "ambiguous_span" for reason in changes.values()) and (
        action != "continue_collecting"
        or not any(selected.get(field) is not None for field in fields)
    ):
        selected["user_action"] = "unknown"
    return selected, changes
