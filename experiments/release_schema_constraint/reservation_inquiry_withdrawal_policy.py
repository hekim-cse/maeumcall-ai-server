"""Preserve the reservation when the caller withdraws a time inquiry."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    _COMMA,
    _offered_clocks,
)
from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    _sentences,
)
from experiments.release_schema_constraint.reservation_reask_hold_policy import (
    _ACTION,
    _HOLD,
    _STATE,
    _WITHDRAW_TARGET,
    _hold_reason,
    _other_booking,
    guard_reask_hold,
)
from experiments.release_schema_constraint.schema import _FLAT

RECOVERY_REASON = "inquiry_withdrawal_preserved"

_LOOKUP = r"(?:알아\s*(?:보|봐)|봐\s*주|확인하|조회하)"
_LOOKUP_OBJECT = (
    r"(?:그|이)\s*(?:시간|시각)에\s*"
    r"(?:시술|진료|커트|이용|입실|방|자리)(?:이|가)?\s*"
    r"(?:되|있|가능하)는지(?:는|를)?\s*"
)
_INQUIRY_WITHDRAWAL = re.compile(
    rf"(?:{_WITHDRAW_TARGET}|{_LOOKUP_OBJECT})"
    r"(?:(?:더|따로|이제|그만)\s*)?"
    rf"(?:{_LOOKUP}(?:\s*주)?지\s*"
    r"(?:않(?:으셔|아)도\s*(?:돼요|됩니다|괜찮아요)|말아\s*주세요|마세요)|"
    r"(?:조회|확인)(?:는|을)?\s*안\s*해\s*주셔도\s*(?:돼요|됩니다|괜찮아요)|"
    r"(?:조회|확인)(?:는|을)?\s*(?:됐어요|건너뛰고|여기서\s*멈춰\s*주세요))"
)
RENEWED_LOOKUP = re.compile(
    r"(?:(?:알아봐|확인해|조회해|찾아봐)\s*주(?:세요|실래요|시겠어요)|"
    r"(?:알아봐|확인|조회)\s*부탁(?:드(?:려요|립니다)|해요))"
    r"(?:\s*(?:감사(?:합니다|해요|드립니다)|고맙습니다|고마워요))*\s*$"
)
_RESERVATION_ACCEPTANCE = re.compile(
    r"(?:으로|로|부터)\s*(?:(?:진료|커트|식사|이용)\s*)?"
    r"예약\s*(?:부탁드(?:려요|립니다)|신청해\s*주세요)"
)


def _withdraws_only_inquiry(utterance: str, offered: Mapping[tuple[int, int], str]) -> bool:
    normalized = []
    found_withdrawal = False
    for sentence, mark, _, quoted in _sentences(utterance):
        if quoted:
            return False
        clauses = []
        parts = _COMMA.split(sentence)
        for index, part in enumerate(parts):
            clause = part.strip()
            interrogative = index == len(parts) - 1 and bool(set(mark) & {"?", "？"})
            if not interrogative and _INQUIRY_WITHDRAWAL.fullmatch(clause):
                found_withdrawal = True
                # Reuse the existing scope checks for adjacent and competing inquiries.
                clause = "그 시간은 확인하지 말아 주세요"
            elif not _other_booking(clause) and (
                (found_withdrawal and RENEWED_LOOKUP.search(clause))
                or _RESERVATION_ACCEPTANCE.search(clause)
            ):
                return False
            clauses.append(clause)
        normalized.append(", ".join(clauses) + mark)
    return (
        found_withdrawal and _hold_reason(" ".join(normalized), offered) == "reask_hold_withdrawal"
    )


def guard_inquiry_withdrawal(
    operation: str,
    state: str,
    utterance: str,
    alternative_times: Sequence[str],
    raw: Any,
) -> tuple[dict[str, Any], str] | None:
    """Replace only a contract-shaped inquiry action with a proven hold."""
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
    if offered and _withdraws_only_inquiry(utterance, offered):
        return {**raw, "user_action": _HOLD}, RECOVERY_REASON
    return None


def guard_with_inquiry_withdrawal(operation, state, utterance, options, raw):
    """Apply the new withdrawal proof or keep the existing hold rules."""
    proof = guard_inquiry_withdrawal(operation, state, utterance, options, raw)
    if proof is not None:
        return proof
    return guard_reask_hold(
        operation, state, utterance, options, raw, additional_lookup=RENEWED_LOOKUP
    )
