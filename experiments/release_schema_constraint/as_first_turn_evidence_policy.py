"""Experimental grounding for the five non-FP fields of an empty A/S intake.

Extract only local, unambiguous evidence. The FP intervention owns product and
safety; neither is inferred here. This must not run on an existing intake.
"""

import re

from services.flow.service_workflow.contracts import MAX_WORKFLOW_FIELD_LENGTH

# A serial/order number elsewhere in the utterance is not a model identifier.
_MODEL = re.compile(
    r"(?<!\w)모델(?:명|\s*번호)?(?:은|는|이|가|:)?\s*"
    r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*)"
    r"(?:입니다|이에요|예요|이고|이구요|입니다만|인데요|인데)?(?=\s|$)"
)
_DAY = (
    r"(?:(?:지난|이번|다음|다다음)\s*주\s*)?(?:[월화수목금토일]요일)"
    r"|(?:지난|이번|다음)\s*[월화수목금토일]요일"
    r"|오늘|어제|그제|그저께|내일|모레|어제저녁"
    r"|(?:지난|이번|다음)\s*주|(?:\d+\s*(?:시간|일|주|개월)|하루|이틀|사흘|나흘|일주일)\s*전"
    r"|(?:\d{1,2}월\s*)?\d{1,2}일"
)
_CLOCK = r"(?:오전|오후|저녁|아침|밤)(?:\s*\d{1,2}시(?:\s*\d{1,2}분)?)?|\d{1,2}시(?:\s*\d{1,2}분)?"
_TIME = re.compile(
    rf"(?<!\w)(?P<value>(?:{_DAY})(?:\s*(?:{_CLOCK}))?|{_CLOCK})"
    r"(?P<onset>부터)?(?:에|은|는|을|를|이|가)?(?=\s|$)"
)
_CHANNELS = {
    "onsite": re.compile(r"출장|기사(?:님)?\s*방문"),
    "visit": re.compile(r"(?<!기사)(?<!기사님)(?<!기사 )(?<!기사님 )방문"),
    "parcel": re.compile(r"택배|수거"),
    "agent_review": re.compile(r"상담원\s*검토"),
}
_REQUEST = re.compile(
    r"원해|원합|희망|싶(?:어|습|고)|좋(?:아|습)|해\s*주|부탁|신청할|접수할|방문할게"
)
_UNCOMMITTED = re.compile(
    r"가능|어떻게|언제|문의|[?？]|다면|으면|려면|\S면\s|"
    r"아니|않|말고|취소|고민|미정|나중|모르|확인해|할까|안\s|못\s"
)
# Non-fault contexts include explicit safety denials and future contact plans.
_CONTEXT = re.compile(
    r"안전|접수|수리|점검|신청|방문|출장|택배|수거|배송|구매|구입|샀|전화드|연락|모델"
)
_FAULT = re.compile(
    r"(?<!\w)(?:안|못)\s+\S+|지\s*않|(?:이|가|은|는)\s*없|오류|불량|고장|이상|불규칙|"
    r"소음이?\s*심|냄새가?\s*나|먹통|끊|멈|꺼[지져졌]|흔들|거꾸로|깨[지져졌]|느려|느립|깜빡|반복"
)
_HYPOTHETICAL = re.compile(r"[?？]|다면|으면|\S면\s|경우|걱정|가정|궁금|가능|어떻게|확인할")


def _single(values: set[str]) -> str | None:
    if len(values) != 1:
        return None
    value = next(iter(values))
    return value if 0 < len(value) <= MAX_WORKFLOW_FIELD_LENGTH else None


def _clauses(message: str):
    for sentence in re.split(r"[.!。\n]+|(?<=[?？])", message):
        for clause in re.split(r"[,，]|(?<=고)\s+(?!싶)|(?<=며)\s+", sentence):
            if clause.strip():
                yield clause.strip()


def _fault(clause: str) -> tuple[str, str | None] | None:
    if _CONTEXT.search(clause) or _HYPOTHETICAL.search(clause):
        return None
    dates = list(_TIME.finditer(clause))
    if len(dates) > 1:
        return None
    onset = None
    if dates:
        date = dates[0]
        if not date["onset"]:
            return None
        onset = date[0]
        clause = (clause[: date.start()] + clause[date.end() :].lstrip()).strip()
    # Exact quoting alone does not turn an unrelated statement into a fault.
    if not clause.endswith(("요", "니다")):
        return None
    if re.search(r"냄새가?\s*나요$", clause):
        return clause, onset
    if not _FAULT.search(clause) or re.search(
        r"(?:문제|이상|고장|오류|증상)(?:이|가|은|는)?\s*없|정상|아닙|아니에요|나요$|까요$", clause
    ):
        return None
    return clause, onset


def ground(message: str, fields: dict[str, str | None]) -> dict[str, str | None]:
    """Return a new delta. Unsupported and conflicting claims remain unfilled."""
    models, faults, channels, schedules = set(), set(), set(), set()
    rejected, denied_models = set(), set()
    previous_fault = None
    cancel = False
    for clause in _clauses(message):
        modes = {k for k, pattern in _CHANNELS.items() if pattern.search(clause)}
        if re.search(r"취소|철회|하지\s*않|말아", clause):
            rejected.update(modes)
            if not modes and re.search(r"취소|철회|접수|수리", clause):
                cancel = True
        # Leading "아니" introduces a correction. A trailing denial only
        # rules out the named identifier, not other positive mentions.
        model_clause = re.sub(r"^아니(?:요)?\s+", "", clause)
        for match in _MODEL.finditer(model_clause):
            identifier = match[1]
            tail = model_clause[match.end() :].strip()
            if re.search(r"[?？]|(?:나요|까요|인가요|는지)$", model_clause):
                continue
            if re.match(
                r"^(?:아니에요|아닙니다|아님(?:을\s*확인(?:했|하였)습니다)?|말고)(?:\s|$)", tail
            ):
                denied_models.add(identifier)
            elif (
                not re.match(r"아님|아닌|아닐|아닙", tail)
                and re.search(r"\d", identifier)
                and not _UNCOMMITTED.search(model_clause)
                and not re.search(r"또는|혹은|아니면", model_clause)
            ):
                models.add(identifier)
        if previous_fault and clause.endswith("부터요") and _TIME.fullmatch(clause[:-1]):
            faults.add((previous_fault[0], clause[:-1]))
            continue

        if not _UNCOMMITTED.search(clause) and not clause.endswith(("나요", "까요")):
            if _REQUEST.search(clause):
                channels.update(modes)
                if modes and not re.search(r"전화|연락|구매|구입|부터", clause):
                    schedules.update(match["value"] for match in _TIME.finditer(clause))
        fault = previous_fault = _fault(clause)
        if fault:
            faults.add(fault)
    channel = None if cancel or channels & rejected else _single(channels)
    symptom = _single({s for s, _ in faults})
    return {
        **fields,
        "model_name": _single(models - denied_models),
        "symptom": symptom,
        "occurred_at": _single({t for _, t in faults if t}) if symptom else None,
        "service_channel": channel,
        "preferred_schedule": _single(schedules) if channel else None,
    }
