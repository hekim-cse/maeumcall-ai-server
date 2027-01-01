"""Conditional A/S guidance. No extraction or confirmation of a safety status."""

from __future__ import annotations

import re

from services.flow.service_workflow.safety import has_explicit_safety_issue

_EMERGENCY = (
    "기기에서 연기가 나거나 불이 나면 안전한 곳으로 대피해 긴급기관에 직접 신고해 주세요. "
    "이 통화 연습에서는 신고를 대신할 수 없습니다. 안전이 확보된 뒤 제조사 서비스센터에 수리를 문의해 주세요."
)
_FEES = (
    "무상 점검 대상인지, 점검비나 출장비가 얼마인지는 기종과 보증 조건에 따라 달라집니다. "
    "제조사 서비스센터에서 보증 적용 범위와 비용을 확인해 주세요."
)
_SWELLING = (
    "배터리는 보관 환경이나 사용 기간에 따라 부풀 수 있지만 모든 제품에서 발생하는 것은 아닙니다. "
    "실제로 부풀면 사용과 충전을 중지하고 제조사에 문의해 주세요."
)
_PARTS = (
    "선만 교체하거나 별도로 주문할 수 있는지는 기종에 따라 다릅니다. "
    "제조사 서비스센터에 호환 부품의 공급 여부와 전원선 결합 방식에 따른 본체 입고 필요 여부를 확인해 주세요."
)
_LEAKAGE = "누액이 생기면 사용을 중지하고 제조사 공식 서비스센터에 해당 기종의 누액 점검을 받을 수 있는지 문의해 주세요."
_GENERAL = (
    "실제로 그런 징후가 나타나면 사용을 중지하고 안전한 곳에서 제조사 서비스센터에 문의해 주세요. "
    "연기나 화재 위험이 있다면 대피 후 긴급기관에 먼저 신고해 주세요."
)
_CONTACT = re.compile(r"신고|연락|전화|문의|번호|어디|어떡|어떻게")
_COST = re.compile(r"무상|면제|점검비|수리비|출장비|비용|보증|얼마")
_BATTERY = re.compile(r"배터리|충전지|건전지")
_LEAK = re.compile(r"누액|새면|새는|샐경우|샜으면|흘러나왔으면")
_WIRE = re.compile(r"전선|전원선|케이블|피복|속선|구리선|전원줄")
_FIRE = re.compile(r"연기|화재|불이|불꽃|스파크")


def guidance(message: str) -> str:
    """Handle the question's object, not the product name or a predicted fault."""
    text = "".join(message.split())
    if "신고" in text and _FIRE.search(text):
        return _EMERGENCY
    if _COST.search(text):
        return _FEES
    if _WIRE.search(text) and re.search(r"주문|부품|입고|맡|교체|따로|보내", text):
        return _PARTS
    if "누액" in text or (_BATTERY.search(text) and _LEAK.search(text)):
        return _LEAKAGE
    if _BATTERY.search(text) and re.search(r"부풀|팽창|두꺼워", text):
        return _SWELLING
    if _FIRE.search(text) and _CONTACT.search(text):
        return _EMERGENCY
    return _GENERAL


def secondary_question(message: str) -> str | None:
    """A second, conditional inquiry about the intake product after a separate event."""
    parts = [s.strip() for s in re.split(r"[.!?。！？\n]+", message) if s.strip()]
    if len(parts) != 2:
        return None
    report, question = parts
    if has_explicit_safety_issue(question) or re.search(
        r"[,，;]|는데|지만|그리고|면서|더니|고요|다가", question
    ):
        return None
    if not re.search(
        r"(?:생기|튀|나오|나|발생하)면(?!서)|(?:생길|튈|날|발생할)(?:\s*경우|\s*때)", question
    ):
        return None
    if not (_COST.search(question) or _CONTACT.search(question)):
        return None
    if not _FIRE.search(report):
        return None
    advice = guidance(question)
    # The other-device warning already explains evacuation and emergency contact.
    if advice in {_EMERGENCY, _GENERAL}:
        return "이 통화 연습에서는 신고를 대신할 수 없으니 직접 신고해 주세요. 수리 문의는 안전이 확보된 뒤 제조사 서비스센터로 해 주세요."
    return advice
