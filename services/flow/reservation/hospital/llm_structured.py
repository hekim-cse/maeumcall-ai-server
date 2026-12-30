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
    HOSPITAL_ALTERNATIVE_SELECTION_STATES,
    validate_alternative_time_selection,
)

DEFAULT_HOSPITAL_STRUCTURED_RESULT: dict[str, Any] = {
    "intent": None,
    "department": None,
    "date": None,
    "time": None,
    "user_name": None,
    "user_action": "unknown",
    "selected_time": None,
}
HOSPITAL_ACTIONS_BY_STATE, HOSPITAL_USER_ACTIONS = build_state_action_contract(
    {
        "greeting": frozenset({"continue_collecting", "unknown"}),
        "asking_purpose": frozenset({"continue_collecting", "unknown"}),
        "asking_department": frozenset({"continue_collecting", "unknown"}),
        "asking_date": frozenset({"continue_collecting", "unknown"}),
        "asking_time": frozenset({"continue_collecting", "unknown"}),
        "asking_user_name": frozenset({"continue_collecting", "unknown"}),
        "confirming_info": frozenset(
            {
                "confirm_reservation_info",
                "change_department",
                "change_date",
                "change_time",
                "change_user_name",
                "unknown",
            }
        ),
        "checking_availability": frozenset({"lookup_availability", "unknown"}),
        "reservation_available": frozenset({"confirm_available_time", "ask_other_time", "unknown"}),
        "reservation_unavailable": frozenset(
            {"change_date", "ask_other_time", "select_alternative_time", "unknown"}
        ),
        "suggest_alternative": frozenset(
            {"change_date", "ask_other_time", "select_alternative_time", "unknown"}
        ),
        "reservation_confirmed": frozenset({"go_closing", "unknown"}),
        "closing": frozenset({"end_call", "unknown"}),
    }
)
HOSPITAL_FIELD_NAMES = frozenset({"department", "date", "time", "user_name", "selected_time"})
HOSPITAL_CHANGE_TARGETS = {
    "change_department": "department",
    "change_date": "date",
    "change_time": "time",
    "change_user_name": "user_name",
}
HOSPITAL_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=HOSPITAL_FIELD_NAMES,
    user_actions=HOSPITAL_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in HOSPITAL_USER_ACTIONS}
    | {
        "continue_collecting": ActionFieldRule(
            allowed_fields=HOSPITAL_FIELD_NAMES - {"selected_time"}
        ),
        **{
            action: ActionFieldRule(allowed_fields=frozenset({field_name}))
            for action, field_name in HOSPITAL_CHANGE_TARGETS.items()
        },
        "select_alternative_time": ActionFieldRule(
            allowed_fields=frozenset({"selected_time"}),
            required_fields=frozenset({"selected_time"}),
        ),
    },
)


def analyze_hospital_reservation_user_message(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    """
    병원 예약 사용자 발화를 structured output(JSON)으로 분석한다.

    분석 대상:
    - intent: reservation 또는 None
    - department: 진료과
    - date: 예약 날짜
    - time: 예약 시간
    - user_name: 예약자 이름
    - user_action: 현재 상태에서 사용자의 행동
    - selected_time: 대안 시간 선택값
    """
    messages = [
        {
            "role": "system",
            "content": (
                _build_system_prompt()
                + render_scope_contract(
                    purpose="병원 진료 예약을 진행하는 것",
                    supported=(
                        "진료 예약을 시작하거나 진행 중 진료과·날짜·시간 등 "
                        "일부 조건을 제공·변경하고 가능한 진료 시간을 묻는 요청"
                    ),
                    outside="예약 없이 증상에 관한 의학적 판단만 묻는 요청",
                )
            ),
        },
        {
            "role": "user",
            "content": _build_user_prompt(
                conversation_state,
                user_message,
                alternative_times,
            ),
        },
    ]

    return complete_validated_json(
        messages,
        completion=complete_hf_json,
        validator=lambda parsed: _normalize_hospital_analysis_result(
            parsed,
            conversation_state=conversation_state,
            alternative_times=eligible_alternatives(user_message, alternative_times),
        ),
        operation="hospital_extraction",
    )


def _build_system_prompt() -> str:
    return """
너는 병원 예약 전화 상황의 사용자 발화를 분석하는 JSON parser이다.

반드시 JSON 객체 하나만 출력한다.
markdown, 설명, 코드블록, 따옴표 밖 문장은 출력하지 않는다.

출력 형식:
{
  "intent": "reservation" | null,
  "department": string | null,
  "date": string | null,
  "time": string | null,
  "user_name": string | null,
  "user_action": string,
  "selected_time": string | null
}

필드 규칙:
- intent는 병원 진료 예약 의도가 있으면 "reservation", 아니면 null이다.
- department는 내과, 피부과, 정형외과, 이비인후과 같은 진료과이다.
- date는 오늘, 내일, 모레, 다음 주 월요일, 6월 10일 같은 예약 날짜이다.
- time은 오전, 오후, 오전 10시, 오후 3시 같은 시간 표현이다.
- user_name은 예약자 이름이며 발화에 없으면 null이다.
- selected_time은 사용자가 available_alternative_times 중 하나를 고른 경우에만
  해당 목록의 시간 문자열을 그대로 채운다.
- 알 수 없는 값은 null로 둔다.

conversation_state별 user_action 규칙:

1) confirming_info
- 예약 정보가 맞다고 확인하면 "confirm_reservation_info"
- 진료과를 바꾸려 하면 "change_department"
- 날짜를 바꾸려 하면 "change_date"
- 시간을 바꾸려 하면 "change_time"
- 예약자 이름을 바꾸려 하면 "change_user_name"
- 알 수 없으면 "unknown"

2) checking_availability
- 예약 가능 여부 확인을 기다리거나 진행하면 "lookup_availability"
- 알 수 없으면 "unknown"

3) reservation_available
- 안내된 가능 시간으로 예약하겠다고 하면 "confirm_available_time"
- 다른 시간/다른 시간대를 물으면 "ask_other_time"
- 알 수 없으면 "unknown"

4) reservation_unavailable
- 다른 날짜를 원하면 "change_date"
- 다른 시간이나 가능한 시간을 물으면 "ask_other_time"
- 특정 대안 시간을 고르면 "select_alternative_time"
- 알 수 없으면 "unknown"

5) suggest_alternative
- 특정 대안 시간을 고르면 "select_alternative_time"
- 다른 날짜를 원하면 "change_date"
- 다른 시간을 더 물으면 "ask_other_time"
- 알 수 없으면 "unknown"

6) reservation_confirmed
- 감사 인사나 마무리 응답이면 "go_closing"
- 알 수 없으면 "unknown"

7) closing
- 감사 인사나 더 이상 문의가 없다는 응답이면 "end_call"
- 알 수 없으면 "unknown"

그 외 상태:
- 예약 정보를 말하는 중이면 "unknown" 또는 "continue_collecting"
""".strip()


def _build_user_prompt(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None,
) -> str:
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        HOSPITAL_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=HOSPITAL_ACTIONS_BY_STATE,
        contract=HOSPITAL_ACTION_FIELD_CONTRACT,
    )
    available_alternatives = json.dumps(alternative_times or [], ensure_ascii=False)
    return f"""
conversation_state: {conversation_state}
allowed_user_actions: {allowed_actions}
action_field_rules: {action_field_rules}
available_alternative_times: {available_alternatives}
user_message: {user_message}

위 발화를 JSON으로 분석해라.
""".strip()


def _normalize_hospital_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
    alternative_times: list[str] | None,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_HOSPITAL_STRUCTURED_RESULT)
    if "intent" not in parsed:
        raise ValueError("intent is required")
    intent = parsed.get("intent")
    if intent not in {"reservation", None}:
        raise ValueError("intent must be reservation or null")

    result = DEFAULT_HOSPITAL_STRUCTURED_RESULT.copy()
    result["intent"] = intent

    for key in ["department", "date", "time", "user_name", "selected_time"]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=HOSPITAL_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in HOSPITAL_FIELD_NAMES},
        user_action=result["user_action"],
        contract=HOSPITAL_ACTION_FIELD_CONTRACT,
    )

    selected_time = result["selected_time"]
    validate_alternative_time_selection(
        conversation_state=conversation_state,
        alternative_states=HOSPITAL_ALTERNATIVE_SELECTION_STATES,
        user_action=result["user_action"],
        selected_time=selected_time,
        alternative_times=alternative_times,
    )

    return result
