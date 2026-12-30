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

DEFAULT_HAIR_SALON_STRUCTURED_RESULT: dict[str, Any] = {
    "intent": "reservation",
    "date": None,
    "time": None,
    "service_type": None,
    "designer": None,
    "user_name": None,
    "user_action": "unknown",
    "selected_time": None,
}
HAIR_SALON_ACTIONS_BY_STATE, HAIR_SALON_USER_ACTIONS = build_state_action_contract(
    {
        "greeting": frozenset({"continue_collecting", "unknown"}),
        "collecting_reservation_info": frozenset({"continue_collecting", "unknown"}),
        "confirming_info": frozenset(
            {
                "confirm",
                "change_date",
                "change_time",
                "change_service_type",
                "change_designer",
                "change_user_name",
                "change_info",
                "unknown",
            }
        ),
        "reservation_available": frozenset(
            {"confirm_reservation", "ask_other_time", "change_date", "unknown"}
        ),
        "reservation_unavailable": frozenset(
            {"select_alternative_time", "change_date", "ask_other_time", "unknown"}
        ),
        "reservation_confirmed": frozenset({"go_closing", "unknown"}),
        "closing": frozenset({"end_call", "unknown"}),
    }
)
HAIR_SALON_FIELD_NAMES = frozenset(
    {"date", "time", "service_type", "designer", "user_name", "selected_time"}
)
HAIR_SALON_CHANGE_TARGETS = {
    "change_date": "date",
    "change_time": "time",
    "change_service_type": "service_type",
    "change_designer": "designer",
    "change_user_name": "user_name",
}
HAIR_SALON_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=HAIR_SALON_FIELD_NAMES,
    user_actions=HAIR_SALON_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in HAIR_SALON_USER_ACTIONS}
    | {
        "continue_collecting": ActionFieldRule(
            allowed_fields=HAIR_SALON_FIELD_NAMES - {"selected_time"}
        ),
        **{
            action: ActionFieldRule(allowed_fields=frozenset({field_name}))
            for action, field_name in HAIR_SALON_CHANGE_TARGETS.items()
        },
        "select_alternative_time": ActionFieldRule(
            allowed_fields=frozenset({"selected_time"}),
            required_fields=frozenset({"selected_time"}),
        ),
    },
)


def analyze_hair_salon_reservation_user_message(
    conversation_state: str,
    user_message: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    """
    미용실 예약 사용자 발화를 structured output으로 분석한다.

    검증된 JSON 계약만 상태 전이에 사용한다.
    """
    prompt = build_hair_salon_structured_prompt(
        conversation_state,
        user_message,
        alternative_times=alternative_times,
    )

    return complete_validated_json(
        [
            {
                "role": "system",
                "content": (
                    "너는 미용실 예약 통화 시뮬레이션 서버의 정보 추출기이다. "
                    "반드시 JSON 객체만 반환한다. 설명 문장, markdown, 코드블록은 출력하지 않는다."
                    + render_scope_contract(
                        purpose="미용실 시술 예약을 진행하는 것",
                        supported=(
                            "시술 예약을 시작하거나 진행 중 시술·날짜·시간·담당자 등 "
                            "일부 조건을 제공·변경하고 가능한 예약 시간을 묻는 요청"
                        ),
                        outside="예약 없이 시술 조언이나 제품 정보만 묻는 요청",
                    )
                ),
            },
            {"role": "user", "content": prompt},
        ],
        completion=complete_hf_json,
        validator=lambda parsed: _normalize_hair_salon_analysis_result(
            parsed,
            conversation_state=conversation_state,
            alternative_times=eligible_alternatives(user_message, alternative_times),
        ),
        operation="hair_salon_extraction",
    )


def build_hair_salon_structured_prompt(
    conversation_state: str,
    user_message: str,
    *,
    alternative_times: list[str] | None = None,
) -> str:
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        HAIR_SALON_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=HAIR_SALON_ACTIONS_BY_STATE,
        contract=HAIR_SALON_ACTION_FIELD_CONTRACT,
    )
    available_alternatives = json.dumps(alternative_times or [], ensure_ascii=False)
    return f"""
현재 대화 상태: {conversation_state}
현재 상태에서 허용된 user_action: {allowed_actions}
현재 상태의 행동별 이번 턴 필드 계약: {action_field_rules}
서버가 제시한 대체 시간: {available_alternatives}
사용자 발화: {user_message}

사용자 발화에서 미용실 예약에 필요한 정보를 JSON으로 추출해라.

반환 JSON schema:
{{
  "intent": "reservation",
  "date": string | null,
  "time": string | null,
  "service_type": string | null,
  "designer": string | null,
  "user_name": string | null,
  "user_action": string,
  "selected_time": string | null
}}

필드 설명:
- date: 예약 날짜. 예: "오늘", "내일", "모레", "이번 주말", "6월 10일"
- time: 예약 희망 시간. 예: "오후 2시", "저녁 6시", "가장 빠른 시간"
- service_type: 시술 종류. 예: "커트", "펌", "염색", "다운펌", "볼륨매직", "클리닉"
- designer: 디자이너 이름 또는 "가능한 디자이너"
  - 사용자가 "아무나", "상관없어요", "가능한 선생님"처럼 말하면 "가능한 디자이너"로 반환한다.
- user_name: 예약자 이름
- selected_time: 예약 불가 상태에서 사용자가 고른 대안 시간. 예: "오후 3시"

user_action 허용값:
- continue_collecting: 예약 정보를 추가로 제공하는 경우
- confirm: 확인 상태에서 예약 정보가 맞다고 하는 경우
- change_date: 날짜를 바꾸려는 경우
- change_time: 시간을 바꾸려는 경우
- change_service_type: 시술 종류를 바꾸려는 경우
- change_designer: 디자이너를 바꾸려는 경우
- change_user_name: 예약자 이름을 바꾸려는 경우
- change_info: 기존 예약 정보를 모두 버리고 처음부터 다시 입력하겠다고 명시한 경우
- confirm_reservation: 예약 가능 안내 후 예약 확정을 요청하는 경우
- ask_other_time: 다른 시간대를 요청하는 경우
- select_alternative_time: 예약 불가 안내 후 제안된 대안 시간을 선택하는 경우
- go_closing: 예약 완료 후 감사/확인 인사를 하는 경우
- end_call: 마무리 상태에서 통화를 종료해도 되는 경우
- unknown: 판단 불가

상태별 판단 기준:
- confirming_info에서 "네, 맞습니다"는 confirm
- confirming_info에서 "시간 바꿀게요"는 change_time
- confirming_info에서 "시술 변경할게요"는 change_service_type
- confirming_info에서 "디자이너 바꿀게요"는 change_designer
- confirming_info에서 "예약 정보를 전부 처음부터 다시 말할게요"처럼 전체 재입력을 명시하면 change_info
- confirming_info에서 변경 항목이나 전체 재입력 의도가 불명확하면 unknown
- reservation_available에서 "네, 예약해주세요"는 confirm_reservation
- reservation_available에서 "다른 시간 가능할까요"는 ask_other_time
- reservation_unavailable에서 "오후 3시로 할게요"는 select_alternative_time, selected_time은 "오후 3시"
- reservation_unavailable에서 다른 날짜를 원하면 change_date, 다른 시간대를 원하면 ask_other_time
- reservation_confirmed에서 "네, 감사합니다"는 go_closing
- closing에서 "네, 감사합니다"는 end_call

주의:
- 값이 없으면 null로 반환한다.
- user_action은 반드시 허용값 중 하나만 사용한다.
- JSON 객체만 반환한다.
"""


def _normalize_hair_salon_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
    alternative_times: list[str] | None = None,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_HAIR_SALON_STRUCTURED_RESULT)
    result = DEFAULT_HAIR_SALON_STRUCTURED_RESULT.copy()

    if parsed.get("intent") != "reservation":
        raise ValueError("intent must be reservation")

    for key in [
        "date",
        "time",
        "service_type",
        "designer",
        "user_name",
        "selected_time",
    ]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=HAIR_SALON_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in HAIR_SALON_FIELD_NAMES},
        user_action=result["user_action"],
        contract=HAIR_SALON_ACTION_FIELD_CONTRACT,
    )
    validate_alternative_time_selection(
        conversation_state=conversation_state,
        alternative_states=STANDARD_ALTERNATIVE_SELECTION_STATES,
        user_action=result["user_action"],
        selected_time=result["selected_time"],
        alternative_times=alternative_times,
    )

    return result
