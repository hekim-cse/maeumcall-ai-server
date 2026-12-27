"""Experimental first-turn evidence overrides for empty A/S intake states."""

import re

from experiments.release_schema_constraint.as_safety_route_policy import decide as route
from services.flow.service_workflow.safety import has_explicit_safety_issue

# Capture the source span before an intake verb, after a target introduction,
# or as the subject of a reported malfunction. Conflicting spans are ambiguous.
_INTAKE = re.compile(r"(?:A\s*/\s*S|수리|점검|접수|고장|정비)", re.IGNORECASE)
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
_POSSIBLE_HAZARD = re.compile(
    r"연기|불꽃|스파크|화재|폭발|발열|과열|열이|뜨거|뜨겁|탄\s*내|냄새|"
    r"부풀|팽창|볼록|누출|누액|액체|새고|누전|감전|타는|타버|그을|안전|위험|"
    r"불이|불났|화상|전기가\s*통|전기가\s*올|녹았|녹아|터졌|터지|"
    r"충격|쇼트|연소|뜨끈|달아올|지직|찌릿|솟았|갈라졌|찢어|파손|누수|변형"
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
    candidates = {
        match["name"] for match in _TARGET.finditer(text) if not _UNRELATED.search(match["name"])
    }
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
    if _NO_ISSUE.search(message):
        return (
            "no_safety_issue" if not _POSSIBLE_HAZARD.search(_NO_ISSUE.sub("", message)) else None
        )
    # Unrecognized risk language stays with the original classifier.
    if _POSSIBLE_HAZARD.search(_QUESTION.sub("", message)):
        return None
    return "null" if _INTAKE.search(message) else None


def decide(message: str, *, product: bool, safety: bool) -> tuple[str | None, str | None]:
    """Return overrides only. None leaves the original value in place."""
    name = _product(message) if product or safety else None
    return name if product else None, _safety(message, name) if safety else None
