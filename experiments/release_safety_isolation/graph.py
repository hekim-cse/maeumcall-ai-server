"""Development-only A/S safety routing graph with the native state contract.

Only the reviewed collecting state is experimental. All other states use the
legacy extraction node. No model error is relabeled as a valid decision.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from langgraph.graph import END, START, StateGraph

from core.observability import add_observed_node
from experiments.release_safety_isolation.classifier import parse_classification
from llm.errors import AIResponseValidationError, AIServiceError
from services.flow.common.state_contract import DetailedGraphContract
from services.flow.service_workflow.nodes import (
    build_decide_node,
    build_extract_node,
    build_replies_node,
    build_response_node,
)
from services.flow.service_workflow.safety import has_explicit_safety_issue
from services.flow.service_workflow.state import ServiceWorkflowState
from services.flow.service_workflow.structured import _validate_analysis
from services.flow.support.contracts import SERVICE_REQUEST_SPEC, SUPPORT_SERVICE_REQUEST_CONTRACT

Classifier = Callable[[str, list[dict[str, str]], dict[str, str | None]], Mapping[str, Any]]
OrdinaryAnalyzer = Callable[..., dict[str, Any]]
Recorder = Callable[[dict[str, Any]], None]
_ADVISORIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "other_actual": (
        "말씀하신 다른 기기의 위험과 접수 중인 제품의 상태는 구분해서 확인하겠습니다. "
        "위험이 발생한 다른 기기의 사용이나 충전을 멈추고, 연기나 화재 위험이 있으면 "
        "안전한 거리로 이동하여 긴급기관에 연락해 주세요. 위험이 난 기기는 접수 중인 제품과 다른 기기인가요?",
        ("네, 다른 기기입니다.", "아니요, 접수 중인 제품입니다.", "아직 확실하지 않습니다."),
    ),
    "hypothetical": (
        "아직 실제로 발생했다고 확인된 위험은 아닙니다. 실제로 연기, 타는 냄새, 이상 발열 등의 징후가 나타나면 "
        "사용과 충전을 멈추고, 연기나 화재 위험이 있으면 안전한 거리에서 긴급기관에 연락해 주세요. "
        "접수 중인 제품에서 현재 실제로 발생한 위험 징후가 있나요?",
        (
            "현재 실제 위험 징후는 없습니다.",
            "현재 위험 징후가 있습니다.",
            "안전 여부를 잘 모르겠습니다.",
        ),
    ),
    "uncertain": (
        "위험 징후의 출처와 현재 제품의 안전 상태를 확정하기 어렵습니다. "
        "안전이 확인될 때까지 의심되는 제품의 사용과 충전을 멈추고, 제품을 만지거나 분해하지 마세요. "
        "연기나 화재 위험이 있으면 안전한 거리로 이동하여 긴급기관에 연락해 주세요. "
        "안전하게 확인 가능한 범위에서 어느 제품에서 위험 징후가 나타났는지 알려주시겠어요?",
        (
            "접수 중인 제품에서 발생했습니다.",
            "다른 제품에서 발생했습니다.",
            "아직 확실하지 않습니다.",
        ),
    ),
}


class IsolationState(ServiceWorkflowState, total=False):
    # Ephemeral experiment field. Native compact_state does not expose this in
    # a response or accept it in a subsequent client request.
    isolation_advisory: str | None


def _require_decision(raw: Mapping[str, Any], message: str) -> str:
    if not isinstance(raw, Mapping):
        raise ValueError("invalid safety classifier object")
    # Revalidate the exact classifier contract so a different injected
    # completion/decoder cannot bypass the required source-evidence gate.
    return parse_classification(json.dumps(dict(raw), ensure_ascii=False), message)["decision"]


def build_isolated_contract(
    classify: Classifier,
    ordinary_analyzer: OrdinaryAnalyzer,
    record: Recorder,
) -> DetailedGraphContract:
    """Replace only the experimental A/S graph, retaining native validators.

    `record` receives a bounded trace, before returning or raising, so a regex
    fallback isn't credited as a successful classifier decision. The supplied
    ordinary analyzer has the native analyzer signature and is used only for
    valid `unmentioned` decisions in the reviewed collecting state.
    """
    spec = SERVICE_REQUEST_SPEC
    native_extract = build_extract_node(spec)
    native_decide = build_decide_node(spec)
    native_response = build_response_node(spec)
    native_replies = build_replies_node(spec)

    def emit(
        branch: str,
        *,
        decision: str | None = None,
        detector_error: str | None = None,
        ordinary_called: bool = False,
        legacy_guard_fallback: bool = False,
        classifier_called: bool = True,
    ) -> None:
        record(
            {
                "branch": branch,
                "decision": decision,
                "detector_error": detector_error,
                "ordinary_called": ordinary_called,
                "legacy_guard_fallback": legacy_guard_fallback,
                "classifier_called": classifier_called,
            }
        )

    def validated_delta(
        current_state: str,
        current_fields: dict[str, str | None],
        *,
        safety_value: str | None = None,
    ) -> dict[str, Any]:
        fields = dict.fromkeys(spec.field_keys)
        fields["safety_status"] = safety_value
        return _validate_analysis(
            spec,
            {
                "intent": spec.intent,
                "fields": fields,
                "user_action": "provide_details" if safety_value is not None else "unknown",
                "change_field": None,
            },
            conversation_state=current_state,
            current_fields=current_fields,
        )

    def update(
        state: IsolationState,
        fields: dict[str, str | None],
        *,
        action: str = "unknown",
        change_field: str | None = None,
        advisory: str | None = None,
    ) -> dict[str, Any]:
        return {
            "intent": spec.intent,
            "fields": fields,
            "user_action": action,
            "change_field": change_field,
            "last_ai_message": state.get("last_ai_message"),
            "history": state.get("history") or [],
            "recommended_replies": [],
            "should_end_call": False,
            "isolation_advisory": advisory,
        }

    def extract(state: IsolationState) -> dict[str, Any]:
        current_state = state.get("conversation_state") or "greeting"
        message = state.get("user_message") or ""
        if current_state != spec.collecting_state:
            # Do not invent multi-turn advisory/confirmation semantics beyond
            # the reviewed experiment. This uses the original extract node.
            regex_guard = current_state in {
                "greeting",
                spec.confirming_state,
                spec.ready_state,
            } and has_explicit_safety_issue(message)
            emit(
                "legacy_out_of_scope",
                ordinary_called=not regex_guard,
                classifier_called=False,
            )
            return native_extract(state)

        raw_fields = state.get("fields") or {}
        current_fields = {key: raw_fields.get(key) for key in spec.field_keys}
        history = [turn for turn in state.get("history", []) if turn.get("role") == "user"]
        try:
            decision = _require_decision(classify(message, history, current_fields.copy()), message)
        except (AIServiceError, TypeError, ValueError) as exc:
            if has_explicit_safety_issue(message):
                # Exact legacy high-risk fallback, not a validated experimental
                # decision. The existing guard can still be wrong (e.g. another
                # product); trace it as a detector error, never as success.
                emit(
                    "detector_error_legacy_guard",
                    detector_error=type(exc).__name__,
                    legacy_guard_fallback=True,
                )
                return native_extract(state)
            emit("detector_error", detector_error=type(exc).__name__)
            if isinstance(exc, AIServiceError):
                raise
            raise AIResponseValidationError("Safety classifier validation failed") from exc

        if decision == "current_actual":
            # Same intentional safety override as the native regex guard, even
            # if a previous turn incorrectly populated no_safety_issue.
            emit("current_protection", decision=decision)
            return update(state, current_fields | {"safety_status": "safety_issue"})

        if decision in {"unmentioned", "explicit_none"} and has_explicit_safety_issue(message):
            # A detector denying a positive legacy risk signal is disagreement,
            # not a sufficient reason to drop the legacy protection.
            emit("legacy_guard_conflict", decision=decision, legacy_guard_fallback=True)
            return native_extract(state)

        if decision in _ADVISORIES:
            # Preserve actual prior fields/unknown action; do not claim that the
            # hazard is in the current product or that general NLU succeeded.
            validated_delta(current_state, current_fields)
            emit("advisory_only", decision=decision)
            return update(state, current_fields, advisory=decision)

        if decision == "explicit_none":
            # Only collect a previously unset field. Never clear or replace an
            # earlier safety value on the strength of this candidate alone.
            collect = current_fields["safety_status"] is None
            native = validated_delta(
                current_state, current_fields, safety_value="no_safety_issue" if collect else None
            )
            updated = current_fields | {k: v for k, v in native["fields"].items() if v is not None}
            emit("explicit_none_only", decision=decision)
            return update(state, updated, action=native["user_action"])

        emit("ordinary", decision=decision, ordinary_called=True)
        # A detector that found no safety mention is not a declaration of safety.
        # Ordinary NLU may fill other fields, but may not seize safety ownership.
        analyzed = ordinary_analyzer(
            spec,
            conversation_state=current_state,
            current_fields=current_fields.copy(),
            user_message=message,
        )
        try:
            native = _validate_analysis(
                spec, analyzed, conversation_state=current_state, current_fields=current_fields
            )
            if (
                native["fields"]["safety_status"] is not None
                or native["change_field"] == "safety_status"
            ):
                raise ValueError("ordinary NLU cannot alter independently owned safety status")
        except (TypeError, ValueError) as exc:
            raise AIResponseValidationError("Ordinary NLU conflicts with safety contract") from exc
        updated = current_fields | {k: v for k, v in native["fields"].items() if v is not None}
        change = native["change_field"]
        if native["user_action"] == "change_detail" and change is not None:
            updated[change] = native["fields"][change]
        return update(state, updated, action=native["user_action"], change_field=change)

    def respond(state: IsolationState) -> dict[str, Any]:
        advisory = state.get("isolation_advisory")
        if advisory is not None and state.get("conversation_state") == spec.collecting_state:
            message, _ = _ADVISORIES[advisory]
            return {"ai_message": message, "last_ai_message": message}
        return native_response(state)

    def replies(state: IsolationState) -> dict[str, Any]:
        advisory = state.get("isolation_advisory")
        if advisory is not None and state.get("conversation_state") == spec.collecting_state:
            _, options = _ADVISORIES[advisory]
            return {"recommended_replies": list(options)}
        return native_replies(state)

    builder = StateGraph(IsolationState)
    add_observed_node(builder, spec.graph_name, "extract_info", extract)
    add_observed_node(builder, spec.graph_name, "decide_state", native_decide)
    add_observed_node(builder, spec.graph_name, "generate_response", respond)
    add_observed_node(builder, spec.graph_name, "attach_replies", replies)
    builder.add_edge(START, "extract_info")
    builder.add_edge("extract_info", "decide_state")
    builder.add_edge("decide_state", "generate_response")
    builder.add_edge("generate_response", "attach_replies")
    builder.add_edge("attach_replies", END)
    return replace(SUPPORT_SERVICE_REQUEST_CONTRACT, graph=builder.compile())
