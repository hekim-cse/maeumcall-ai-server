"""Separate hazard recognition from attribution in the A/S route experiment."""

import re
from typing import Literal

from services.flow.service_workflow.safety import has_explicit_safety_issue

Decision = Literal["protect", "other", "uncertain", "pass"]

_ADDITIONAL = re.compile(
    r"불꽃(?:이|은)?\s*(?:(?:[한두세]|\d+)\s*번\s*)?"
    r"(?:튀었|튀고|튀는|번쩍이|보였|보입|발생했)"
    r"|(?:충전지|배터리|전지)(?:가|는|의)?\s*(?:가운데(?:가|부터)?\s*)?"
    r"(?:둥글게\s*솟|볼록해|부풀었|팽창했)"
)
_UNCERTAIN = re.compile(
    r"모르겠|확실하지|불분명|확인하지 못|어느 쪽|불꽃인지|(?:반짝|파란빛).{0,15}보"
)
_HAZARD_REFERENCE = re.compile(r"연기|불꽃|냄새|발열|뜨겁|팽창|부풀|반짝|파란빛")
_MANUAL_CITATION = re.compile(
    r"설명서(?:에는|에서|엔|에)[^.!?\n]*?(?:라고|다고)\s*(?:적혀|쓰여|나와|기재)"
)
_HYPOTHETICAL = re.compile(
    r"설명서(?:에|에는|엔|에서)|가정|예를 들|"
    r"(?:튀|나|부풀|뜨거워)(?:었|았)?(?:을 때|면|다면)|(?:나요|있나요)\s*\?"
)
_OTHER_PERSON = re.compile(
    r"(?:친구|지인|동료|가족|이웃|다른\s*사람|남)(?:의|이\s*쓰는|가\s*쓰는|이\s*사용하는|가\s*사용하는)\s*"
)
_CLAUSE_BREAK = re.compile(
    r"(?<=[.!?])\s*|\n+|(?:,|(?:(?<=고)|(?<=며)|(?<=는데)|(?<=지만))(?=\s))"
    r"(?!\s*(?:아주\s*|매우\s*|너무\s*)?"
    r"뜨(?:거워(?:집니다|졌어요|져요|요|서)|겁습니다)\s*(?=[.!]|$))\s*"
    # A missing space after a hazard verb must not split nouns such as 냉장고.
    r"|(?:(?<=나고)|(?<=나며)|(?<=튀고)|(?<=부풀고))(?=[가-힣]+에서)"
)
_REFERS_BACK = re.compile(r"^(?:그게|그것이|그\s*(?:제품|기기|물건)(?:이|가|는))\s*")
_LOCATION = re.compile(r"(?:옆|근처|사이|주변|쪽)(?:에|에서|의)?\s*$")
_NEARBY = re.compile(r"(?:옆|근처|주변)(?:에|에서)\s*(?:있던|있는|놓인|둔|놓아둔)\s*$")
_PART = re.compile(r"(?:본체|단자|충전대|충전기|배터리|충전지|조절기|케이블|전선|전원|기기|제품)")
_SOURCE = re.compile(r"^(.+?)(?:에서(?:도)?|(?:가|는)\s*(?:가운데|둥글게|볼록|부풀|팽창))")


def _owner(clause: str, product: str, *, separate_product: bool, confirmed: bool) -> Decision:
    """Use the source clause alone, never a product mention in a later sentence."""
    if not product.strip():
        return "uncertain"
    name = product.split()[-1]
    aliases = {name, product.strip()}
    if name.startswith("전자") and len(name) > 2:
        aliases.add(name[2:])
    match = _SOURCE.match(clause)
    subject = match[1] if match else clause
    if _UNCERTAIN.search(clause):
        return "uncertain"
    if _OTHER_PERSON.search(subject):
        return "other"
    if _LOCATION.search(subject):
        return "uncertain"
    for alias in aliases:
        found = re.search(rf"(?<![가-힣]){re.escape(alias)}", subject)
        if found:
            if _NEARBY.search(subject[: found.start()]):
                if confirmed:
                    return "protect"
                return "other" if separate_product else "uncertain"
            suffix = subject[found.end() :].strip()
            if re.match(r"(?:의\s*)?(?:옆|근처|주변|사이)", suffix):
                return (
                    "other"
                    if re.search(r"(?:둔|있는|있던|놓인|놓아둔)\s+\S+", suffix)
                    else "uncertain"
                )
            return "protect"
    if re.match(
        r"(?:이\s*)?(?:본체|기기|제품|배터리|충전지|전지)(?:가|는|의|\s|$)", subject
    ) or re.search(r"(?:멈췄는데|꺼졌는데|정지했는데)\s*본체가", subject):
        return "protect"
    if match or _PART.search(subject):
        return "other"
    return "uncertain"


def decide(message: str, product: str, *, signal: bool, source: bool) -> Decision:
    """Preserve the original detector in baseline and isolate each intervention."""
    if not source:
        if has_explicit_safety_issue(message):
            return "protect"
        if not signal:
            return "pass"
    candidates = set()
    # Identical product names can describe two devices, e.g. a nearby speaker and mine.
    own_product = (
        re.compile(rf"(?:제|저희|제가 쓰는)\s*{re.escape(product.split()[-1])}")
        if product.strip()
        else None
    )
    # Remove only the quoted span before splitting. A separate report can follow it.
    text = _MANUAL_CITATION.sub(" ", message) if source else message
    clauses = [part.strip() for part in _CLAUSE_BREAK.split(text) if part.strip()]
    for index, clause in enumerate(clauses):
        original = has_explicit_safety_issue(clause)
        additional = signal and _ADDITIONAL.search(clause) and not _HYPOTHETICAL.search(clause)
        if not original and not additional:
            continue
        if not source:
            return "protect"
        if _HYPOTHETICAL.search(clause):
            continue
        # A direct identification in the next clause refers to the same device.
        following = clauses[index + 1] if index + 1 < len(clauses) else ""
        reference = _REFERS_BACK.match(following)
        mention = (
            own_product.match(following, reference.end()) if own_product and reference else None
        )
        # Only the final clause may end without punctuation. A comma can
        # introduce a confirmation question, so the preceding clause is insufficient.
        ending = (
            r"(?:입니다|예요|이에요|죠)[.!]?"
            if index + 2 == len(clauses)
            else r"(?:입니다|예요|이에요|죠)[.!]"
        )
        confirmed = bool(mention and re.fullmatch(ending, following[mention.end() :]))
        separate = bool(
            own_product
            and any(
                own_product.search(part)
                for i, part in enumerate(clauses)
                if i != index and not _REFERS_BACK.match(part)
            )
        )
        candidates.add(_owner(clause, product, separate_product=separate, confirmed=confirmed))
    if "protect" in candidates:
        return "protect"
    if source and _HAZARD_REFERENCE.search(text) and _UNCERTAIN.search(text):
        return "uncertain"
    if "uncertain" in candidates:
        return "uncertain"
    return "other" if "other" in candidates else "pass"
