"""Conservative recognition of explicit final statements in registered calls."""

import re

_HANG_UP = re.compile(
    r"(?:그럼)?(?:나|저)?(?:오늘은)?"
    r"(?:(?:이제|이만)(?:전화|통화)?|(?:전화|통화)(?:를|는)?(?:이제|이만)?)"
    r"(?:끊을게요?|끊겠습니다|끊자|마칠게요?|마치겠습니다)"
)
_REASONED_HANG_UP = re.compile(
    r"(?:나|저)?이제(?:조금|좀|잠깐)?(?:쉬고싶어서|자야해서|일해야해서|바빠서)(?:전화를?)?끊을게요?"
)
_FINISH_CALL = re.compile(r"(?:오늘은)?통화(?:는|를)?이만할게요?|오늘은이만통화할게요?")
_CALL_BACK = re.compile(
    r"(?:그럼)?(?:이따가?|나중에|다음에|내일)(?:또|다시)?(?:연락|전화)"
    r"(?:(?:할게요?|하자)[,，]?안녕|(?:할게요?|드릴게요|드리겠습니다))"
)
_LEAVING = re.compile(
    r"(?:나|저)?(?:이제|이만)(?:할일하러|일하러|공부하러|쉬러|(?:밥|점심|저녁|아침)먹으러)?갈게요?"
)
_APPRECIATION = re.compile(
    r"(?:덕분에|오늘|정말|너무)*(?:재밌었어|재미있었어|즐거웠어|고마웠어)요?"
)
_THANKS = re.compile(
    r"(?:고마워요?|감사합니다|고맙습니다)(?:[,，](?:덕분에)?(?:마음이놓여|안심이돼|도움이됐어)요?)?"
)


def has_explicit_farewell(message: str) -> bool:
    """Reserve ambiguous messages for normal dialogue, including quoted examples."""
    if any(mark in message for mark in "?？\"'“”‘’「」"):
        return False
    compact = "".join(message.split()).rstrip(".!。！")
    sentences = re.split(r"[.!。！]+", compact)
    final = sentences[-1]
    if any(rule.fullmatch(final) for rule in (_HANG_UP, _FINISH_CALL, _REASONED_HANG_UP)):
        return True
    previous = sentences[-2] if len(sentences) > 1 else ""
    if _CALL_BACK.fullmatch(final):
        return final.endswith("안녕") or bool(
            _THANKS.fullmatch(previous) or _LEAVING.fullmatch(previous)
        )
    # Leaving for another activity may just be a plan. Require a sign-off too.
    return bool(_APPRECIATION.fullmatch(previous) and _LEAVING.fullmatch(final))
