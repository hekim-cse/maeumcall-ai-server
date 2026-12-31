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


_PENDING = re.compile(
    r"부탁(?!을?들어줘서)|알려(?!줘서|주셔서)|주세요|주십시오|주시겠|해줘(?!서)|줄래|줄수|바랍니다|궁금|"
    r"(?:나요|까요|니|는지|습니까|어때|맞아|가능해|할래|할까|되나)$"
)
_COMMITMENT = re.compile(r".+(?:겠습니다|했습니다|해볼게요?)")
_SIGN_OFF = re.compile(
    r"(?:네|예|응|알겠습니다|알겠어|좋아요?)|"
    r"(?:.*(?:고마워요?|감사합니다|고맙습니다|보자|잘자|즐겁게보내|잘지내)|"
    r"(?:이따가?|내일|다음에)(?:또|다시)?(?:전화|연락)할게요?)"
)


def has_explicit_farewell(message: str, *, prior_turn: str = "") -> bool:
    """Reserve ambiguous messages for normal dialogue, including quoted examples."""
    if any(mark in message for mark in "?？\"'“”‘’「」"):
        return False
    compact = "".join(message.split()).rstrip(".!。！")
    sentences = re.split(r"[.!。！]+", compact)
    final = sentences[-1]
    if any(_PENDING.search(part) for part in sentences[:-1]):
        return False
    # Unknown preceding statements may still need a reply, even without punctuation.
    if any(
        not any(
            rule.fullmatch(part)
            for rule in (_SIGN_OFF, _COMMITMENT, _LEAVING, _THANKS, _APPRECIATION)
        )
        for part in sentences[:-1]
    ):
        return False
    previous = sentences[-2] if len(sentences) > 1 else ""
    if _HANG_UP.fullmatch(final) and "전화" not in final and "통화" not in final:
        # An omitted object can refer to a habit or task in the preceding clause.
        other_context = re.sub(
            r"(?:통화|전화)(?:는|를)?(?:여기서|이제|이만)?(?:끊|마치|마칠|그만두)",
            " ",
            "".join(prior_turn.split()),
        )
        if re.search(r"끊|마치|마칠|그만두", other_context):
            return False
        return not previous or bool(_SIGN_OFF.fullmatch(previous))
    if any(rule.fullmatch(final) for rule in (_HANG_UP, _FINISH_CALL, _REASONED_HANG_UP)):
        return True
    if _CALL_BACK.fullmatch(final):
        return final.endswith("안녕") or bool(
            _THANKS.fullmatch(previous) or _LEAVING.fullmatch(previous)
        )
    # Leaving for another activity may just be a plan. Require a sign-off too.
    return bool(_APPRECIATION.fullmatch(previous) and _LEAVING.fullmatch(final))
