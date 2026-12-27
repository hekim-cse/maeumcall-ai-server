"""Experimental first-turn evidence overrides for empty A/S intake states."""

import re

from experiments.release_schema_constraint.as_safety_route_policy import decide as route
from services.flow.service_workflow.safety import has_explicit_safety_issue

# Capture the source span before an intake verb, after a target introduction,
# or as the subject of a reported malfunction. Conflicting spans are ambiguous.
_INTAKE = re.compile(r"(?:A\s*/\s*S|수리|점검|접수|고장|정비)", re.IGNORECASE)
_HAZARD_IN_NAME = re.compile(
    r"누전|감전|연기|불꽃|스파크|화재|폭발|발열|과열|뜨거|뜨겁|냄새|"
    r"부풀|팽창|누출|누액|누수|녹(?!음)|타는|그을|위험|불이|불났|"
    r"전기가|전류가|쇼트|지직|찌릿|갈라|파손|변형|깨[진져]|"
    r"(?:되는|났던|나는|난|빠진|터진|고장난|부푼|탄|샌)(?=\s|$)"
)
_TARGET = re.compile(
    r"(?:^|[,.!?]\s*)"
    r"(?P<name>[가-힣A-Za-z0-9-]+?(?:\s+[가-힣A-Za-z0-9-]+?){0,5}?)"
    r"(?:(?:을|를)?\s+(?:A\s*/\s*S|수리|점검|접수|정비)"
    r"|(?:입니다|이에요|예요|인데)(?=\s|[.!?]|$)"
    r"|(?:이|가|은|는)\s+(?=작동|전원|화면|버튼|소리|충전|카드|고장|\S+(?:을|를)\s)"
    r"|\s+(?=화면|버튼|전원|소리))",
    re.IGNORECASE,
)
_UNRELATED = re.compile(
    r"^(?:안녕하세요|저는|제가|수리|점검|접수|모델명|A\s*/\s*S|고장|안전|불꽃|연기)"
    r"|(?:있는데요|싶어요|할게요|부탁드립니다|(?:안|못)\s+|에서\s+|\s+쓰는\s+)"
    r"|(?:모델명|제품명|\s+(?:하고|그리고|또는|하고요|및)\s+)",
    re.IGNORECASE,
)
_NO_ISSUE = re.compile(
    r"안전(?:상|에)?\s*(?:이상|문제)(?:은|는|이|가)?\s*없(?:습니다|어요|고|네요)"
    r"(?=\s|[.!]|$)"
)
# Only recognized intake clauses may clear an existing model classification.
_INTAKE_ONLY = re.compile(
    r"(?:안녕하세요|수리 맡길 게 있는데요|수리 부탁드려요|"
    r"모델명은 [A-Za-z0-9-]+(?:이에요|예요|입니다)|"
    r"(?:A\s*/\s*S|수리|점검)(?:를)?\s*(?:접수\s*)?"
    r"(?:부탁드립니다|신청(?:하려고요|할게요)|할게요|하려고요|하고 싶습니다|"
    r"하려고 전화(?:드렸어요|했어요)|맡기고 싶어요|맡길게요|맡기려는데|맡기려고요)|"
    r"(?:A\s*/\s*S 신청할 제품은|수리 맡길 제품은|수리받으려는 건)\s*(?:입니다|예요|이에요)|"
    r"(?:입니다|예요|이에요)|"
    r"인데 휴대폰을 꽂아도 충전 표시가 안 떠요|"
    r"화면이 멈춰서 수리 신청하려고요|"
    r"(?:(?:휴대폰|노트북)에서 쓰는\s*)?"
    r"(?:이|가) (?:카드를 못 읽어서 수리 맡기려고요|버튼을 못 눌러서 수리 맡길게요)|"
    r"화면만 멈췄어요|확인해 보니)"
)
_QUESTION = re.compile(
    r"(?:불꽃(?:이|은)?\s*튀면\s*어떻게\s*(?:해야\s*)?(?:하나요|하죠)|"
    r"안전\s*이상(?:이|은)?\s*있는지(?:는)?\s*"
    r"(?:아직\s*)?확인\s*(?:못\s*했|하지\s*못했)(?:어요|습니다))(?=[.!?]|$)"
)


def _product(message: str) -> str | None:
    if not _INTAKE.search(message):
        return None
    # Start again after a product introduction even if an earlier prefix was rejected.
    text = re.sub(r"(?:제품은|제품이|건|물건은|쓰는|사용하는)\s+", ". ", message)
    candidates = set()
    for match in _TARGET.finditer(text):
        if _UNRELATED.search(match["name"]):
            continue
        # An unsafe candidate can still identify a second intake target.
        if _HAZARD_IN_NAME.search(match[0]):
            return None
        candidates.add(match["name"])
    return next(iter(candidates)) if len(candidates) == 1 else None


def _safety(message: str, name: str | None) -> str | None:
    # Never erase the service's existing high-confidence protection.
    if has_explicit_safety_issue(message):
        return "safety_issue"
    decision = route(message, name or "", signal=True, source=True)
    if (
        decision == "other"
        and name
        and re.search(
            r"(?:^|[.!?]\s*)(?:전원\s*)?(?:단자|본체|배터리|충전지|전선)에서\s*"
            r"불꽃(?:이|은)?\s*튀었(?:어요|습니다)(?=[.!]|$)",
            message,
        )
    ):
        return "safety_issue"
    if decision == "protect":
        return "safety_issue"
    if decision != "pass":
        return None
    if not name:
        return None
    remainder = message.replace(name, "", 1)
    remainder = re.sub(r"(?<=쓰는)\s+(?=[이가] )", " ", remainder)
    remainder = re.sub(r"^(?:을|를)\s*", "", remainder.strip())
    remainder = re.sub(r"(?<=\s)(?:을|를)\s+", " ", remainder)
    remainder = _QUESTION.sub("", remainder)
    negative = bool(_NO_ISSUE.search(remainder))
    remainder = _NO_ISSUE.sub("", remainder)
    clauses = re.split(r"[.!?]+", remainder)
    if any(part.strip() and not _INTAKE_ONLY.fullmatch(part.strip()) for part in clauses):
        return None
    return "no_safety_issue" if negative else "null"


def decide(message: str, *, product: bool, safety: bool) -> tuple[str | None, str | None]:
    """Return overrides only. None leaves the original value in place."""
    name = _product(message) if product or safety else None
    return name if product else None, _safety(message, name) if safety else None
