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

DEFAULT_RESTAURANT_STRUCTURED_RESULT = {
    "intent": "reservation",
    "date": None,
    "time": None,
    "party_size": None,
    "user_name": None,
    "user_action": "unknown",
    "selected_time": None,
}
RESTAURANT_ACTIONS_BY_STATE, RESTAURANT_USER_ACTIONS = build_state_action_contract(
    {
        "greeting": frozenset({"continue_collecting", "unknown"}),
        "collecting_reservation_info": frozenset({"continue_collecting", "unknown"}),
        "confirming_info": frozenset(
            {
                "confirm",
                "change_date",
                "change_time",
                "change_party_size",
                "change_user_name",
                "change_info",
                "unknown",
            }
        ),
        "reservation_available": frozenset({"confirm_reservation", "ask_other_time", "unknown"}),
        "reservation_unavailable": frozenset(
            {"select_alternative_time", "change_date", "ask_other_time", "unknown"}
        ),
        "reservation_confirmed": frozenset({"go_closing", "unknown"}),
        "closing": frozenset({"end_call", "unknown"}),
    }
)
RESTAURANT_FIELD_NAMES = frozenset({"date", "time", "party_size", "user_name", "selected_time"})
RESTAURANT_CHANGE_TARGETS = {
    "change_date": "date",
    "change_time": "time",
    "change_party_size": "party_size",
    "change_user_name": "user_name",
}
RESTAURANT_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=RESTAURANT_FIELD_NAMES,
    user_actions=RESTAURANT_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in RESTAURANT_USER_ACTIONS}
    | {
        "continue_collecting": ActionFieldRule(
            allowed_fields=RESTAURANT_FIELD_NAMES - {"selected_time"}
        ),
        **{
            action: ActionFieldRule(allowed_fields=frozenset({field_name}))
            for action, field_name in RESTAURANT_CHANGE_TARGETS.items()
        },
        "select_alternative_time": ActionFieldRule(
            allowed_fields=frozenset({"selected_time"}),
            required_fields=frozenset({"selected_time"}),
        ),
    },
)


def analyze_restaurant_reservation_user_message(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    """
    식당 예약 사용자 발화를 structured output으로 분석한다.
    """
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        RESTAURANT_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=RESTAURANT_ACTIONS_BY_STATE,
        contract=RESTAURANT_ACTION_FIELD_CONTRACT,
    )
    available_alternatives = json.dumps(alternative_times or [], ensure_ascii=False)
    prompt = f"""
너는 식당 예약 전화 시뮬레이션 서버의 대화 분석기이다.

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

아래 JSON 형식으로만 응답해라.
설명 문장, markdown, 코드블록은 출력하지 마라.

{{
  "intent": "reservation",
  "date": string 또는 null,
  "time": string 또는 null,
  "party_size": string 또는 null,
  "user_name": string 또는 null,
  "user_action": string,
  "selected_time": string 또는 null
}}

필드 설명:
- date: 예약 날짜. 예: "오늘", "내일", "모레", "이번 주말", "6월 10일"
- time: 예약 시간. 예: "오후 7시", "저녁 8시", "19시"
- party_size: 예약 인원. 예: "2명", "4명"
- user_name: 예약자 이름
- selected_time: 예약 불가 상태에서 사용자가 선택한 대안 시간
- user_action은 아래 중 하나만 사용한다.

가능한 user_action:
- continue_collecting
- confirm
- change_date
- change_time
- change_party_size
- change_user_name
- change_info: 확인 중 기존 예약 정보를 모두 버리고 처음부터 다시 입력하겠다고 명시한 경우
- confirm_reservation
- ask_other_time
- select_alternative_time
- go_closing
- end_call
- unknown

상태별 판단 기준:
- collecting_reservation_info 또는 greeting: 예약 정보를 말하면 continue_collecting
- confirming_info: 정보가 맞다고 하면 confirm, 날짜/시간/인원/이름 변경 요청이면 해당 change 액션,
  전체 정보를 처음부터 다시 입력하겠다고 명시하면 change_info, 변경 항목이나 전체 재입력 의도가
  불명확하면 unknown
- reservation_available: 예약 진행/확정이면 confirm_reservation, 다른 시간 요청이면 ask_other_time
- reservation_unavailable: 제안 시간 선택이면 select_alternative_time, 다른 날짜면 change_date,
  다른 시간대를 요청하면 ask_other_time, selected_time에는 선택한 시간을 넣는다
- reservation_confirmed: 감사/확인/마무리 응답이면 go_closing
- closing: 더 할 말 없거나 감사 인사면 end_call
"""

    return complete_validated_json(
        [
            {
                "role": "system",
                "content": "너는 사용자 발화를 JSON으로만 분석하는 분류기이다. "
                + render_scope_contract(
                    purpose="식당 좌석을 예약하는 것",
                    supported=(
                        "좌석 예약을 시작하거나 진행 중 날짜·시간·인원 등 "
                        "일부 조건을 제공·변경하고 가능한 예약 시간을 묻는 요청"
                    ),
                    outside="예약 없이 메뉴·재료·배달 정보만 문의하는 요청",
                ),
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        completion=complete_hf_json,
        validator=lambda parsed: _normalize_restaurant_analysis_result(
            parsed,
            conversation_state=conversation_state,
            alternative_times=eligible_alternatives(user_message, alternative_times),
        ),
        operation="restaurant_extraction",
    )


def _normalize_restaurant_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_RESTAURANT_STRUCTURED_RESULT)
    result = DEFAULT_RESTAURANT_STRUCTURED_RESULT.copy()

    if parsed.get("intent") != "reservation":
        raise ValueError("intent must be reservation")

    for key in ["date", "time", "party_size", "user_name", "selected_time"]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=RESTAURANT_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in RESTAURANT_FIELD_NAMES},
        user_action=result["user_action"],
        contract=RESTAURANT_ACTION_FIELD_CONTRACT,
    )
    validate_alternative_time_selection(
        conversation_state=conversation_state,
        alternative_states=STANDARD_ALTERNATIVE_SELECTION_STATES,
        user_action=result["user_action"],
        selected_time=result["selected_time"],
        alternative_times=alternative_times,
    )

    return result
