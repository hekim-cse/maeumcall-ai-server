from __future__ import annotations

from llm.structured_output import apply_action_field_delta
from services.flow.reservation.common.collection_evidence import ground_collection
from services.flow.reservation.common.confirmation import explicit_confirmation
from services.flow.reservation.hospital.availability import resolve_hospital_availability
from services.flow.reservation.hospital.llm_structured import (
    DEFAULT_HOSPITAL_STRUCTURED_RESULT,
    HOSPITAL_CHANGE_TARGETS,
    _normalize_hospital_analysis_result,
    analyze_hospital_reservation_user_message,
)
from services.flow.reservation.hospital.policy import clear_reservation_lookup_fields
from services.flow.reservation.hospital.replies import get_recommended_replies
from services.flow.reservation.hospital.state import HospitalReservationState


def extract_info_node(state: HospitalReservationState) -> dict:
    """
    사용자 발화를 structured output으로 분석해 병원 예약 정보를 추출한다.

    새로 분석된 값만 갱신하고, 비어 있는 값은 기존 state 값을 유지한다.
    """
    user_message = state.get("user_message", "") or ""
    current_state = state.get("conversation_state") or "greeting"

    analysis = explicit_confirmation(
        state,
        schema=DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        validator=_normalize_hospital_analysis_result,
        lookup_action="confirm_reservation_info",
        accept_action="confirm_available_time",
    ) or analyze_hospital_reservation_user_message(
        current_state,
        user_message,
        alternative_times=state.get("alternative_times") or [],
    )

    current_fields = {
        "department": state.get("department"),
        "date": state.get("date"),
        "time": state.get("time"),
        "user_name": state.get("user_name"),
        "selected_time": state.get("selected_time"),
    }
    grounded = ground_collection(
        analysis, message=user_message, state=current_state, current=current_fields
    )
    if grounded is not analysis:
        analysis = _normalize_hospital_analysis_result(
            grounded,
            conversation_state=current_state,
            alternative_times=state.get("alternative_times") or [],
        )
    next_fields = apply_action_field_delta(
        current_fields,
        {key: analysis.get(key) for key in current_fields},
        source_message=user_message,
        user_action=analysis["user_action"],
        change_targets=HOSPITAL_CHANGE_TARGETS,
    )

    return {
        "intent": analysis.get("intent") or state.get("intent"),
        **next_fields,
        "last_ai_message": state.get("last_ai_message"),
        "user_action": analysis.get("user_action") or "unknown",
        "history": state.get("history") or [],
        "availability_status": state.get("availability_status"),
        "availability_reason": state.get("availability_reason"),
        "available_time": state.get("available_time"),
        "alternative_times": state.get("alternative_times") or [],
        "availability_message_hint": state.get("availability_message_hint"),
        "reservation_confirmed": state.get("reservation_confirmed"),
    }


def parse_user_action_node(state: HospitalReservationState) -> dict:
    """
    structured 분석 단계에서 이미 user_action을 만들었으므로
    이 노드는 검증을 마친 값을 상태 전이에 그대로 전달한다.

    대안 시간을 고른 발화는 structured output 단계에서 반드시
    select_alternative_time 계약을 통과해야 하며 여기서 행동을 추론하지 않는다.
    """
    user_action = state.get("user_action") or "unknown"
    selected_time = state.get("selected_time")

    return {
        "user_action": user_action,
        "selected_time": selected_time,
    }


def decide_next_state_node(state: HospitalReservationState) -> dict:
    """
    현재까지 수집된 정보를 기준으로 다음 conversation_state를 결정한다.
    """
    current_state = state.get("conversation_state") or "greeting"
    user_action = state.get("user_action") or "unknown"

    if current_state == "closing":
        if user_action != "end_call":
            return {
                "conversation_state": "closing",
                "should_end_call": False,
            }
        return {
            "conversation_state": "END",
            "should_end_call": True,
        }

    if current_state == "confirming_info":
        if user_action == "confirm_reservation_info":
            collection_state = _hospital_collection_state(state)
            return {
                "conversation_state": (
                    "reservation_lookup"
                    if collection_state == "confirming_info"
                    else collection_state
                ),
                "should_end_call": False,
            }

        if user_action == "change_department":
            return {
                "conversation_state": _hospital_collection_state(state),
                "should_end_call": False,
                **clear_reservation_lookup_fields(),
            }

        if user_action == "change_date":
            return {
                "conversation_state": _hospital_collection_state(state),
                "time": state.get("time") if state.get("date") else None,
                "should_end_call": False,
                **clear_reservation_lookup_fields(),
            }

        if user_action == "change_time":
            return {
                "conversation_state": _hospital_collection_state(state),
                "should_end_call": False,
                **clear_reservation_lookup_fields(),
            }

        if user_action == "change_user_name":
            return {
                "conversation_state": _hospital_collection_state(state),
                "user_name": state.get("user_name"),
                "should_end_call": False,
            }

        return {
            "conversation_state": "confirming_info",
            "should_end_call": False,
        }

    intent = state.get("intent")
    department = state.get("department")
    date = state.get("date")
    time = state.get("time")
    user_name = state.get("user_name")

    if current_state in ["greeting", "asking_purpose"]:
        if intent == "reservation":
            if not department:
                return {
                    "conversation_state": "asking_department",
                    "should_end_call": False,
                }
            if not date:
                return {
                    "conversation_state": "asking_date",
                    "should_end_call": False,
                }
            if not time:
                return {
                    "conversation_state": "asking_time",
                    "should_end_call": False,
                }
            if not user_name:
                return {
                    "conversation_state": "asking_user_name",
                    "should_end_call": False,
                }
            return {
                "conversation_state": "confirming_info",
                "should_end_call": False,
            }

        return {
            "conversation_state": "asking_purpose",
            "should_end_call": False,
        }

    if current_state == "asking_department":
        if department:
            if not date:
                return {
                    "conversation_state": "asking_date",
                    "should_end_call": False,
                }
            if not time:
                return {
                    "conversation_state": "asking_time",
                    "should_end_call": False,
                }
            if not user_name:
                return {
                    "conversation_state": "asking_user_name",
                    "should_end_call": False,
                }
            return {
                "conversation_state": "confirming_info",
                "should_end_call": False,
            }

        return {
            "conversation_state": "asking_department",
            "should_end_call": False,
        }

    if current_state == "asking_date":
        if date:
            if not time:
                return {
                    "conversation_state": "asking_time",
                    "should_end_call": False,
                }
            if not user_name:
                return {
                    "conversation_state": "asking_user_name",
                    "should_end_call": False,
                }
            return {
                "conversation_state": "confirming_info",
                "should_end_call": False,
            }

        return {
            "conversation_state": "asking_date",
            "should_end_call": False,
        }

    if current_state == "asking_time":
        if time:
            if not user_name:
                return {
                    "conversation_state": "asking_user_name",
                    "should_end_call": False,
                }
            return {
                "conversation_state": "confirming_info",
                "should_end_call": False,
            }

        return {
            "conversation_state": "asking_time",
            "should_end_call": False,
        }

    if current_state == "asking_user_name":
        if user_name:
            return {
                "conversation_state": "confirming_info",
                "should_end_call": False,
            }
        return {
            "conversation_state": "asking_user_name",
            "should_end_call": False,
        }

    if current_state == "checking_availability":
        # Older clients may still resume this previously exposed waiting state.
        # New confirmations proceed directly to the internal lookup in one turn.
        collection_state = _hospital_collection_state(state)
        if collection_state != "confirming_info":
            return {"conversation_state": collection_state, "should_end_call": False}
        return {
            "conversation_state": (
                "reservation_lookup"
                if user_action == "lookup_availability"
                else "checking_availability"
            ),
            "should_end_call": False,
        }

    if current_state == "reservation_available":
        if user_action == "confirm_available_time":
            return {
                "conversation_state": "reservation_confirmed",
                "reservation_confirmed": True,
                "selected_time": state.get("available_time") or state.get("selected_time"),
                "should_end_call": False,
            }

        if user_action == "ask_other_time":
            return {
                "conversation_state": "suggest_alternative",
                "should_end_call": False,
            }

        return {
            "conversation_state": "reservation_available",
            "should_end_call": False,
        }

    if current_state == "reservation_unavailable":
        if user_action == "change_date":
            return {
                "conversation_state": _hospital_collection_state(state),
                "time": state.get("time") if state.get("date") else None,
                "should_end_call": False,
                **clear_reservation_lookup_fields(),
            }

        if user_action == "select_alternative_time":
            selected_time = state.get("selected_time")
            alternative_times = state.get("alternative_times") or []

            if selected_time in alternative_times:
                return {
                    "conversation_state": "reservation_confirmed",
                    "reservation_confirmed": True,
                    "selected_time": selected_time,
                    "should_end_call": False,
                }

            raise RuntimeError("validated alternative selection is missing from server options")

        if user_action == "ask_other_time":
            return {
                "conversation_state": "suggest_alternative",
                "should_end_call": False,
            }

        return {
            "conversation_state": "reservation_unavailable",
            "should_end_call": False,
        }

    if current_state == "suggest_alternative":
        if user_action == "select_alternative_time":
            selected_time = state.get("selected_time")
            alternative_times = state.get("alternative_times") or []

            if selected_time in alternative_times:
                return {
                    "conversation_state": "reservation_confirmed",
                    "reservation_confirmed": True,
                    "selected_time": selected_time,
                    "should_end_call": False,
                }

            raise RuntimeError("validated alternative selection is missing from server options")

        if user_action == "change_date":
            return {
                "conversation_state": _hospital_collection_state(state),
                "time": state.get("time") if state.get("date") else None,
                "should_end_call": False,
                **clear_reservation_lookup_fields(),
            }

        if user_action == "ask_other_time":
            return {
                "conversation_state": "suggest_alternative",
                "should_end_call": False,
            }

        return {
            "conversation_state": "suggest_alternative",
            "should_end_call": False,
        }

    if current_state == "reservation_confirmed":
        if user_action != "go_closing":
            return {
                "conversation_state": "reservation_confirmed",
                "should_end_call": False,
            }
        return {
            "conversation_state": "closing",
            "should_end_call": False,
        }

    return {
        "conversation_state": current_state,
        "should_end_call": False,
    }


def _hospital_collection_state(state: HospitalReservationState) -> str:
    if not state.get("department"):
        return "asking_department"
    if not state.get("date"):
        return "asking_date"
    if not state.get("time"):
        return "asking_time"
    if not state.get("user_name"):
        return "asking_user_name"
    return "confirming_info"


def attach_recommended_replies_node(state: HospitalReservationState) -> dict:
    conversation_state = state.get("conversation_state") or "asking_purpose"
    replies = get_recommended_replies(conversation_state)

    return {"recommended_replies": replies}


def check_availability_node(state: HospitalReservationState) -> dict:
    """
    내부 reservation_lookup 상태에서 통화 훈련 시나리오 결과를 결정한다.
    """
    result = resolve_hospital_availability(state)

    if result["availability_status"] == "available":
        next_state = "reservation_available"
    elif result["availability_status"] == "unavailable":
        next_state = "reservation_unavailable"
    else:
        raise ValueError(f"unsupported availability status: {result['availability_status']}")

    return {
        **result,
        "selected_time": None,
        "conversation_state": next_state,
        "should_end_call": False,
    }
