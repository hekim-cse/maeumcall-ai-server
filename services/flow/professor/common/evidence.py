"""Strict professor-call evidence for introductions, missing details and controls."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

_INTRO = re.compile(
    r"(?:교수님[, ]+)?(?:안녕(?:하세요|하십니까)[.!]?\s*)?(?:저는\s+)?"
    r"(?!(?:저는|교수님|안녕하세요|안녕하십니까)\s)"
    r"(?P<subject>[가-힣A-Za-z0-9]+(?: [가-힣A-Za-z0-9]+){0,4}?)"
    r"(?:\s+|(?=학과|[을를] 듣는))"
    r"(?P<role>전공|수강생|수강 중인|학과|[을를] 듣는)\s+(?P<name>[가-힣]{2,5})입니다[.!]\s*(?P<body>[^.!?]+)[.!?]?"
)
_PURPOSE = re.compile(
    r"(?P<purpose>[가-힣A-Za-z]+(?: [가-힣A-Za-z]+){0,5}?)(?:을|를|에 대해|에 관해)\s+"
    r"(?:상담|면담)(?:드리|하|을?\s*받)고\s*싶(?:습니다|어요)"
)
_CONTACT = r"(?:연락드렸습니다|연락드려요|전화드렸습니다|전화드려요)"
_OPENERS = {
    "assignment_inquiry": (
        "course_name",
        re.compile(
            r"과제\s*(?:(?:관련\s*)?(?:질문|문의)(?:이|가)\s*있어서\s*"
            + _CONTACT
            + r"|관련(?:해서|하여)\s*(?:여쭤봐도|질문해도|문의해도)\s*될까요)"
        ),
    ),
    "absence_notice": (
        "class_name",
        re.compile(
            r"(?:이번에\s*)?(?:수업\s*)?결석\s*(?:(?:관련해서|때문에|관련하여)\s*"
            + _CONTACT
            + r"|하게\s*되어\s*(?:미리\s*)?(?:말씀드리려고요|연락드립니다))"
        ),
    ),
}
_DATE = r"(?P<date>[0-9]{4}년\s*[0-9]{1,2}월\s*[0-9]{1,2}일)"
# The topic before "과제인데" alone does not establish the scope of a question.
# Require a complete question about submission or joint work.
_ASSIGNMENT_QUESTION = (
    r"(?P<question>(?:"
    r"(?:실험\s*사진|참고\s*(?:문헌|자료)|출처|표지|원본\s*파일|소스\s*코드|첨부\s*파일)"
    r"(?:도|을|를|이|가|은|는)?\s*(?:(?:첨부|제출|포함|표기)해야\s*"
    r"(?:하나요|할까요|합니까)|필요(?:한가요|할까요|합니까))"
    r"|(?:제출\s*(?:기한|마감일)|마감일)(?:이|은)?\s*언제(?:인가요|입니까)"
    r"|언제까지\s*제출해야\s*(?:하나요|할까요|합니까)"
    r"|(?:인터뷰|조사|발표|실험)(?:를|을)?\s*(?:두|세|네|[2-9])\s*명이\s*(?:함께|같이)\s*"
    r"(?:진행해도|해도)\s*될까요"
    r")[?？])"
)
_DETAILS = {
    "collecting_appointment_info": (
        "provide_appointment_info",
        re.compile(
            _DATE + r"\s+(?P<time>오[전후]\s*(?:1[0-2]|[1-9])시(?:\s*[0-5]?[0-9]분|\s*반)?)에\s*"
            r"(?:면담|상담)(?:을|를)?\s*하고\s*싶(?:습니다|어요)[.!]?"
        ),
    ),
    "collecting_assignment_info": (
        "provide_assignment_info",
        re.compile(
            r"(?P<assignment_topic>[가-힣A-Za-z0-9]+(?: [가-힣A-Za-z0-9]+){0,6})\s+과제인데[, ]+"
            + _ASSIGNMENT_QUESTION
        ),
    ),
    "collecting_absence_info": (
        "provide_absence_info",
        re.compile(
            _DATE
            + r"(?:에)?\s+(?P<absence_reason>[가-힣]+(?: [가-힣]+){0,4}?)(?:으로|로|\s+때문에)\s+"
            r"수업에\s*(?:참석|출석)하지\s*못(?:합니다|해요)[.!]?"
        ),
    ),
}
_CONFIRM = re.compile(
    r"(?:(?:네|예)[, ]+)?(?:(?:말씀드린|확인하신|그)\s*내용이\s*)?(?:맞습니다|맞아요|정확합니다)[.!]?"
)
_FINISH = re.compile(
    r"(?:(?:시간\s*내주셔서|알려주셔서|답변해\s*주셔서)\s*)?감사합니다[.!]?\s*"
    r"(?:질문|문의)(?:은|는)\s*(?:여기까지입니다|이상입니다)[.!]?"
)
_END = re.compile(
    r"(?:그럼\s*)?(?:전화|통화)를?\s*마치겠습니다[.!]?\s*(?:교수님[, ]+)?안녕히\s*계(?:세요|십시오)[.!]?|"
    r"(?:안녕히\s*계세요[.!]?\s*)?(?:이제\s*)?(?:통화|전화)(?:를)?\s*(?:마치겠습니다|끊겠습니다)[.!]?"
)


def ground_introduction(message: str, analyzed: dict[str, Any]) -> dict[str, Any]:
    """Keep the valid model intent/action, replacing only a fully parsed introduction."""
    match = _INTRO.fullmatch(message.strip())
    if not match:
        return analyzed
    intent = analyzed["intent"]
    if intent == "appointment_booking":
        purpose = _PURPOSE.fullmatch(match["body"])
        if not purpose or re.search(
            r"오늘|내일|모레|글피|이번\s*(?:주|달)|다음\s*(?:주|달)|주말|오전|오후|요일|말고|아니",
            purpose["purpose"],
        ):
            return analyzed
        fields = {"appointment_purpose": purpose["purpose"]}
    elif intent in _OPENERS and match["role"] not in {"전공", "학과"}:
        key, opener = _OPENERS[intent]
        if not opener.fullmatch(match["body"]):
            return analyzed
        fields = {key: match["subject"]}
    else:
        return analyzed
    return (
        dict.fromkeys(analyzed)
        | fields
        | {"intent": intent, "user_action": analyzed["user_action"], "user_name": match["name"]}
    )


def explicit_followup(
    state: Mapping[str, Any],
    schema: Mapping[str, Any],
    validator: Callable[..., dict[str, Any]],
) -> dict[str, Any] | None:
    """No skipping stages or overwriting stored fields. Validate against the live contract."""
    stage = state.get("conversation_state")
    text = (state.get("user_message") or "").strip()
    fields = {}
    if stage in _DETAILS:
        action, pattern = _DETAILS[stage]
        match = pattern.fullmatch(text)
        if not match:
            return None
        fields = match.groupdict()
        if "date" in fields:
            try:
                date(*map(int, re.findall(r"[0-9]+", fields["date"])))
            except ValueError:
                return None
            if "absence_reason" in fields:
                fields["absence_date"] = fields.pop("date")
        if any(state.get(key) for key in fields):
            return None
    elif stage in ("confirming_info", "confirming_absence_info") and _CONFIRM.fullmatch(text):
        action = "confirm_info"
    elif stage in (
        "appointment_confirmed",
        "absence_noted",
        "answering_assignment_question",
    ) and _FINISH.fullmatch(text):
        action = "go_closing"
    elif stage == "closing" and _END.fullmatch(text):
        action = "end_call"
    else:
        return None
    return validator({**schema, **fields, "user_action": action}, conversation_state=stage)
