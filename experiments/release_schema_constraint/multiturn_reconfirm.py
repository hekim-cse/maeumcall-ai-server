"""Experiment-only lexical reconfirmation of explicitly tentative fields.

The clause and field cues do not resolve discourse scope, reported speech or
quoted instructions. The native model still decides values and other roles.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import Enum
from typing import Any

from experiments.release_schema_constraint.selective_fields import (
    _collection_fields,
    finish_selective_delta,
)

_CLAUSE_BOUNDARY = re.compile(r"[.!?。！？;；,，\n]+")
_TENTATIVE = re.compile(
    r"까\s*(?:하|했|생각)|(?:할|될|있을)\s*수도|"
    r"(?:할|될|바꿀|옮길|받을|갈)지(?:는|도)|"
    r"(?:생각|고민|검토)\s*중|(?:아직|미리)\s*(?:안|못|미정)"
)
_COMMITMENT = re.compile(
    r"(?:확정|변경|수정|예약|접수|등록|옮겨|잡아|바꿔)\s*(?:해\s*)?주세[요욥]|"
    r"(?:확정|변경|예약|접수|진행|등록)\s*(?:했|하겠습니다|할게요)|(?:받을|이용할|쓸)게요"
)
_FIELD_CUES = {
    "department": re.compile(r"진료과"),
    "date": re.compile(r"예약\s*날짜|(?:진료|식사|시술|대관)\s*날짜|예약일|진료일"),
    "time": re.compile(r"(?:진료|식사|시술|예약)\s*(?:시간|시각)"),
    "start_time": re.compile(r"(?:시작|입실)\s*(?:시간|시각)"),
    "duration": re.compile(r"(?:이용|대관)\s*(?:시간|기간)"),
    "party_size": re.compile(r"예약\s*인원|(?:식사|방\s*이용)\s*인원|전체\s*인원"),
    "service_type": re.compile(r"시술\s*(?:종류|을|은|로)"),
    "designer": re.compile(r"담당|디자이너|스타일리스트"),
    "user_name": re.compile(r"예약자\s*(?:이름|성명|명의)?|접수\s*(?:성명|이름|명의)"),
}
_VALUE_CUES = {
    "department": re.compile(r"(?:내|외|안|치)과|의학과|신경과|피부과"),
    "date": re.compile(r"[0-9]+\s*월\s*[0-9]+\s*일"),
    "time": re.compile(r"[0-9]+\s*시(?=\s|[로에부쯤경])"),
    "start_time": re.compile(r"[0-9]+\s*시(?=\s|[로에부쯤경])"),
    "duration": re.compile(r"[0-9]+\s*(?:시간|분)\s*(?:동안|간)"),
    "party_size": re.compile(r"[0-9한두세네다섯여일곱덟아홉열]+\s*명"),
    "service_type": re.compile(r"염색|커트|펌|클리닉|스케일링"),
}
_SCENARIO_CUES = {
    "hospital_extraction": re.compile(r"진료|환자\s*예약"),
    "restaurant_extraction": re.compile(r"식사|식당|좌석|자리\s*예약"),
    "hair_salon_extraction": re.compile(r"시술|미용실"),
    "study_room_extraction": re.compile(r"스터디룸|방\s*(?:을|은|에|에서|이용)|대관"),
}
_QUESTIONS = {
    "department": "진료과는 어느 과로 확정할까요?",
    "date": "예약 날짜는 언제로 확정할까요?",
    "time": "이번 예약 시각은 몇 시로 확정할까요?",
    "start_time": "방 이용 시작 시각은 몇 시로 확정할까요?",
    "duration": "방을 얼마 동안 이용할지 확정해 주실 수 있나요?",
    "party_size": "실제 예약 인원은 모두 몇 명으로 확정할까요?",
    "service_type": "어떤 시술로 확정할까요?",
    "designer": "담당 선생님은 어느 분으로 확정할까요?",
    "user_name": "예약자 이름은 누구로 확정할까요?",
}


class _Status(Enum):
    TENTATIVE = "tentative"
    COMMITTED = "committed"


def _field_statuses(operation: str, utterance: str, fields: tuple[str, ...]) -> dict[str, _Status]:
    # Evaluate independent clauses in order. Require a unique field cue within
    # the clause so a broad uncertainty marker cannot wipe unrelated updates.
    statuses: dict[str, _Status] = {}
    for clause in _CLAUSE_BOUNDARY.split(utterance):
        if _TENTATIVE.search(clause):
            status = _Status.TENTATIVE
        elif _COMMITMENT.search(clause):
            status = _Status.COMMITTED
        else:
            continue
        targets = [field for field in fields if _FIELD_CUES[field].search(clause)]
        if not targets and _SCENARIO_CUES[operation].search(clause):
            targets = [
                field
                for field in fields
                if field in _VALUE_CUES and _VALUE_CUES[field].search(clause)
            ]
        if len(targets) == 1:
            statuses[targets[0]] = status
    return statuses


def reconfirm_delta(
    operation: str,
    state: str,
    utterance: str,
    prior: Mapping[str, Any],
    decoded: Mapping[str, Any],
) -> tuple[dict[str, Any], str | None, str | None]:
    """Mask a tentative collection delta and return one question for this turn.

    The caller checks the model response against the native validator before
    invoking this policy, then revalidates the returned delta before merging
    it. Every explicitly tentative field identified in source is preserved.
    The question targets the first deferred field. This experiment infers
    neither a value nor an answer to the question.
    """
    original = dict(decoded)
    try:
        fields = _collection_fields(operation, state)
    except ValueError:
        return original, None, None
    statuses = _field_statuses(operation, utterance, fields)
    deferred = [
        field
        for field, status in statuses.items()
        if status is _Status.TENTATIVE and field in prior
    ]
    if not deferred:
        return original, None, None

    masked = {**original, **dict.fromkeys(deferred)}
    result = finish_selective_delta(operation, state, original, masked)
    field = deferred[0]
    return result, field, _QUESTIONS[field]
