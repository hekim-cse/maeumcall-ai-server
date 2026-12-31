"""High-confidence A/S evidence from the user's report, independent of extraction.

This is a partial classifier. None leaves an utterance to the existing workflow.
Only an explicit general denial can establish a negative safety status.
"""

from __future__ import annotations

import re
from typing import Literal

Hazard = Literal["direct", "other", "uncertain", "negative", "hypothetical"]

# Bind a sign to an occurrence predicate. Do not assume that an isolated part
# name, a safety question, or a missing product field supplies that evidence.
_SIGN = r"연기|스파크|불꽃|배터리|충전지|구리선|속선|전선|피복|(?:탄|타는)냄새|과열"
_MENTION = re.compile(_SIGN)
_OBSERVED = re.compile(
    r"연기(?:가|는|도)?(?:한줄기씩?|계속|조금씩)?"
    r"(?:(?:뿜어져|새어|흘러)?나(?:와|왔|온|오고|옵니다)|올라왔|피어올랐|보였)"
    r"|(?:불꽃|스파크)(?:이|가|은|는|도)?(?:[가-힣0-9]{1,20}에서)?"
    r"(?:[한두세몇]번|계속)?(?:번쩍였|튀었|튀어|튄|튑니다|났)"
    r"|(?:충전지|배터리)(?:팩)?(?:이|가|는|도)?"
    r"(?:(?:원래)?두께의[가-힣0-9]+배로|심하게|크게)?"
    r"(?:부풀었|부풀어|팽창했|팽창해|빵빵해졌|빵빵해져)"
    r"|(?:부푼|부풀어오른|팽창한)(?:배터리|충전지)"
    r"|(?:속선|구리선)(?:이|은|도)?(?:밖으로)?"
    r"(?:나와|나왔|보여|보이|보입|드러났|드러난|노출됐)"
    r"|(?:전선|전원선|전원줄|코드)(?:의)?(?:겉|피복)(?:이|은)?(?:녹았|녹아|벗겨졌)"
    r"|(?:타는|탄)냄새(?:가|는)?났"
)
_UNCERTAIN_SOURCE = re.compile(
    r"(?:어느쪽|어디서|어디에서|어디인지|건지|때문인지|줄인지|출처)"
    r".{0,32}(?:모르|구별이안|구분이안|확인이안|못봤|불분명|알수없)"
)
_HYPOTHETICAL = re.compile(
    r"(?:나오|(?<!지)나|발생하|튀|새|부풀|부풀어오르|벗겨지|녹으|팽창하)면"
    r"|(?:튈|날|부풀|발생할|팽창할)(?:경우|수도|수있)"
)
_NONASSERTION = re.compile(
    r"(?:적|일|곳)(?:도|은|이)?없|지않|지는않|못봤|아니|아닙|아님|아닌|아닐|"
    r"다면|는지|을까|설명서|예시|사례|라고들|다고들|다는데|고가정|"
    r"을때|었을때|나면|왔으면|었으면|었나요|았나요|나와도|튀어도|보여도|부풀어도"
)
# A detached source requires attribution, not mere proximity to another
# object. "옆에서" by itself does not identify a second appliance.
_SECONDARY = re.compile(
    r"(?:옆에있(?:던|는)|별도로쓰는|같이들고온|다른|별개|"
    r"(?<=은)옆(?=[가-힣A-Za-z0-9]{2,10}의))"
    r"(?P<source>[가-힣A-Za-z0-9]{2,24}?)(?:에서|거예요|겁니다|이에요|예요|입니다)"
)
_CLEAR = re.compile(
    r"안전(?:상|에는|에)?(?:아무)?(?:이상|문제)(?:도|가|은|는|이)?(?:전혀)?없(?:어요|습니다)$"
)
_DENIED = re.compile(
    rf"(?:{_SIGN})(?:가|이|은|는|도|에)?(?:전혀|아무)?"
    r"(?:(?:(?:나온|튄|난)(?:적|일)|벗겨진곳)(?:도|은|이)?없|없|"
    r"(?:나|튀|부풀|팽창하|벗겨지)지(?:는)?않|안났)"
)
_SPLIT = re.compile(
    r"[.!。！,，;]+|하지만|그런데|반면에|(?<=지만)|(?<=는데도)"
    rf"|(?:(?<=[왔았었였]고)|(?<=는데)|(?<=해서)|(?<=나와서))(?=.{{0,18}}(?:{_SIGN}))"
)


def _other_source(clause: str, product: str | None, prior_user: str | None) -> bool:
    match = _SECONDARY.search(clause)
    if not match:
        return False
    # A failed product prediction must not turn a current hazard into an
    # exclusion. Explicit self-reference and intake history override hints.
    source = match["source"]
    owner = source.partition("의")[0]
    if re.search(r"접수|맡길|맡기|전원선|본체|스위치|틈|손잡이|경첩|피복|충전단자|코드", owner):
        return False
    return not any(
        owner in "".join(context.split()) for context in (prior_user, product) if context
    )


def _asserted(clause: str) -> bool:
    event = _OBSERVED.search(clause)
    if not event or "설명서" in clause:
        return False
    # Exclude the follow-up question from the polarity test. For instance
    # "튀었는데 어떻게 하는지" reports sparks before asking for instructions.
    report = re.split(r"는데|더니|아서|어서|니까|길래|했으니", clause[event.start() :], maxsplit=1)[
        0
    ]
    return not (
        _NONASSERTION.search(report) or _HYPOTHETICAL.search(report) or re.search(r"[?？]", report)
    )


def classify_hazard(
    message: str, product: str | None, prior_user: str | None = None
) -> Hazard | None:
    """Classify the strongest supported report; never let one denial veto another event."""
    text = "".join(message.replace("\n", ".").split())
    if not _MENTION.search(text):
        return None
    evidence: set[Hazard] = set()
    for clause in _SPLIT.split(text):
        if not _MENTION.search(clause):
            continue
        if _UNCERTAIN_SOURCE.search(clause):
            evidence.add("uncertain")
            continue
        if not _asserted(clause):
            if _HYPOTHETICAL.search(clause):
                evidence.add("hypothetical")
            continue
        if _other_source(clause, product, prior_user):
            evidence.add("other")
        else:
            return "direct"

    if "uncertain" in evidence:
        return "uncertain"
    if "other" in evidence:
        return "other"
    if "hypothetical" in evidence:
        return "hypothetical"
    if (
        _CLEAR.search(text.rstrip(".!"))
        and _DENIED.search(text)
        and not re.search(r"[?？]|다른|별개|설명서|예시|사례", text)
    ):
        return "negative"
    return None
