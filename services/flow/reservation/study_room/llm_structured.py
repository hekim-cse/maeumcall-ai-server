from __future__ import annotations

import json
from typing import Any

from llm.huggingface_provider import complete_hf_json
from llm.structured_output import (
    ActionFieldRule,
    action_field_rules_json_for_state,
    allowed_actions_json_for_state,
    allowed_string_for_state,
    build_action_field_contract,
    build_state_action_contract,
    complete_validated_json,
    optional_string,
    render_scope_contract,
    require_exact_keys,
    validate_action_field_delta,
)
from services.flow.reservation.common.confirmation import eligible_alternatives
from services.flow.reservation.common.structured_contract import (
    STANDARD_ALTERNATIVE_SELECTION_STATES,
    validate_alternative_time_selection,
)

DEFAULT_STUDY_ROOM_STRUCTURED_RESULT: dict[str, Any] = {
    "intent": "reservation",
    "date": None,
    "start_time": None,
    "duration": None,
    "party_size": None,
    "user_name": None,
    "user_action": "unknown",
    "selected_time": None,
}
STUDY_ROOM_ACTIONS_BY_STATE, STUDY_ROOM_USER_ACTIONS = build_state_action_contract(
    {
        "greeting": frozenset({"continue_collecting", "unknown"}),
        "collecting_reservation_info": frozenset({"continue_collecting", "unknown"}),
        "confirming_info": frozenset(
            {
                "confirm",
                "change_date",
                "change_start_time",
                "change_duration",
                "change_party_size",
                "change_user_name",
                "change_info",
                "unknown",
            }
        ),
        "reservation_available": frozenset(
            {"confirm_reservation", "ask_other_time", "change_date", "unknown"}
        ),
        "reservation_unavailable": frozenset(
            {"select_alternative_time", "ask_other_time", "change_date", "unknown"}
        ),
        "reservation_confirmed": frozenset({"go_closing", "unknown"}),
        "closing": frozenset({"end_call", "unknown"}),
    }
)
STUDY_ROOM_FIELD_NAMES = frozenset(
    {"date", "start_time", "duration", "party_size", "user_name", "selected_time"}
)
STUDY_ROOM_CHANGE_TARGETS = {
    "change_date": "date",
    "change_start_time": "start_time",
    "change_duration": "duration",
    "change_party_size": "party_size",
    "change_user_name": "user_name",
}
STUDY_ROOM_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=STUDY_ROOM_FIELD_NAMES,
    user_actions=STUDY_ROOM_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in STUDY_ROOM_USER_ACTIONS}
    | {
        "continue_collecting": ActionFieldRule(
            allowed_fields=STUDY_ROOM_FIELD_NAMES - {"selected_time"}
        ),
        **{
            action: ActionFieldRule(allowed_fields=frozenset({field_name}))
            for action, field_name in STUDY_ROOM_CHANGE_TARGETS.items()
        },
        "select_alternative_time": ActionFieldRule(
            allowed_fields=frozenset({"selected_time"}),
            required_fields=frozenset({"selected_time"}),
        ),
    },
)


def analyze_study_room_reservation_user_message(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    """
    스터디룸 예약 사용자 발화를 LLM structured output으로 분석한다.

    분석 대상:
    - date
    - start_time
    - duration
    - party_size
    - user_name
    - user_action
    - selected_time
    """
    prompt = build_study_room_reservation_analysis_prompt(
        conversation_state=conversation_state,
        user_message=user_message,
        alternative_times=alternative_times,
    )

    return complete_validated_json(
        [
            {
                "role": "system",
                "content": (
                    "너는 전화 시뮬레이션 서버의 대화 상태 분석기이다. "
                    "반드시 JSON 객체만 출력한다. 설명 문장, markdown, 코드블록은 출력하지 않는다."
                    + render_scope_contract(
                        purpose="스터디룸 이용 시간을 예약하는 것",
                        supported=(
                            "스터디룸 예약을 시작하거나 진행 중 날짜·시간·이용 기간 등 "
                            "일부 조건을 제공·변경하고 가능한 이용 시간을 묻는 요청"
                        ),
                        outside="예약 없이 시설 비품·운영 정책만 확인하는 요청",
                    )
                ),
            },
            {"role": "user", "content": prompt},
        ],
        completion=complete_hf_json,
        validator=lambda parsed: _normalize_study_room_analysis_result(
            parsed,
            conversation_state=conversation_state,
            alternative_times=eligible_alternatives(user_message, alternative_times),
        ),
        operation="study_room_extraction",
    )


def build_study_room_reservation_analysis_prompt(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None = None,
) -> str:
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        STUDY_ROOM_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=STUDY_ROOM_ACTIONS_BY_STATE,
        contract=STUDY_ROOM_ACTION_FIELD_CONTRACT,
    )
    available_alternatives = json.dumps(alternative_times or [], ensure_ascii=False)
    return f"""
다음은 사용자가 스터디룸 예약 전화를 연습하는 시뮬레이션입니다.
사용자 발화를 분석해서 JSON 객체만 반환하세요.

현재 conversation_state:
{conversation_state}
현재 상태에서 허용된 user_action:
{allowed_actions}
현재 상태의 행동별 이번 턴 필드 계약:
{action_field_rules}
서버가 제시한 대체 시간:
{available_alternatives}

사용자 발화:
{user_message}

반환 JSON schema:
{{
  "intent": "reservation",
  "date": string 또는 null,
  "start_time": string 또는 null,
  "duration": string 또는 null,
  "party_size": string 또는 null,
  "user_name": string 또는 null,
  "user_action": string,
  "selected_time": string 또는 null
}}

필드 기준:
- date: 이용 날짜. 예: 오늘, 내일, 모레, 이번 주말, 6월 20일
- start_time: 시작 시간. 예: 오후 2시, 오전 10시, 7시
- duration: 이용 시간. 예: 2시간, 3시간
- party_size: 이용 인원. 예: 2명, 4명
- user_name: 예약자 이름. 이름이 없으면 null
- selected_time: 대체 시간 선택 발화에서 선택한 시간. 예: 오후 3시. 없으면 null
- user_action:
  - greeting 또는 collecting_reservation_info 상태:
    - 예약 정보를 말하면 "continue_collecting"
    - 불명확하면 "unknown"
  - confirming_info 상태:
    - 정보가 맞다고 확인하면 "confirm"
    - 날짜를 바꾸려 하면 "change_date"
    - 시작 시간을 바꾸려 하면 "change_start_time"
    - 이용 시간을 바꾸려 하면 "change_duration"
    - 인원을 바꾸려 하면 "change_party_size"
    - 예약자 이름을 바꾸려 하면 "change_user_name"
    - 전체 정보가 틀렸다고 하면 "change_info"
    - 불명확하면 "unknown"
  - reservation_available 상태:
    - 예약 확정을 원하면 "confirm_reservation"
    - 다른 시간을 원하면 "ask_other_time"
    - 날짜 변경을 원하면 "change_date"
    - 불명확하면 "unknown"
  - reservation_unavailable 상태:
    - 제안된 대체 시간을 선택하면 "select_alternative_time"
    - 다른 시간을 원하면 "ask_other_time"
    - 날짜 변경을 원하면 "change_date"
    - 불명확하면 "unknown"
  - reservation_confirmed 상태:
    - 감사/확인/마무리 발화이면 "go_closing"
    - 불명확하면 "unknown"
  - closing 상태:
    - 감사/확인/마무리 발화이면 "end_call"
    - 불명확하면 "unknown"

주의:
- JSON 객체만 출력하세요.
- markdown 코드블록을 사용하지 마세요.
- 모르는 값은 null로 두세요.
- user_action은 반드시 위 목록 중 하나로 작성하세요.
"""


def _normalize_study_room_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_STUDY_ROOM_STRUCTURED_RESULT)
    result = DEFAULT_STUDY_ROOM_STRUCTURED_RESULT.copy()

    if parsed.get("intent") != "reservation":
        raise ValueError("intent must be reservation")

    for key in [
        "date",
        "start_time",
        "duration",
        "party_size",
        "user_name",
        "selected_time",
    ]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=STUDY_ROOM_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in STUDY_ROOM_FIELD_NAMES},
        user_action=result["user_action"],
        contract=STUDY_ROOM_ACTION_FIELD_CONTRACT,
    )
    validate_alternative_time_selection(
        conversation_state=conversation_state,
        alternative_states=STANDARD_ALTERNATIVE_SELECTION_STATES,
        user_action=result["user_action"],
        selected_time=result["selected_time"],
        alternative_times=alternative_times,
    )

    return result
