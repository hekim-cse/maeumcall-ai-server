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


def explicit_control(spec: ServiceWorkflowSpec, state: str, message: str) -> str | None:
    text = message.strip().rstrip(".!。")
    for pattern, stage, action in (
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
