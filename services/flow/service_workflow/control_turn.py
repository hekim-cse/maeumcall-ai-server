"""State-gated, whole-utterance commands shared by service workflows."""

import re

from services.flow.service_workflow.contracts import ServiceWorkflowSpec

_ACK = r"(?:(?:네|예|좋아요)[,.!]?\s*)?"
_CONFIRM = re.compile(
    _ACK + r"(?:(?:정리해|안내해|말씀해)\s*주신\s*)?(?:내용|정보)(?:이|은|가)?\s*"
    r"(?:맞습니다|맞아요|정확합니다|정확해요)"
)
_PROCEED = re.compile(
    _ACK + r"(?:모의\s*(?:처리|접수)|시뮬레이션)(?:를|을)?\s*"
    r"(?:진행해\s*주세요|진행해\s*주십시오|진행할게요|시작해\s*주세요)"
)
_FINISH = re.compile(
    _ACK + r"(?:(?:확인했습니다|알겠습니다|감사합니다)[.!]?\s*)?(?:이제\s*)?"
    r"(?:(?:상담|문의)(?:을|를)?\s*)?(?:마치겠습니다|마칠게요|여기까지 할게요)"
    r"(?:[.!]?\s*(?:감사합니다|고맙습니다))?"
)
_HANGUP = re.compile(
    _ACK + r"(?:(?:안녕히\s*계세요|감사합니다)[.!]?\s*)?(?:이만\s*)?"
    r"통화(?:를)?\s*(?:종료하겠습니다|종료할게요|끊을게요|끊겠습니다)"
)


_RESOLUTION_CONFIRM = re.compile(
    _ACK
    + r"(?:문제|주문|접수)\s*내용과\s*(환불|재배달)\s*요청이\s*(?:맞습니다|맞아요|정확합니다|정확해요)"
)
_RESOLUTION_RUN = re.compile(
    _ACK + r"(?:연습용|모의)\s*(환불|재배달)\s*요청을\s*진행해\s*(?:주세요|주십시오)"
)
_RECEIVED = re.compile(
    _ACK
    + r"(?:알겠습니다[.!]?\s*)?안내\s*잘\s*받았습니다[.!]?\s*(?:감사해요|감사합니다|고맙습니다)"
)
_END = re.compile(
    r"(?:그럼\s*)?(?:저는\s*)?(?:이제\s*)?통화를\s*마(?:칠게요|치겠습니다)[.!]?\s*안녕히\s*계세요"
)


_SUMMARY = re.compile(
    _ACK + r"(?:지금까지\s*)?(?:말씀드린\s*)?(?P<subject>배달\s*지연\s*문의\s*내용|증상과\s*조치)"
    r"(?:이|가)\s*(?:맞아요|맞습니다|정확합니다)"
)
_SIMULATION = re.compile(
    r"(?:그럼\s*)?모의\s*(?P<task>문의|진단)(?:를|을)?\s*(?:진행|시작)해\s*"
    r"(?:주시겠어요[?？]?|주세요|주십시오)"
)
_THANKS = re.compile(
    _ACK + r"(?:연습\s*내용|점검\s*방법|안내)\s*잘\s*들었습니다[.!]?\s*(?:감사합니다|고맙습니다)"
)
_DISCONNECT = re.compile(
    r"(?:(?:그럼|여기까지\s*하고)\s*)?(?:(?:지금|이만)\s*)?(?:전화|통화)를?\s*"
    r"(?:마무리하겠습니다|끊을게요|마치겠습니다)(?:[.!]?\s*안녕히\s*계세요)?"
)


def explicit_control(
    spec: ServiceWorkflowSpec,
    state: str,
    message: str,
    *,
    resolution: str | None = None,
    next_action: str | None = None,
) -> str | None:
    text = message.strip().rstrip(".!。")
    if spec.intent in {"delivery_delay_inquiry", "network_call_issue"}:
        network = spec.intent == "network_call_issue"
        if summary := _SUMMARY.fullmatch(text):
            same_task = summary["subject"].startswith("증상") == network
            return "confirm_details" if same_task and state == spec.confirming_state else "unknown"
        if request := _SIMULATION.fullmatch(text):
            same_task = request["task"] == ("진단" if network else "문의")
            if (
                state == spec.ready_state
                and same_task
                and (not network or next_action == "guided_diagnosis")
            ):
                return "complete_simulation"
            return "unknown"
    if spec.graph_name == "delivery_refund_redelivery":
        for pattern, stage, action in (
            (_RESOLUTION_CONFIRM, spec.confirming_state, "confirm_details"),
            (_RESOLUTION_RUN, spec.ready_state, "complete_simulation"),
        ):
            if match := pattern.fullmatch(text):
                expected = {"환불": "refund", "재배달": "redelivery"}[match[1]]
                return action if state == stage and resolution == expected else "unknown"
    for pattern, stage, action in (
        (_THANKS, spec.completed_state, "go_closing"),
        (_DISCONNECT, "closing", "end_call"),
        (_RECEIVED, spec.completed_state, "go_closing"),
        (_END, "closing", "end_call"),
        (_CONFIRM, spec.confirming_state, "confirm_details"),
        (_PROCEED, spec.ready_state, "complete_simulation"),
        (_FINISH, spec.completed_state, "go_closing"),
        (_HANGUP, "closing", "end_call"),
    ):
        if pattern.fullmatch(text):
            if state == stage:
                return action
            # Never infer missing fields or skip a confirmation on an early command.
            if state in {spec.collecting_state, spec.confirming_state, spec.ready_state}:
                return "unknown"
    return None
