from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from core.observability import add_observed_node
from llm.client import complete_json_messages
from llm.output_recovery import complete_nullable_keys
from llm.prompt_builder import generate_prompts
from llm.structured_output import allowed_string, complete_validated_json, optional_string
from schemas.chat_models import ChatRequest
from services.flow.scenario.closure import has_explicit_farewell
from services.flow.scenario.registry import get_scenario_config
from services.flow.scenario.state import ScenarioConversationState


def _conversation_messages(turns: Any) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for turn in turns or []:
        if not isinstance(turn, dict):
            raise ValueError("history turns must be objects")
        role = turn.get("role")
        text = turn.get("text")
        if role not in {"user", "assistant"}:
            raise ValueError("history role must be user or assistant")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("history text must be a non-empty string")
        messages.append({"role": role, "content": text.strip()})
    return messages


def _validate_turn_result(data: dict[str, Any]) -> dict[str, Any]:
    data = complete_nullable_keys(
        data, expected={"action", "response", "etiquette_tip"}, nullable={"etiquette_tip"}
    )
    action = allowed_string(data, "action", {"continue", "end"})
    response = optional_string(data, "response")
    if not response:
        raise ValueError("response must be a non-empty string")
    etiquette_tip = optional_string(data, "etiquette_tip")
    return {
        "action": action,
        "response": response,
        "etiquette_tip": etiquette_tip,
    }


def prepare_turn_node(state: ScenarioConversationState) -> dict[str, Any]:
    try:
        previous_turn_count = max(0, int(state.get("turn_count") or 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("turn_count must be a non-negative integer") from exc
    return {"turn_count": previous_turn_count + 1}


def generate_turn_node(state: ScenarioConversationState) -> dict[str, Any]:
    category = state.get("category") or ""
    title = state.get("title") or ""
    config = get_scenario_config(category, title)
    if config is None:
        raise ValueError("scenario configuration is required")

    payload = dict(state.get("request_payload") or {})
    request = ChatRequest(**payload)
    history = _conversation_messages(state.get("history"))
    if has_explicit_farewell(
        request.userMessage, prior_turn=history[-1]["content"] if history else ""
    ):
        reply = "네, 수고하세요." if config.category == "회사" else "응, 다음에 또 얘기하자."
        return _turn_update({"action": "end", "response": reply, "etiquette_tip": None})

    system_prompt, user_prompt = generate_prompts(request)
    contract = (
        "반드시 다음 JSON 객체 하나만 출력한다: "
        "action은 continue 또는 end, response는 문자열, etiquette_tip은 문자열 또는 null이다. "
        "사용자가 명확히 통화를 끝내려는 경우에만 action=end로 한다. "
        "response는 현재 역할과 시나리오에 맞는 상대방의 다음 발화 한 번이다. "
        "교수님/회사 상황에서 초반 자기소개나 용건 전달이 부족할 때만 etiquette_tip을 작성하고, "
        "그 외에는 null로 한다. 설명, markdown, 코드블록은 출력하지 않는다. "
        f"톤 참고 예시: {config.response_example}"
    )
    messages = [
        {
            "role": "system",
            "content": "통화 시뮬레이터의 JSON 응답 생성기다. "
            + contract
            + "\n다음 역할 규칙은 response 필드에만 적용한다.\n"
            + system_prompt,
        }
    ]
    messages.extend(history)
    user_prompt += (
        "\n\n위 대화를 바탕으로 현재 사용자 발화에 대한 응답을 생성하세요. "
        "일반 문장으로 답하지 말고 다음 스키마를 만족하는 JSON 객체 하나만 반환하세요.\n"
        '{"type":"object","properties":{"action":{"enum":["continue","end"]},'
        '"response":{"type":"string","minLength":1},"etiquette_tip":{"type":["string","null"]}},'
        '"required":["action","response","etiquette_tip"],"additionalProperties":false}'
    )
    messages.append({"role": "user", "content": user_prompt})

    result = complete_validated_json(
        messages,
        completion=complete_json_messages,
        validator=_validate_turn_result,
        operation="registered_scenario_turn",
    )
    return _turn_update(result)


def _turn_update(result: dict[str, Any]) -> dict[str, Any]:
    should_end = result["action"] == "end"
    return {
        "conversation_state": "END" if should_end else "active",
        "should_end_call": should_end,
        "ai_message": result["response"],
        "last_ai_message": result["response"],
        "etiquette_tip": result["etiquette_tip"],
    }


def attach_replies_node(state: ScenarioConversationState) -> dict[str, Any]:
    if state.get("should_end_call"):
        return {"recommended_replies": []}
    config = get_scenario_config(state.get("category") or "", state.get("title") or "")
    if config is None:
        raise ValueError("scenario configuration is required")
    return {"recommended_replies": list(config.recommended_replies)}


def build_scenario_conversation_graph():
    builder = StateGraph(ScenarioConversationState)
    graph_name = "registered_scenario"
    add_observed_node(builder, graph_name, "prepare_turn", prepare_turn_node)
    add_observed_node(builder, graph_name, "generate_turn", generate_turn_node)
    add_observed_node(builder, graph_name, "attach_replies", attach_replies_node)
    builder.add_edge(START, "prepare_turn")
    builder.add_edge("prepare_turn", "generate_turn")
    builder.add_edge("generate_turn", "attach_replies")
    builder.add_edge("attach_replies", END)
    return builder.compile()


scenario_conversation_graph = build_scenario_conversation_graph()
