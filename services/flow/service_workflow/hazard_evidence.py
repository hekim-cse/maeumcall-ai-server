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
_SIGN = r"연기|스파크|불꽃|배터리|충전지|건전지|누액|구리선|속선|전선|피복|(?:탄|타는)냄새|과열|불이|화재"
_MENTION = re.compile(_SIGN)
_OBSERVED = re.compile(
    r"연기(?:가|는|도)?(?:한줄기씩?|계속|조금씩)?"
    r"(?:(?:뿜어져|새어|흘러)?나(?:와|왔|온|오고|옵니다|면서|는데|고있|요)|났|올라왔|피어올랐|보였)"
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
    r"|(?:충전지|배터리)(?:팩)?(?:가|는|도|이)?(?:터졌|폭발했)"
    r"|(?:건전지|배터리|충전지)(?:팩)?(?:에서|의|가|는|도)?(?:전해액|액체|액)?(?:이|가)?"
    r"(?:새고있|새는중|샜|흘러나왔|흘러나오고있)"
    r"|누액(?:이|은|도)?(?:발생했|생겼|확인됐)"
    r"|(?<![등촛햇])불이(?:났|붙었)|화재(?:가|는)?발생했"
)
_UNCERTAIN_SOURCE = re.compile(
    r"(?:어느쪽|어디서|어디에서|어디인지|(?:에서난|나온|튀어나온)건지|때문인지.{0,20}때문인지|줄인지|출처)"
    r".{0,32}(?:모르|구별이안|구분이안|확인이안|못봤|불분명|알수없)"
)
# A following clause can retract source attribution, not the fact that a
# caller does not know a service address or contact.
_SOURCE_CLARIFICATION = re.compile(
    r"(?:어느쪽(?:에서|인지)|출처|어디에서|어디서)(?:(?:난|나온|온|튄|튀었|났|발생했)(?:건지|는지|지))?"
    r"(?:는|를|가|도)?(?:잘|정확히)?(?:모르|구별이안|구분이안|확인이안|못봤|불분명|알수없)"
)
_HYPOTHETICAL = re.compile(
    r"(?:나오|(?<!지)나|났으|발생하|튀|새|부풀|부풀어오르|벗겨지|녹으|팽창하)면(?!서)"
    r"|(?:샜|흘러나왔|발생했|생겼|확인됐|부풀었|팽창했|튀었|터졌|벗겨졌|녹았|새고있|흘러나오고있)으면(?!서)"
    r"|누액(?:시(?:문의|신고|연락|주의)|이?생기면)"
    r"|(?:튈|날|부풀|발생할|팽창할|보일|두꺼워질)(?:경우|수도|수있)"
)
_NONASSERTION = re.compile(
    r"(?:적|일|곳)(?:도|은|이)?없|지않|지는않|못봤|아니|아닙|아님|아닌|아닐|"
    r"다면|는지|을까|설명서|예시|사례|라고들|다고들|다는데|다는(?:말|얘기|이야기|소식)|고가정|"
    r"을때|었을때|나면(?!서)|왔으면|었으면|었나요|았나요|나와도|튀어도|보여도|부풀어도"
)
# A detached source requires attribution, not mere proximity to another
# object. "옆에서" by itself does not identify a second appliance.
_SECONDARY = re.compile(
    r"(?:옆에(?:있던|있는|둔)|별도로쓰는|같이들고온|다른(?:기기인)?|별개|"
    r"(?<=은)옆(?=[가-힣A-Za-z0-9]{2,10}의))"
    r"(?P<source>[가-힣A-Za-z0-9]{2,24}?)(?:에서|거예요|겁니다|이에요|예요|입니다)"
)
# A negative assertion must account for the entire report. Leave extra
# clauses to the normal analysis rather than discarding a possible hazard.
_DENIED_REPORT = re.compile(
    r"(?P<target>[가-힣a-zA-Z0-9]{0,20}?)"
    r"(?:손잡이|전원부|본체)?(?:에서|에)?"
    r"(?:(?:은|는)[가-힣]{1,10}만안(?:됩니다|돼요)\.)?"
    rf"(?:(?:{_SIGN})도)?(?:{_SIGN})(?:가|이|은|는|도|에)?(?:전혀|아무)?"
    r"(?:(?:(?:나온|튄|난)(?:적|일)|벗겨진곳)(?:도|은|이)?없|없|"
    r"(?:나|튀|부풀|팽창하|벗겨지)지(?:는)?않|안났)"
    r"(?:았)?(?:고|어요[.!]|습니다[.!])"
    r"안전(?:상|에는|에)?(?:아무)?(?:이상|문제)(?:도|가|은|는|이)?(?:전혀)?없(?:어요|습니다)[.!]?"
)
_INTAKE_TARGET = re.compile(
    r"(?P<name>[가-힣a-zA-Z0-9]{2,24}?)(?:을|를|이|가|은|는)?(?:수리|고장|점검|맡기|고치|A/S)"
)
_SPLIT = re.compile(
    r"[.!。！,，;]+|하지만|그런데|반면에|(?<=지만)|(?<=는데도)"
    rf"|(?:(?<=[왔았었였없]고)|(?<=는데)|(?<=해서)|(?<=나와서))(?=.{{0,18}}(?:{_SIGN}))"
)


def _intake_target(product: str | None, prior_user: str | None) -> str:
    # A mention elsewhere in the previous turn need not be the repair target.
    if prior_user:
        first = re.split(r"[.!?。！？,，;\n]", prior_user.strip(), maxsplit=1)[0]
        match = _INTAKE_TARGET.match("".join(first.split()))
        if match and not re.search(r"다른|별개|나중|다음에|아니|대신|말고", match["name"]):
            return match["name"]
    return "".join((product or "").split())


def _other_source(clause: str, target: str) -> bool:
    match = _SECONDARY.search(clause)
    if not match:
        return False
    # A failed product prediction must not turn a current hazard into an
    # exclusion. Explicit self-reference and intake history override hints.
    source = match["source"]
    owner = source.partition("의")[0]
    if owner.endswith(("부분", "부위", "구멍")):
        return False
    if re.search(r"접수|맡길|맡기|전원선|본체|스위치|틈|손잡이|경첩|피복|충전단자|코드", owner):
        return False
    return not target.endswith(owner)


def _asserted(clause: str) -> bool:
    event = _OBSERVED.search(clause)
    if not event or "설명서" in clause:
        return False
    # Only detach a complete, independent inquiry. A bare -고 can also
    # join predicates governed by the same negation or hypothetical.
    if re.search(r"만약|만일", clause[: event.start()]):
        return False
    if re.fullmatch(
        r"고(?:이런|그런)일이(?:생겼으면|생기면|발생하면)어디(?:로|에)(?:문의|연락|신고)(?:하나요|하죠|해야하나요)[?？]?",
        clause[event.end() :],
    ):
        clause = clause[: event.end()]
    # Exclude the follow-up question from the polarity test. For instance
    # "튀었는데 어떻게 하는지" reports sparks before asking for instructions.
    report = re.split(r"는데|더니|아서|어서|니까|길래|했으니", clause[event.start() :], maxsplit=1)[
        0
    ]
    return not (
        _NONASSERTION.search(report) or _HYPOTHETICAL.search(report) or re.search(r"[?？]", report)
    )


_IMPLICIT_REPORT = (
    (re.compile(r"스파크|불꽃"), re.compile(r"튀었")),
    (re.compile(r"배터리|충전지|건전지"), re.compile(r"부풀었|팽창했")),
)
_CURRENT = re.compile(r"방금|실제로|지금|이미|진짜|(?:제|내)(?:것|거)(?:이|도|는|가|은)")
_REFERENCE = re.compile(r"(?:그런|이런)일이생기면")


def _follow_on_report(clause: str) -> str | None:
    """Bind a repeated predicate to the conditional sign only across a contrast.

    A possibility quoted before '는데' must not erase a later observation.
    Keep negation, questions and attribution in the second clause.
    """
    earlier, link, later = clause.replace("던데", "는데").rpartition("는데")
    if not link or not _CURRENT.search(later) or _MENTION.search(later):
        return None
    for subject, predicate in _IMPLICIT_REPORT:
        match = predicate.search(later)
        if (
            match
            and subject.search(earlier)
            and _HYPOTHETICAL.search(earlier)
            and later[: match.start()].endswith(
                (
                    "진짜",
                    "실제로",
                    "방금",
                    "지금",
                    "이미",
                    "만큼",
                    "에서",
                    "것이",
                    "것도",
                    "것은",
                    "거도",
                    "거는",
                    "거가",
                )
            )
            and not (
                _NONASSERTION.search(later)
                or _HYPOTHETICAL.search(later)
                or re.search(r"[?？]", later)
            )
        ):
            return later
    return None


def classify_hazard(
    message: str, product: str | None, prior_user: str | None = None
) -> Hazard | None:
    """Classify the strongest supported report; never let one denial veto another event."""
    text = "".join(message.replace("\n", ".").split())
    if not _MENTION.search(text):
        return None
    target = _intake_target(product, prior_user)
    evidence: set[Hazard] = set()
    clauses = [part for part in _SPLIT.split(text) if part]
    for index, clause in enumerate(clauses):
        if not _MENTION.search(clause):
            if index and _MENTION.search(clauses[index - 1]) and _REFERENCE.search(clause):
                evidence.add("hypothetical")
            continue
        implied = _follow_on_report(clause)
        following = clauses[index + 1] if index + 1 < len(clauses) else ""
        if _UNCERTAIN_SOURCE.search(clause) or (
            _OBSERVED.search(clause)
            and not _MENTION.search(following)
            and _SOURCE_CLARIFICATION.match(following)
        ):
            evidence.add("uncertain")
            continue
        if not implied and not _asserted(clause):
            if _HYPOTHETICAL.search(clause):
                evidence.add("hypothetical")
            continue
        if _other_source(implied or clause, target):
            evidence.add("other")
        else:
            return "direct"

    if "uncertain" in evidence:
        return "uncertain"
    if "other" in evidence:
        return "other"
    if "hypothetical" in evidence:
        return "hypothetical"
    denied = _DENIED_REPORT.fullmatch(text)
    if denied and target.endswith(denied["target"]):
        return "negative"
    return None
