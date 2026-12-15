"""Prompt variants for the RC16 factorial test of field role and commitment."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from experiments.release_schema_constraint.hierarchy_fields import (
    _CRITERIA,
    _STAGE_INSTRUCTIONS,
    hierarchy_messages,
)

_FOCUSED_INSTRUCTIONS = {
    "fit": (
        "판정 질문: 표시된 원문 구간의 값은 이번 예약에서 이 필드가 뜻하는 역할을 맡는가? "
        "각 필드의 exact_source_occurrences 위치에서 그 값을 설명하는 대상과 행동을 확인한다. "
        "이번 예약의 해당 필드에 연결되는 근거가 있으면 문자열 1을 출력한다. "
        "같은 종류의 값이어도 다른 사람, 서류, 시설, 다른 활동에 연결되거나 "
        "필드가 요구하는 전체 값의 일부이면 문자열 0을 출력한다. "
        "후보 값이 부정·철회됐거나 이번 필드에 대한 단순 기존값 반복이면 0이다. "
        "아직 정하지 않은 값도 이번 예약에서 이 필드가 뜻하는 역할이라면 1이다. "
        "전체 예약 인원은 부분 인원이나 별도 활동 인원과 구분하며, "
        "잠정적인 전체 예약 인원도 이 단계에서는 전체 인원으로 판단한다."
    ),
    "certainty": (
        "판정 질문: 사용자가 표시된 원문 구간의 값을 이번 예약의 이 필드에 지금 반영하기로 했는가? "
        "각 필드의 exact_source_occurrences 위치를 확인하고, 그 값에 실제로 걸리는 표현을 찾는다. "
        "같은 필드와 값을 대상으로 현재 예약의 신규 입력이나 정정을 확정한 진술 또는 요청이면 "
        "문자열 1을 출력한다. 가능성, 조건, 추후 확인이나 선택을 나타내면 문자열 0을 출력한다. "
        "같은 문장에 확정 요청이 있어도 그 요청이 다른 필드, 다른 값 또는 다른 활동을 가리키면 0이다. "
        "이전 예약값은 갱신 여부를 확인하는 데만 사용하고, 표현이 정하지 않은 값을 추론하지 않는다."
    ),
}


def role_commitment_messages(
    operation: str,
    state: str,
    prior_fields: Mapping[str, Any],
    user_message: str,
    proposals: Mapping[str, Mapping[str, Any]],
    stage: str,
    *,
    focused: bool,
) -> list[dict[str, str]]:
    """Reuse the validated input payload and vary only the current stage's rubric."""
    if stage not in _FOCUSED_INSTRUCTIONS:
        raise ValueError("Expected fit or certainty stage")
    messages = hierarchy_messages(operation, state, prior_fields, user_message, proposals, stage)
    if focused:
        baseline_rubric = f"{_CRITERIA}\n{_STAGE_INSTRUCTIONS[stage]}"
        # Split from the right so text inside the input payload stays untouched.
        context, output_contract = messages[1]["content"].rsplit(baseline_rubric, 1)
        messages[1]["content"] = context + _FOCUSED_INSTRUCTIONS[stage] + output_contract
    return messages
