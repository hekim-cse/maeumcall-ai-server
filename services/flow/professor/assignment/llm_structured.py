from __future__ import annotations

import re
from typing import Any

from llm.huggingface_provider import complete_hf_json
from llm.output_recovery import ActionScope, complete_nullable_keys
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
    restrict_format_retries,
    validate_action_field_delta,
)

DEFAULT_ASSIGNMENT_STRUCTURED_RESULT: dict[str, Any] = {
    "intent": "assignment_inquiry",
    "course_name": None,
    "assignment_topic": None,
    "question": None,
    "user_name": None,
    "user_action": "unknown",
}
PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE, PROFESSOR_ASSIGNMENT_USER_ACTIONS = (
    build_state_action_contract(
        {
            "greeting": frozenset({"provide_assignment_info", "unknown"}),
            "collecting_assignment_info": frozenset({"provide_assignment_info", "unknown"}),
            "answering_assignment_question": frozenset({"ask_follow_up", "go_closing", "unknown"}),
            "closing": frozenset({"end_call", "unknown"}),
        }
    )
)
PROFESSOR_ASSIGNMENT_FIELD_NAMES = frozenset(
    {"course_name", "assignment_topic", "question", "user_name"}
)
PROFESSOR_ASSIGNMENT_ACTION_FIELD_CONTRACT = build_action_field_contract(
    field_names=PROFESSOR_ASSIGNMENT_FIELD_NAMES,
    user_actions=PROFESSOR_ASSIGNMENT_USER_ACTIONS,
    rules={action: ActionFieldRule() for action in PROFESSOR_ASSIGNMENT_USER_ACTIONS}
    | {
        "provide_assignment_info": ActionFieldRule(
            allowed_fields=PROFESSOR_ASSIGNMENT_FIELD_NAMES,
            require_any=True,
        ),
        "ask_follow_up": ActionFieldRule(
            allowed_fields=frozenset({"assignment_topic", "question"}),
            require_any=True,
        ),
    },
)


_RESOLVED = re.compile(
    r"(?:궁금한\s*점|의문)(?:은|이)\s*(?:다|모두)?\s*(?:풀렸습니다|해결됐어요|해결됐습니다)"
    r"[.!]?\s*(?:답변\s*)?(?:감사합니다|고맙습니다)[.!]?"
)


@restrict_format_retries()
def analyze_professor_assignment_user_message(
    conversation_state: str,
    user_message: str,
) -> dict[str, Any]:
    """
    교수님 과제 문의 사용자 발화를 LLM structured output으로 분석한다.

    분석 대상:
    - course_name: 수업명 또는 과목명
    - assignment_topic: 과제 주제 또는 유형
    - question: 사용자의 과제 관련 질문
    - user_name: 학생 이름
    - user_action: 현재 상태에서 사용자의 행동 의도
    """
    prompt = build_professor_assignment_analysis_prompt(
        conversation_state=conversation_state,
        user_message=user_message,
    )

    def validate(parsed):
        action = parsed.get("user_action")
        if (
            action == "go_closing"
            and action in PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE.get(conversation_state, ())
            and _RESOLVED.fullmatch(user_message.strip())
            and set(parsed) < set(DEFAULT_ASSIGNMENT_STRUCTURED_RESULT)
        ):
            scope = ActionScope(
                {action: PROFESSOR_ASSIGNMENT_ACTION_FIELD_CONTRACT[action]}, frozenset()
            )
            fields = {k: v for k, v in parsed.items() if k in PROFESSOR_ASSIGNMENT_FIELD_NAMES}
            parsed = parsed | scope.restore(action, fields, PROFESSOR_ASSIGNMENT_FIELD_NAMES)
        return _normalize_assignment_analysis_result(
            complete_nullable_keys(
                parsed,
                expected=DEFAULT_ASSIGNMENT_STRUCTURED_RESULT,
                nullable=PROFESSOR_ASSIGNMENT_FIELD_NAMES if action == "unknown" else (),
            ),
            conversation_state=conversation_state,
        )

    return complete_validated_json(
        [
            {
                "role": "system",
                "content": (
                    "너는 전화 시뮬레이션 서버의 대화 상태 분석기이다. "
                    "반드시 JSON 객체만 출력한다. 설명 문장, markdown, 코드블록은 출력하지 않는다."
                    + render_scope_contract(
                        purpose="수업 과제의 내용, 제출 또는 수행 방법을 문의하는 것",
                        supported="현재 수업 과제의 요구사항·수행·제출 방법 문의",
                        outside="과제와 무관한 학과 행사·수업 운영 문의",
                    )
                ),
            },
            {"role": "user", "content": prompt},
        ],
        completion=complete_hf_json,
        validator=validate,
        operation="professor_assignment_extraction",
    )


def build_professor_assignment_analysis_prompt(
    conversation_state: str,
    user_message: str,
) -> str:
    allowed_actions = allowed_actions_json_for_state(
        conversation_state,
        PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE,
    )
    action_field_rules = action_field_rules_json_for_state(
        conversation_state,
        allowed_by_state=PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE,
        contract=PROFESSOR_ASSIGNMENT_ACTION_FIELD_CONTRACT,
    )
    return f"""
다음은 교수님께 과제 관련 문의를 하는 전화 시뮬레이션입니다.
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
  "intent": "assignment_inquiry",
  "course_name": string 또는 null,
  "assignment_topic": string 또는 null,
  "question": string 또는 null,
  "user_name": string 또는 null,
  "user_action": string
}}

필드 기준:
- course_name: 과제를 부여한 수업명 또는 과목명. 예: 자료구조, 알고리즘
- assignment_topic: 과제 제출 형식, 제출 기한, 보고서, 발표, 팀플 등 문의 대상
- question: 사용자가 실제로 궁금해하는 질문 내용
- user_name: 학생 이름. 이름이 없으면 null
- user_action:
  - collecting_assignment_info 상태 또는 greeting 상태:
    - 과제 문의 정보를 말하면 "provide_assignment_info"
    - 불명확하면 "unknown"
  - answering_assignment_question 상태:
    - 추가 질문을 원하면 "ask_follow_up"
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


def _normalize_assignment_analysis_result(
    parsed: dict[str, Any],
    *,
    conversation_state: str,
) -> dict[str, Any]:
    require_exact_keys(parsed, DEFAULT_ASSIGNMENT_STRUCTURED_RESULT)
    result = DEFAULT_ASSIGNMENT_STRUCTURED_RESULT.copy()

    if parsed.get("intent") != "assignment_inquiry":
        raise ValueError("intent must be assignment_inquiry")

    for key in ["course_name", "assignment_topic", "question", "user_name"]:
        result[key] = optional_string(parsed, key)

    result["user_action"] = allowed_string_for_state(
        parsed,
        "user_action",
        conversation_state=conversation_state,
        allowed_by_state=PROFESSOR_ASSIGNMENT_ACTIONS_BY_STATE,
    )

    validate_action_field_delta(
        {key: result[key] for key in PROFESSOR_ASSIGNMENT_FIELD_NAMES},
        user_action=result["user_action"],
        contract=PROFESSOR_ASSIGNMENT_ACTION_FIELD_CONTRACT,
    )

    return result
