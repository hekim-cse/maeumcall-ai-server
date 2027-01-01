from __future__ import annotations

from collections.abc import Callable
from typing import Any

from services.flow.service_workflow import (
    intake_recovery,
    intake_safety,
    safety_questions,
    structured,
)
from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH, ServiceWorkflowSpec
from services.flow.service_workflow.hazard_evidence import classify_hazard
from services.flow.service_workflow.safety import has_explicit_safety_issue
from services.flow.service_workflow.state import ServiceWorkflowState
from services.flow.service_workflow.structured import analyze_service_workflow_message

Node = Callable[[ServiceWorkflowState], dict[str, Any]]


def _intake_details(
    message: str, fields: dict[str, str | None], *, initial: bool
) -> dict[str, str] | None:
    if initial:
        details = intake_recovery.compact_report(message)
    else:
        if fields.get("safety_status") == "safety_issue":
            return None
        details = intake_safety.negated_report(
            message, fields.get("product_type")
        ) or intake_recovery.negative_with_preference(message)
    if not details or any(
        len(value) > MAX_WORKFLOW_FIELD_LENGTH or fields[key] not in (None, value)
        for key, value in details.items()
    ):
        return None
    return {key: value for key, value in details.items() if fields[key] is None} or None


def build_extract_node(spec: ServiceWorkflowSpec) -> Node:
    def extract(state: ServiceWorkflowState) -> dict[str, Any]:
        current_fields = _normalized_fields(spec, state.get("fields"))
        current_state = state.get("conversation_state") or "greeting"
        message = state.get("user_message") or ""
        initial = structured.is_initial_intake(spec, current_state, current_fields)
        followup = (
            spec.graph_name == "support_service_request" and current_state == spec.collecting_state
        )
        target = current_fields.get("product_type")
        hazard = None
        answer = None
        if spec.graph_name == "support_service_request" and current_state in {
            "greeting",
            spec.collecting_state,
            spec.confirming_state,
            spec.ready_state,
        }:
            previous = next(
                (
                    turn.get("text")
                    for turn in reversed(state.get("history") or [])
                    if turn.get("role") == "user"
                ),
                None,
            )
            hazard = classify_hazard(message, target, previous)
            if (
                followup or current_state in {spec.confirming_state, spec.ready_state}
            ) and not hazard:
                answer = intake_safety.source_answer(message, state.get("last_ai_message"))
                hazard = answer
        product = intake_safety.inquiry_product(message) if initial else None
        if initial and not product and not hazard and not has_explicit_safety_issue(message):
            product = intake_safety.repair_product(message)
        if product:
            analyzed = {
                "fields": {"product_type": product},
                "user_action": "provide_details",
                "change_field": None,
            }
        elif followup and (symptom := intake_safety.separate_smoke_symptom(message, target)):
            supply = current_fields["symptom"] is None and len(symptom) <= MAX_WORKFLOW_FIELD_LENGTH
            analyzed = {
                "fields": {"symptom": symptom} if supply else {},
                "user_action": "provide_details" if supply else "unknown",
                "change_field": None,
            }
        elif (
            current_state
            in {"greeting", spec.collecting_state, spec.confirming_state, spec.ready_state}
            and any(
                guard.field_key == "safety_status" and guard.value == "safety_issue"
                for guard in spec.guards
            )
            and (
                hazard == "direct"
                or (
                    has_explicit_safety_issue(message)
                    and not (
                        hazard == "other" and intake_safety.separate_smoke_question(message, target)
                    )
                )
                or (initial and intake_recovery.explicit_fire(message))
                or (followup and intake_safety.direct_hazard(message, target))
            )
        ):
            analyzed = {
                "fields": {"safety_status": "safety_issue"},
                "user_action": "unknown",
                "change_field": None,
            }
        elif (initial or followup) and (
            details := _intake_details(message, current_fields, initial=initial)
        ):
            analyzed = structured._validate_analysis(
                spec,
                {
                    "intent": spec.intent,
                    "fields": dict.fromkeys(spec.field_keys) | details,
                    "user_action": "provide_details",
                    "change_field": None,
                },
                conversation_state=current_state,
                current_fields=current_fields,
            )
        elif (
            (
                initial
                or followup
                or (
                    current_state in {spec.confirming_state, spec.ready_state}
                    and (answer or hazard in {"uncertain", "other", "hypothetical"})
                )
            )
            and hazard
            and (answer or intake_safety.standalone_context(message, hazard))
            and current_fields.get("safety_status") != "safety_issue"
        ):
            # Never invent an all-clear from a single denied sign or an ambiguous source.
            updates = {}
            if hazard == "negative" and current_fields["safety_status"] is None:
                updates["safety_status"] = "no_safety_issue"
            if hazard in {"other", "negative", "hypothetical"} and not current_fields["symptom"]:
                fault = intake_safety.routine_fault(message, target)
                if fault and len(fault) <= MAX_WORKFLOW_FIELD_LENGTH:
                    updates["symptom"] = fault
            analyzed = {
                "fields": updates,
                "user_action": "provide_details" if updates else "unknown",
                "change_field": None,
            }
        else:
            analyzed = analyze_service_workflow_message(
                spec,
                conversation_state=current_state,
                current_fields=current_fields,
                user_message=message,
            )
        next_fields = dict(current_fields)
        for key, value in analyzed["fields"].items():
            if value is not None:
                next_fields[key] = value

        change_field = analyzed["change_field"]
        if analyzed["user_action"] == "change_detail" and change_field is not None:
            if analyzed["fields"][change_field] is None:
                next_fields[change_field] = None

        return {
            "intent": spec.intent,
            "fields": next_fields,
            "hazard_context": hazard,
            "user_action": analyzed["user_action"],
            "change_field": change_field,
            "last_ai_message": state.get("last_ai_message"),
            "history": state.get("history") or [],
            "recommended_replies": [],
            "should_end_call": False,
        }

    return extract


def build_decide_node(spec: ServiceWorkflowSpec) -> Node:
    def decide(state: ServiceWorkflowState) -> dict[str, Any]:
        current_state = state.get("conversation_state") or "greeting"
        user_action = state.get("user_action") or "unknown"
        fields = _normalized_fields(spec, state.get("fields"))
        missing_fields = [key for key in spec.field_keys if not fields[key]]

        if user_action == "end_call":
            return {
                "conversation_state": "END",
                "missing_fields": missing_fields,
                "should_end_call": True,
            }
        if user_action == "cancel_workflow":
            return {
                "conversation_state": "cancelled",
                "workflow_status": "cancelled",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }
        if current_state == "cancelled":
            return _close_or_stay(
                user_action,
                "cancelled",
                missing_fields,
                workflow_status="cancelled",
            )
        if current_state == "closing":
            return {
                "conversation_state": "closing",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        current_guard = spec.guard_for_state(current_state)
        if current_guard is not None:
            if user_action == "go_closing":
                return {
                    "conversation_state": "closing",
                    "missing_fields": missing_fields,
                    "should_end_call": False,
                }
            if user_action == "change_detail":
                next_guard = spec.matching_guard(fields)
                if next_guard is not None:
                    return {
                        "conversation_state": next_guard.state,
                        "workflow_status": "blocked",
                        "missing_fields": missing_fields,
                        "should_end_call": False,
                    }
                next_state = spec.collecting_state if missing_fields else spec.confirming_state
                return {
                    "conversation_state": next_state,
                    "workflow_status": "in_progress",
                    "missing_fields": missing_fields,
                    "should_end_call": False,
                }
            return {
                "conversation_state": current_guard.state,
                "workflow_status": "blocked",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        matching_guard = spec.matching_guard(fields)
        if matching_guard is not None:
            return {
                "conversation_state": matching_guard.state,
                "workflow_status": "blocked",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        if user_action == "change_detail":
            next_state = spec.collecting_state if missing_fields else spec.confirming_state
            return {
                "conversation_state": next_state,
                "workflow_status": "in_progress",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        if current_state == spec.confirming_state:
            if user_action == "confirm_details" and not missing_fields:
                return {
                    "conversation_state": spec.ready_state,
                    "workflow_status": "ready",
                    "missing_fields": [],
                    "should_end_call": False,
                }
            return {
                "conversation_state": spec.confirming_state,
                "workflow_status": "in_progress",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        if current_state == spec.ready_state:
            if user_action == "complete_simulation":
                return {
                    "conversation_state": spec.completed_state,
                    "workflow_status": "completed",
                    "missing_fields": missing_fields,
                    "should_end_call": False,
                }
            return {
                "conversation_state": spec.ready_state,
                "workflow_status": "ready",
                "missing_fields": missing_fields,
                "should_end_call": False,
            }

        if current_state == spec.completed_state:
            return _close_or_stay(
                user_action,
                spec.completed_state,
                missing_fields,
                workflow_status="completed",
            )

        next_state = spec.collecting_state if missing_fields else spec.confirming_state
        return {
            "conversation_state": next_state,
            "workflow_status": "in_progress",
            "missing_fields": missing_fields,
            "should_end_call": False,
        }

    return decide


def _separate_warning(spec: ServiceWorkflowSpec, state: ServiceWorkflowState) -> bool:
    return (
        spec.graph_name == "support_service_request"
        and state.get("conversation_state") in (spec.collecting_state, spec.confirming_state)
        and intake_safety.separate_smoke_symptom(
            state.get("user_message") or "", (state.get("fields") or {}).get("product_type")
        )
        is not None
    )


def build_response_node(spec: ServiceWorkflowSpec) -> Node:
    def generate(state: ServiceWorkflowState) -> dict[str, Any]:
        conversation_state = state.get("conversation_state") or spec.collecting_state
        fields = _normalized_fields(spec, state.get("fields"))
        missing_fields = state.get("missing_fields") or []

        if conversation_state == spec.collecting_state and _separate_warning(spec, state):
            message = intake_safety.OTHER_WARNING + intake_safety.OTHER_QUESTION
        elif conversation_state == spec.collecting_state and (
            prompt := intake_safety.safety_prompt(state.get("hazard_context"))
        ):
            message = prompt
        elif conversation_state == spec.collecting_state:
            missing_key = missing_fields[0] if missing_fields else spec.field_keys[0]
            message = _field(spec, missing_key).question
        elif conversation_state == spec.confirming_state:
            summary = _field_summary(spec, fields)
            message = f"{spec.confirmation_prefix} {summary}. 맞습니까?"
            if _separate_warning(spec, state):
                message = intake_safety.OTHER_WARNING + "안전이 확보되면 확인해 주세요. " + message
            elif prompt := intake_safety.safety_prompt(state.get("hazard_context")):
                message = prompt
        elif conversation_state == spec.ready_state:
            message = intake_safety.safety_prompt(
                state.get("hazard_context")
            ) or spec.ready_message_for(fields)
        elif conversation_state == spec.completed_state:
            message = spec.simulation_completion_message_for(fields)
        elif conversation_state == "cancelled":
            message = spec.cancelled_message
        elif conversation_state == "closing":
            message = spec.closing_message
        elif conversation_state == "END":
            message = "네, 알겠습니다. 통화를 마치겠습니다."
        else:
            guard = spec.guard_for_state(conversation_state)
            if guard is None:
                raise ValueError(f"unsupported workflow state: {conversation_state}")
            message = guard.message
        # Keep the active workflow question last so its suggested replies still fit.
        if spec.graph_name == "support_service_request" and conversation_state in {
            spec.collecting_state,
            spec.confirming_state,
            spec.ready_state,
        }:
            query = state.get("user_message") or ""
            if state.get("hazard_context") == "hypothetical":
                message = f"{safety_questions.guidance(query)} {message}"
            elif state.get("hazard_context") == "other" and (
                advice := safety_questions.secondary_question(query)
            ):
                message = message.replace(
                    intake_safety.OTHER_QUESTION, f"{advice} {intake_safety.OTHER_QUESTION}"
                )
        return {"ai_message": message, "last_ai_message": message}

    return generate


def build_replies_node(spec: ServiceWorkflowSpec) -> Node:
    def attach(state: ServiceWorkflowState) -> dict[str, Any]:
        conversation_state = state.get("conversation_state") or spec.collecting_state
        missing_fields = state.get("missing_fields") or []
        if conversation_state == spec.collecting_state and _separate_warning(spec, state):
            replies = list(intake_safety.OTHER_REPLIES)
        elif conversation_state in {
            spec.collecting_state,
            spec.confirming_state,
            spec.ready_state,
        } and (intake_safety.safety_prompt(state.get("hazard_context"))):
            replies = list(
                intake_safety.OTHER_REPLIES
                if state.get("hazard_context") == "other"
                else intake_safety.SOURCE_REPLIES
            )
        elif conversation_state == spec.collecting_state:
            missing_key = missing_fields[0] if missing_fields else spec.field_keys[0]
            replies = list(_field(spec, missing_key).replies)
        elif conversation_state == spec.confirming_state:
            replies = ["네, 맞습니다.", "수정할 내용이 있습니다.", "진행을 취소하겠습니다."]
        elif conversation_state == spec.ready_state:
            replies = list(spec.ready_replies)
        elif conversation_state == spec.completed_state:
            replies = ["네, 결과를 확인했습니다.", "통화를 마칠게요."]
        elif conversation_state == "cancelled":
            replies = ["네, 통화를 마치겠습니다."]
        elif conversation_state == "closing":
            replies = ["네, 감사합니다."]
        else:
            guard = spec.guard_for_state(conversation_state)
            replies = list(guard.replies) if guard is not None else []
        return {"recommended_replies": replies}

    return attach


def _normalized_fields(
    spec: ServiceWorkflowSpec,
    raw_fields: dict[str, str | None] | None,
) -> dict[str, str | None]:
    source = raw_fields or {}
    return {key: source.get(key) for key in spec.field_keys}


def _field(spec: ServiceWorkflowSpec, key: str):
    return next(field for field in spec.fields if field.key == key)


def _field_summary(spec: ServiceWorkflowSpec, fields: dict[str, str | None]) -> str:
    return ", ".join(
        f"{field.label}: {field.display_value(fields[field.key])}" for field in spec.fields
    )


def _close_or_stay(
    user_action: str,
    current_state: str,
    missing_fields: list[str],
    *,
    workflow_status: str,
) -> dict[str, Any]:
    if user_action == "go_closing":
        return {
            "conversation_state": "closing",
            "missing_fields": missing_fields,
            "should_end_call": False,
        }
    return {
        "conversation_state": current_state,
        "workflow_status": workflow_status,
        "missing_fields": missing_fields,
        "should_end_call": False,
    }
