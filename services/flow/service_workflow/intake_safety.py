"""Narrow, affirmative A/S evidence, scoped to the named intake product."""

from __future__ import annotations

import re

from services.flow.service_workflow.intake_recovery import _APPLIANCE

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
