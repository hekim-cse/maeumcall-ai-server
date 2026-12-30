from __future__ import annotations

from typing import Any

from llm.huggingface_provider import complete_hf_json
from llm.output_recovery import complete_nullable_keys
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

DEFAULT_APPOINTMENT_STRUCTURED_RESULT: dict[str, Any] = {
    "intent": "appointment_booking",
    "appointment_purpose": None,
    "date": None,
    "time": None,
    "user_name": None,
    "user_action": "unknown",
}
PROFESSOR_APPOINTMENT_ACTIONS_BY_STATE, PROFESSOR_APPOINTMENT_USER_ACTIONS = (
    build_state_action_contract(
        {
            "greeting": frozenset({"provide_appointment_info", "unknown"}),
            "collecting_appointment_info": frozenset({"provide_appointment_info", "unknown"}),
            "confirming_info": frozenset(
                {
                    "confirm_info",
                    "change_purpose",
                    "change_date",
                    "change_time",
                    "change_user_name",
                    "unknown",
                }
            ),
            "appointment_confirmed": frozenset({"go_closing", "unknown"}),
            "closing": frozenset({"end_call", "unknown"}),
        }
    )
)
PROFESSOR_APPOINTMENT_FIELD_NAMES = frozenset({"appointment_purpose", "date", "time", "user_name"})
PROFESSOR_APPOINTMENT_CHANGE_TARGETS = {
    "change_purpose": "appointment_purpose",
    "change_date": "date",
    "change_time": "time",
    "change_user_name": "user_name",
}
PROFESSOR_APPOINTMENT_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=PROFESSOR_APPOINTMENT_FIELD_NAMES,
    user_actions=PROFESSOR_APPOINTMENT_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in PROFESSOR_APPOINTMENT_USER_ACTIONS}
    | {
        "provide_appointment_info": ActionFieldRule(
            allowed_fields=PROFESSOR_APPOINTMENT_FIELD_NAMES,
            require_any=True,
        ),
        **{
            action: ActionFieldRule(allowed_fields=frozenset({field_name}))
            for action, field_name in PROFESSOR_APPOINTMENT_CHANGE_TARGETS.items()
        },
    },
)


def analyze_professor_appointment_user_message(
    conversation_state: str,
    user_message: str,
) -> dict[str, Any]:
    """
    교수님 면담 예약 사용자 발화를 LLM structured output으로 분석한다.

    분석 대상:
    - appointment_purpose: 면담 목적
    - date: 희망 날짜
    - time: 희망 시간
    - user_name: 학생 이름
    - user_action: 현재 상태에서 사용자의 행동 의도
    """
    prompt = build_professor_appointment_analysis_prompt(
        conversation_state=conversation_state,
        user_message=user_message,
    )

    return complete_validated_json(
        [
            {
                "role": "system",
                "content": (
                    "너는 전화 시뮬레이션 서버의 대화 상태 분석기이다. "
                    "반드시 JSON 객체만 출력한다. 설명 문장, markdown, 코드블록은 출력하지 않는다."
                    + render_scope_contract(
                        purpose="교수님과의 면담 일정을 예약하는 것",
                        supported=(
                            "교수님 면담 예약을 시작하거나 진행 중 목적·날짜·시간·이름 중 "
                            "일부를 제공·변경하고, 희망 일정을 제시하며 면담 가능 시간을 묻는 요청"
                        ),
                        outside="면담 약속 없이 연구·수업 정보를 확인하는 요청",
                    )
                ),
            },
            {"role": "user", "content": prompt},
        ],
        completion=complete_hf_json,
        validator=lambda parsed: _normalize_appointment_analysis_result(
            complete_nullable_keys(
                parsed,
                expected=DEFAULT_APPOINTMENT_STRUCTURED_RESULT,
                nullable=PROFESSOR_APPOINTMENT_FIELD_NAMES
                if parsed.get("user_action") == "unknown"
                else (),
            ),
            conversation_state=conversation_state,
        ),
        operation="professor_appointment_extraction",
    )


def build_professor_appointment_analysis_prompt(
    conversation_state: str,
    user_message: str,
) -> str:
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        PROFESSOR_APPOINTMENT_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=PROFESSOR_APPOINTMENT_ACTIONS_BY_STATE,
        contract=PROFESSOR_APPOINTMENT_ACTION_FIELD_CONTRACT,
    )
    return f"""
다음은 학생이 교수님께 면담 예약을 요청하는 전화 시뮬레이션입니다.
사용자 발화를 분석해서 JSON 객체만 반환하세요.

현재 conversation_state:
{conversation_state}
현재 상태에서 허용된 user_action:
{allowed_actions}
현재 상태의 행동별 이번 턴 필드 계약:
{action_field_rules}

사용자 발화:
{user_message}

반환 JSON schema:
{{
  "intent": "appointment_booking",
  "appointment_purpose": string 또는 null,
  "date": string 또는 null,
  "time": string 또는 null,
  "user_name": string 또는 null,
  "user_action": string
}}

필드 기준:
- appointment_purpose: 사용자가 말한 면담 목적을 그대로 보존. 예시에 맞추려고 일반적인 목적이나 다른 주제로 바꾸지 않음
- date: 희망 날짜. 예: 오늘, 내일, 이번 주 수요일, 다음 주 월요일
- time: 희망 시간. 예: 오후 3시, 오전 10시
- user_name: 사용자가 명시적으로 말한 학생 이름만 기록. 이름이 없으면 null이며 '학생 이름' 같은 자리표시자를 만들지 않음
- user_action:
  - collecting_appointment_info 상태 또는 greeting 상태:
    - 면담 예약 정보를 말하면 "provide_appointment_info"
    - 불명확하면 "unknown"
  - confirming_info 상태:
    - 수집된 정보가 맞다고 확인하면 "confirm_info"
    - 면담 목적을 바꾸려 하면 "change_purpose"
    - 날짜를 바꾸려 하면 "change_date"
    - 시간을 바꾸려 하면 "change_time"
    - 이름을 바꾸려 하면 "change_user_name"
    - 불명확하면 "unknown"
  - appointment_confirmed 상태:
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


def _normalize_appointment_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_APPOINTMENT_STRUCTURED_RESULT)
    result = DEFAULT_APPOINTMENT_STRUCTURED_RESULT.copy()

    if parsed.get("intent") != "appointment_booking":
        raise ValueError("intent must be appointment_booking")

    for key in ["appointment_purpose", "date", "time", "user_name"]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=PROFESSOR_APPOINTMENT_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in PROFESSOR_APPOINTMENT_FIELD_NAMES},
        user_action=result["user_action"],
        contract=PROFESSOR_APPOINTMENT_ACTION_FIELD_CONTRACT,
    )

    return result
