"""Narrow, affirmative A/S evidence, scoped to the named intake product."""

from __future__ import annotations

import re

from services.flow.service_workflow.intake_recovery import _APPLIANCE
from services.flow.service_workflow.safety_questions import secondary_question

# A complete, product-only inquiry anchors the next turn. Do not allow an
# arbitrary prefix to swallow a fault, a cancellation or a second product.
_DEVICE = (
    rf"(?:{_APPLIANCE}|(?:(?:전기|전동|전자|무선|휴대용|디지털)\s*)?"
    r"(?P<secondary>연필깎이|담요|장판|매트|라벨\s*프린터|믹서기?|계산기|메트로놈|지우개|시계|면도기|칫솔))"
)
_INQUIRY = re.compile(
    r"(?:안녕하세요[.!]?\s*)?"
    rf"(?P<product>{_DEVICE})\s+(?:수리|점검|A/S)\s*접수(?:를)?\s*"
    r"(?:문의합니다|문의드립니다|문의드려요)[.!]?"
)
_SPARKS = re.compile(
    r"(?:이|지금\s*쓰는|접수한)\s+(?P<target>[가-힣A-Za-z]+?(?: [가-힣A-Za-z]+?){0,2}?)"
    r"(?:의)?\s+(?:온도\s*조절기|조절기|본체|충전\s*단자|전원부|배터리|스위치|전원선)"
    r"(?:\s*(?:틈|안쪽|안))?에서\s*(?:(?:파란|푸른|작은)\s*)?"
    r"(?:불꽃|스파크)(?:이|가)?\s*(?:번쩍이|튀)는\s*(?:걸|것을)\s*"
    r"(?:봤어요|봤습니다|보았습니다|목격했습니다)[.!]?"
)
_SWELLING = re.compile(
    r"(?:충전지|배터리)(?:\s*(?:가운데|중앙|표면))?(?:이|가|는|은)?\s*"
    r"(?:볼록해져서|부풀어서|팽창해서)\s*(?:덮개|커버|뚜껑)(?:이|가|는|은)?\s*"
    r"(?:닫히지\s*않(?:아요|습니다)|안\s*닫(?:혀요|힙니다))[.!]?"
)
# Require both an explicit independent source and a contrasting, mundane
# report for the intake product. Any extra clause keeps the existing guard.
_OTHER_SMOKE = re.compile(
    rf"(?:옆자리|옆에\s*있는|건너편|다른)\s+(?P<other>{_DEVICE})에서\s*"
    r"연기(?:가|는)?\s*(?:납니다|났습니다|났어요)[.!]\s*"
    r"(?:이|접수한)\s+(?P<target>[가-힣A-Za-z]+?(?: [가-힣A-Za-z]+?){0,2}?)(?:는|은)\s*"
    r"(?P<symptom>(?:화면(?:\s*숫자)?|숫자|글자|영상|표시등)만\s*안\s*(?:보여요|보입니다|나와요|나옵니다))[.!]?"
)
OTHER_WARNING = "다른 기기에서 연기가 나면 안전한 거리로 이동해 긴급기관에 연락해 주세요. "
OTHER_QUESTION = "안전이 확보되면 접수 중인 제품에도 위험 징후가 있는지 알려 주세요."
OTHER_REPLIES = (
    "접수 제품에서도 연기가 납니다.",
    "접수 제품은 안전 이상이 없습니다.",
    "잘 모르겠습니다.",
)


def inquiry_product(message: str) -> str | None:
    match = _INQUIRY.fullmatch(message.strip())
    if not match:
        return None
    return " ".join(match["product"].split())


def _kind(product: str) -> str | None:
    found = re.fullmatch(_DEVICE, product)
    if not found:
        return None
    name = "".join((found["base"] or found["secondary"]).split())
    return {
        "텔레비전": "TV",
        "믹서기": "믹서",
        "라벨프린터": "프린터",
        "라벨기": "프린터",
        "알람시계": "시계",
        "빔프로젝터": "프로젝터",
        "도어록": "도어락",
    }.get(name, name)


def _matches(product: str, target: str) -> bool:
    return (
        target == product
        or product.endswith(" " + target)
        or (product.endswith(target) and _kind(product) == _kind(target) is not None)
    )


def direct_hazard(message: str, product: str | None) -> bool:
    if not product:
        return False
    text = message.strip()
    sparks = _SPARKS.fullmatch(text)
    return bool(_SWELLING.fullmatch(text) or (sparks and _matches(product, sparks["target"])))


def separate_smoke_symptom(message: str, product: str | None) -> str | None:
    match = _OTHER_SMOKE.fullmatch(message.strip())
    if not match or not product or not _matches(product, match["target"]):
        return None
    # Do not suppress protection for aliases, spelling variants or two
    # appliances of the same type.
    kind = _kind(product)
    if kind is None or kind == _kind(match["other"]):
        return None
    return match["symptom"]


# A specific symptom denial alone does not imply a general safety clearance.
# Require the customer's global assertion plus a fully negated list, if any.
_SIGN = r"(?:연기|(?:이상\s*)?발열|과열|불꽃|타는\s*냄새|배터리\s*팽창)"
_NEGATED_REPORT = re.compile(
    rf"(?P<product>{_DEVICE})(?:의)?\s+"
    r"(?P<symptom>(?:소리|음량|화면|밝기|표시등)(?:이|가|은|는)?\s*"
    r"(?:작아졌|약해졌|흐려졌|어두워졌|끊기|깜빡이))지만[, ]+"
    r"안전(?:상)?\s*(?:이상|문제)(?:은|는|이|가)?\s*없(?:습니다|어요)"
    rf"(?:[.!]\s*{_SIGN}(?:(?:이나|나|와|과)\s*{_SIGN})*"
    r"(?:도|은|는|이|가)?\s*없(?:습니다|어요))?[.!]?"
)


def negated_report(message: str, product: str | None) -> dict[str, str] | None:
    found = _NEGATED_REPORT.fullmatch(message.strip())
    if not found or not product or not _matches(product, found["product"]):
        return None
    stem = found["symptom"]
    symptom = stem + ("어요" if stem.endswith("졌") else "는 증상")
    return {"symptom": symptom, "safety_status": "no_safety_issue"}


# Only accept a bare device noun phrase and a complete repair request. Keep
# fault reports, multiple devices and unrecognised clauses on the normal path.
_REPAIR_REQUEST = re.compile(
    r"(?P<name>(?:(?:전동|전기|전자|휴대용|탁상용|디지털|무선|문서)\s*)?"
    r"(?:(?:물감|음식물|공기|문서|라벨|휴대용|필름|사진)\s+)?[가-힣]{1,10}?(?:기|계|칼|레|터|폰|북|판|등|대|장치|너|드))"
    r"(?:(?:을|를)?\s*(?:(?:수리|점검|A/S)\s*(?:접수|문의|상담)?(?:를|을|로)?\s*"
    r"(?:받고\s*싶(?:어요|습니다)|받으려고요|신청합니다|할게요|하고\s*싶습니다|받으려고\s*전화드렸어요|맡기려는데요|맡기고\s*싶어\s*전화했어요|신청하려고(?:요|\s*합니다)"
    r"|부탁드(?:립니다|려요)|전화했습니다)|고치고\s*싶(?:습니다|은데\s*접수할\s*수\s*있을까요)"
    r"|맡기려고\s*하는데요)|(?:이|가)\s*고장\s*나서\s*수리\s*상담을\s*받고\s*싶습니다)[.?!]?"
)
_UNSAFE_NAME = re.compile(
    r"녹아|녹은|깨진|부서진|탄내|타는|뜨거|망가진|꺼진|연기|화재|불꽃|스파크|냄새|배터리|부풀|열이|누전|감전|손상|고장|[와과랑]\s|하고\s"
)


def repair_product(message: str) -> str | None:
    match = _REPAIR_REQUEST.fullmatch(message.strip())
    if not match or _UNSAFE_NAME.search(match["name"]):
        return None
    return " ".join(match["name"].split())


# Keep these prompts independent of a possibly incorrect device label.
SOURCE_WARNING = (
    "위험이 의심되는 기기를 사용하거나 충전하지 마세요. "
    "연기나 화재 위험이 있다면 안전한 거리로 이동해 긴급기관에 연락해 주세요. "
)
SOURCE_QUESTION = "안전한 곳에서 이미 확인하신 범위만 말씀해 주세요. 어느 기기에서 발생했나요?"
SOURCE_REPLIES = (
    "접수할 기기에서 발생했습니다.",
    "다른 기기에서 발생했습니다.",
    "구분하기 어렵습니다.",
)


OTHER_PREFIX = "다른 기기의 위험도 주의해 주세요. " + SOURCE_WARNING
OTHER_PROMPT = OTHER_PREFIX + OTHER_QUESTION


def safety_prompt(kind: str | None) -> str | None:
    if kind == "uncertain":
        return SOURCE_WARNING + SOURCE_QUESTION
    if kind == "other":
        return OTHER_PROMPT
    return None


def source_answer(message: str, last_reply: str | None) -> str | None:
    if last_reply and last_reply.startswith(OTHER_PREFIX) and last_reply.endswith(OTHER_QUESTION):
        answers = OTHER_REPLIES
        meanings = ("direct", "negative", "uncertain")
    elif last_reply == safety_prompt("uncertain"):
        answers = SOURCE_REPLIES
        meanings = ("direct", "other", "uncertain")
    else:
        return None
    return dict(zip(answers, meanings, strict=True)).get(message.strip())


_EXTRA_DETAIL = re.compile(
    r"모델|품번|일련번호|제품번호|출장(?!비)|방문|택배|수거|상담원|예약|취소|연결|종료|"
    r"접수해|맡길게|고쳐|[0-9]+시|어제부터|오늘부터|전원[이가]?\s*안|터졌|폭발|누전|감전|불이\s*났"
)


def separate_smoke_question(message: str, product: str | None) -> bool:
    """Preserve explicit smoke protection unless the second question names the intake device."""
    if not product or not secondary_question(message):
        return False
    parts = [s.strip() for s in re.split(r"[.!?。！？\n]+", message) if s.strip()]
    match = re.match(r"([가-힣A-Za-z0-9]{2,16})에(?:서)?도", parts[1])
    if not match or not _matches(product, match[1]):
        return False
    owner = re.fullmatch(
        r"(?:옆에(?:둔|있던|있는)|다른|별도로쓰는)([가-힣A-Za-z0-9]{2,16})에서연기(?:가|는)?(?:납니다|났습니다|났어요)",
        "".join(parts[0].split()),
    )
    if not owner or _matches(product, owner[1]):
        return False
    return _kind(product) is None or _kind(product) != _kind(owner[1])


def standalone_context(message: str, hazard: str) -> bool:
    """A cue alone cannot consume an unrelated field, request or second event."""
    if _EXTRA_DETAIL.search(message):
        return False
    sentences = [s.strip() for s in re.split(r"[.!?。！？\n]+", message) if s.strip()]
    if (
        hazard == "uncertain"
        and len(sentences) == 2
        and re.fullmatch(
            r"(?:어디에|어디로)(?:문의|연락)(?:하죠|하나요)"
            r"|(?:어느쪽|어디)(?:인지|인지는)?(?:못봤|모르)(?:는데|겠는데)(?:점검비|비용)(?:가|이)?(?:들까요|얼마예요)",
            "".join(sentences[1].split()),
        )
    ):
        return True
    # A second clause may contain an independent symptom or request.
    clauses = re.sub(r"(?:하라는데|있던데)\s*[,，]?\s*(?=여기|어디|그때|그럴|이 번호)", "", message)
    if hazard in {"hypothetical", "other"} and re.search(
        r"(?:[,，;]|는데|지만|더니|고요|반면|그리고|면서|다가)(?!요?[\s.!?。！？…]*$)\s*\S+",
        clauses,
    ):
        return False
    if hazard == "other" and secondary_question(message):
        return True
    if len(sentences) <= 1:
        return True
    if len(sentences) != 2:
        return False
    first, second = sentences
    if (
        hazard == "hypothetical"
        and re.fullmatch(
            r"(?:아직\s*)?(?:스파크|불꽃|연기)(?:가|이)?\s*(?:튄|난)\s*적(?:은|이)?\s*없어요"
            r"|(?:건전지|충전지|배터리)(?:가|는)?\s*(?:오래되면|낡으면)\s*(?:두꺼워질|부풀)\s*수\s*있다는\s*얘기를\s*들었어요",
            first,
        )
        and re.fullmatch(
            r"(?:(?:만약)?(?:그런|이런)일이생기면)?(?:점검비|비용|수리비)(?:가|는|이|은)?(?:얼마예요|얼마인가요|궁금해요)"
            r"|(?:모든제품이|다른제품도|전부|다)?그런가요",
            "".join(second.split()),
        )
    ):
        return True
    if hazard == "negative" and re.fullmatch(
        r"안전(?:에는|상)?\s*(?:아무\s*)?(?:문제|이상)(?:이|가|은|는|도)?\s*없습니다", second
    ):
        return True
    return bool(
        _ROUTINE_FAULT.fullmatch(first)
        and re.search(
            r"연기|스파크|불꽃|배터리|전선|구리선|안전|충전지|과열|속선|건전지|누액", second
        )
    )


_ROUTINE_FAULT = re.compile(
    r"(?:(?P<target>[가-힣]{2,12})(?:은|는)\s+)?"
    r"(?:[가-힣]{1,8}\s*){1,4}?(?:만\s*(?:안\s*(?:됩니다|돼요|눌려요)|느립니다|뻑뻑해요)"
    r"|이\s*안\s*눌려요|가\s*멈춰\s*있습니다)"
)


def routine_fault(message: str, product: str | None) -> str | None:
    """Preserve a separately asserted ordinary fault, without inferring a new product."""
    first, sep, _ = message.partition(".")
    if not sep or not product or _UNSAFE_NAME.search(first) or "다른" in first:
        return None
    fault = _ROUTINE_FAULT.fullmatch(first.strip())
    if not fault or (fault["target"] and not product.endswith(fault["target"])):
        return None
    if not fault["target"] and not (
        first.startswith(product + " ")
        or re.fullmatch(r"(?:측정|녹음|전원|시작|정지)\s*버튼(?:만|이)\s*안\s*눌려요", first)
    ):
        return None
    return first.strip()
