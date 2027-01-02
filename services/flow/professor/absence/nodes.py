from __future__ import annotations

from llm.structured_output import apply_action_field_delta
from services.flow.professor.absence.generation import (
    generate_professor_absence_ai_message,
)
from services.flow.professor.absence.llm_structured import (
    DEFAULT_ABSENCE_STRUCTURED_RESULT,
    PROFESSOR_ABSENCE_CHANGE_TARGETS,
    _normalize_absence_analysis_result,
    analyze_professor_absence_user_message,
)
from services.flow.professor.absence.policy import (
    get_missing_professor_absence_fields,
)
from services.flow.professor.absence.replies import (
    get_professor_absence_recommended_replies,
)
from services.flow.professor.absence.state import ProfessorAbsenceState
from services.flow.professor.common.evidence import explicit_followup, ground_introduction


def extract_professor_absence_info_node(state: ProfessorAbsenceState) -> dict:
    """
    사용자 발화를 LLM structured output으로 분석하여 결석 사유 전달 정보를 추출한다.
    """
    user_message = state.get("user_message", "") or ""
    conversation_state = state.get("conversation_state") or "greeting"

    analyzed = explicit_followup(
        state, DEFAULT_ABSENCE_STRUCTURED_RESULT, _normalize_absence_analysis_result
    ) or analyze_professor_absence_user_message(
        conversation_state=conversation_state,
        user_message=user_message,
    )
    current_fields = {
        "class_name": state.get("class_name"),
        "absence_date": state.get("absence_date"),
        "absence_reason": state.get("absence_reason"),
        "user_name": state.get("user_name"),
    }
    if (
        conversation_state == "greeting"
        and not any(current_fields.values())
        and analyzed.get("user_action") == "provide_absence_info"
    ):
        analyzed = _normalize_absence_analysis_result(
            ground_introduction(user_message, analyzed), conversation_state=conversation_state
        )
    next_fields = apply_action_field_delta(
        current_fields,
        {key: analyzed.get(key) for key in current_fields},
        source_message=user_message,
        user_action=analyzed["user_action"],
        change_targets=PROFESSOR_ABSENCE_CHANGE_TARGETS,
    )

    return {
        "intent": analyzed.get("intent") or state.get("intent") or "absence_notice",
        "professor_name": state.get("professor_name") or "교수님",
        **next_fields,
        "user_action": analyzed.get("user_action") or "unknown",
        "last_ai_message": state.get("last_ai_message"),
        "history": state.get("history") or [],
        "recommended_replies": state.get("recommended_replies") or [],
        "should_end_call": state.get("should_end_call", False),
    }


def decide_professor_absence_state_node(state: ProfessorAbsenceState) -> dict:
    """
    교수님 결석 사유 전달 상태를 결정한다.
    """
    current_state = state.get("conversation_state") or "greeting"
    user_action = state.get("user_action") or "unknown"

    if current_state == "confirming_absence_info":
        if user_action == "confirm_info":
            return {
                "user_action": user_action,
                "conversation_state": "absence_noted",
                "should_end_call": False,
            }

        if user_action == "change_absence_date":
            return _transition_after_absence_change(
                state,
                {
                    "user_action": user_action,
                    "absence_date": state.get("absence_date"),
                    "should_end_call": False,
                },
            )

        if user_action == "change_class_name":
            return _transition_after_absence_change(
                state,
                {
                    "user_action": user_action,
                    "class_name": state.get("class_name"),
                    "should_end_call": False,
                },
            )

        if user_action == "change_absence_reason":
            return _transition_after_absence_change(
                state,
                {
                    "user_action": user_action,
                    "absence_reason": state.get("absence_reason"),
                    "should_end_call": False,
                },
            )

        if user_action == "change_user_name":
            return _transition_after_absence_change(
                state,
                {
                    "user_action": user_action,
                    "user_name": state.get("user_name"),
                    "should_end_call": False,
                },
            )

        return {
            "user_action": user_action,
            "conversation_state": "confirming_absence_info",
        }

    if current_state == "absence_noted":
        if user_action == "go_closing":
            return {
                "user_action": user_action,
                "conversation_state": "closing",
                "should_end_call": False,
            }

        return {
            "user_action": user_action,
            "conversation_state": "absence_noted",
        }

    if current_state == "closing":
        if user_action == "end_call":
            return {
                "user_action": user_action,
                "conversation_state": "END",
                "should_end_call": True,
            }

        return {
            "user_action": user_action,
            "conversation_state": "closing",
        }

    missing_fields = get_missing_professor_absence_fields(state)

    if missing_fields:
        return {
            "user_action": user_action,
            "missing_fields": missing_fields,
            "conversation_state": "collecting_absence_info",
        }

    return {
        "user_action": user_action,
        "missing_fields": [],
        "conversation_state": "confirming_absence_info",
    }


def generate_professor_absence_response_node(state: ProfessorAbsenceState) -> dict:
    """
    교수님 결석 사유 전달 응답 생성 노드이다.

    검증된 상태를 교수님 결석 안내 응답 정책으로 표현한다.
    """
    ai_message = generate_professor_absence_ai_message(state)

    return {
        "ai_message": ai_message,
        "last_ai_message": ai_message,
    }


def attach_professor_absence_recommended_replies_node(
    state: ProfessorAbsenceState,
) -> dict:
    """
    현재 상태에 맞는 추천 답변을 붙인다.
    """
    conversation_state = state.get("conversation_state") or "collecting_absence_info"

    return {
        "recommended_replies": get_professor_absence_recommended_replies(conversation_state),
    }


def _transition_after_absence_change(
    state: ProfessorAbsenceState,
    extra: dict,
) -> dict:
    missing_fields = get_missing_professor_absence_fields(state)
    return {
        **extra,
        "missing_fields": missing_fields,
        "conversation_state": (
            "collecting_absence_info" if missing_fields else "confirming_absence_info"
        ),
    }
