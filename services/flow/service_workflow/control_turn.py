"""State-gated, whole-utterance commands shared by service workflows."""

import re
from collections.abc import Mapping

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


# Each named summary and simulation request belongs to a single workflow.
_NAMED_COMMANDS = {
    "delivery_delay_inquiry": (r"배달\s*지연\s*문의\s*내용", r"문의"),
    "network_call_issue": (r"증상과\s*조치", r"진단"),
    "plan_contract_consultation": (r"약정\s*상담\s*내용", r"조회\s*절차"),
}
_SUMMARY = {
    key: re.compile(
        _ACK + rf"(?:지금까지\s*)?(?:(?:말씀드린|정리하신)\s*)?{subject}"
        r"(?:이|가)\s*(?:맞아요|맞습니다|정확합니다)"
    )
    for key, (subject, _) in _NAMED_COMMANDS.items()
}
_SIMULATION = {
    key: re.compile(
        rf"(?:그럼\s*)?(?:모의|가상으로)\s*{task}(?:를|을)?\s*(?:진행|시작)해\s*"
        r"(?:주시겠어요[?？]?|주세요|주십시오)"
    )
    for key, (_, task) in _NAMED_COMMANDS.items()
}
_THANKS = re.compile(
    _ACK
    + r"(?:(?:연습\s*내용|점검\s*방법|안내)\s*잘\s*들었습니다|(?:일정|요금)\s*확인\s*방법\s*이해했습니다)"
    r"[.!]?\s*(?:감사합니다|고맙습니다)"
)
_DISCONNECT = re.compile(
    r"(?:(?:그럼|여기까지\s*하고)\s*)?(?:(?:지금|이만)\s*)?(?:전화|통화)를?\s*"
    r"(?:마무리하겠습니다|끊을게요|마치겠습니다|끝내겠습니다)(?:[.!]?\s*(?:안녕히\s*계세요|수고하세요))?"
)


def explicit_control(
    spec: ServiceWorkflowSpec,
    state: str,
    message: str,
    *,
    resolution: str | None = None,
    current: Mapping[str, str | None] | None = None,
) -> str | None:
    text = message.strip().rstrip(".!。")
    if spec.intent in _NAMED_COMMANDS:
        fields = current or {}
        for key in _NAMED_COMMANDS:
            matches = key == spec.intent
            if key == "plan_contract_consultation":
                matches = matches and fields.get("inquiry_type") == "contract_expiry"
            if _SUMMARY[key].fullmatch(text):
                return (
                    "confirm_details" if matches and state == spec.confirming_state else "unknown"
                )
            if _SIMULATION[key].fullmatch(text):
                if key == "network_call_issue":
                    matches = matches and fields.get("next_action") == "guided_diagnosis"
                if key == "plan_contract_consultation":
                    matches = matches and fields.get("consent_scope") == "authenticated_lookup"
                return "complete_simulation" if matches and state == spec.ready_state else "unknown"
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
