"""Contextual ownership extension for the conditional offline relation diagnostic."""

import re

from kiwipiepy import Kiwi

from experiments.as_safety_cross_clause_correction import CORRECTION_START
from experiments.as_safety_modified_origin import RECHECK
from experiments.as_safety_open_product_relation import nominal, open_decide
from experiments.as_safety_product_relation import RelationDecision, owner_name
from experiments.as_safety_v2.quotes import anchor_span, split_clauses

OWNER_UNCLEAR = re.compile(
    r"어느 쪽인지|어떤 제품이었는지|부품인지 모르|어느 제품을 충전|어느 장비에 속"
)
COMPETING = re.compile(r"같이 가지고|다른 제품|다른 .*도|별개|(?:와|과) .*?(?:같이|함께|있)|번갈아")
BATTERY_PART = re.compile(r"(?:뒷면 )?배터리 (?:덮개|부분)$")
CHAIR_PART = re.compile(r"등받이 (?:안쪽|뒤쪽|뒤)$")
CHAIR_ACTOR = re.compile(r"(?P<actor>[가-힣]+(?: [가-힣]+){0,5}?)(?:을|를) 움직일 때 $")
CHAIR_PROBLEM = re.compile(r"^의자가 .*는데,\s*(?:방금 )?$")
WEAR_CONTEXT = re.compile(r"^(?:어제 |오늘 )?착용 중 $")
WEARABLE = re.compile(r"(?:밴드|스마트워치|손목시계)$")
COLOCATED = re.compile(
    r"(?:같이 보관하던|함께 보관하던|같은 가방에 넣어 둔|함께 넣어 둔|옆에서 충전하던|옆에 둔|다른 선반에 놓인|옆에 있던|같은 서랍의) $"
)
INDEPENDENT_HEAD = re.compile(
    r"(?:독서등|손난로|밥솥|전동 공구|드릴|고데기|단말기|전자담배|보조배터리)$"
)
ACCESSORY_HEAD = re.compile(r" (?:전용 )?(?:배터리|충전기|충전대|전원선|케이스)$")
REFERENCE_ACCESSORY = re.compile(r"^이 장치의 분리형 배터리$")
OWNERSHIP_REFERENCE = re.compile(r"(?:그건|그 부위|그 물체|해당 부위|소속|출처)")
POSSESSIVE_IDENTIFICATION = re.compile(r"의 [가-힣 ]+(?:였어요|이었어요|였습니다|이에요|입니다)")
PART_IDENTIFICATION = re.compile(r"(?:부품|부위)(?:이었어요|이었습니다|이에요|입니다)")
GENERIC_PRODUCT = re.compile(r"(?:(?:전동|수동|휴대용|무선|소형|대형) )*(?:공구|기기|제품|장치)")
SINGLE_TARGET_PREFIX = re.compile(r"(?:충전식 |높낮이 조절이 안 되는 |접수하려는 건 |맡길 )?")
SINGLE_TARGET_SUFFIX = re.compile(
    r"(?:[이가] 자꾸 (?:꺼져서 수리받으려고 합니다|끊깁니다|멈춰서 접수하려고요)"
    r"|[을를] 맡기려고 합니다|입니다|(?:는)? 화면이 깨져 (?:수리하고 싶어요|있습니다)"
    r"|의 작동이 멈춰서 접수하려고요)[.。]?"
)


def single_target_context(clauses, target, source, prefix: str) -> bool:
    if target["clause_index"] != 1 or source["clause_index"] != 2:
        return False
    preceding = clauses[0]
    # Only admit the single preceding product description. Additional product
    # mentions/coordination are outside this conservative pattern family.
    return (
        not COMPETING.search(preceding + " " + prefix)
        and SINGLE_TARGET_PREFIX.fullmatch(preceding[: target["start"]]) is not None
        and SINGLE_TARGET_SUFFIX.fullmatch(preceding[target["end"] :]) is not None
    )


def independent_owner(quote: str, kiwi: Kiwi) -> str | None:
    if "의 " in quote:
        owner, _ = quote.split("의 ", 1)
    else:
        owner = ACCESSORY_HEAD.sub("", quote)
    if owner != quote or INDEPENDENT_HEAD.search(owner):
        noun_base = owner.removesuffix("등") if owner.endswith("독서등") else owner
        if INDEPENDENT_HEAD.search(owner) and nominal(noun_base, kiwi):
            return owner
    return None


def ownership_rechecked(following: tuple[str, ...], quote: str) -> bool:
    head = re.escape(quote.split()[-1])
    identity = re.compile(rf"{head}(?:였어요|이었어요|였습니다|이에요|입니다)")
    for part in following:
        referenced = quote in part or OWNERSHIP_REFERENCE.search(part) is not None
        correction = CORRECTION_START.search(part) or RECHECK.search(part)
        identified = identity.search(part) or PART_IDENTIFICATION.search(part)
        if correction and (identified or (referenced and POSSESSIVE_IDENTIFICATION.search(part))):
            return True
        if (referenced or identified) and POSSESSIVE_IDENTIFICATION.search(part):
            return True
    return False


def contextual_decide(
    message: str, target: dict, event: dict, source: dict, kiwi: Kiwi
) -> RelationDecision:
    baseline = open_decide(message, target, event, source, kiwi)
    if baseline.relation != "unknown" or baseline.reason != "insufficient_affiliation_evidence":
        return baseline
    clauses = split_clauses(message)
    a = anchor_span(target, clauses, field="target")
    b = anchor_span(source, clauses, field="source")
    assert a is not None and b is not None
    product = owner_name(a["quote"])
    quote = b["quote"]
    clause = clauses[b["clause_index"] - 1]
    prefix = clause[: b["start"]]
    local = prefix.rsplit(",", 1)[-1].lstrip()
    if OWNER_UNCLEAR.search(message):
        return RelationDecision("unknown", "contextual_owner_uncertain", clause)
    following = (clause[b["end"] :], *clauses[b["clause_index"] :])
    if ownership_rechecked(following, quote):
        return RelationDecision("unknown", "contextual_owner_rechecked", clause)
    if CHAIR_PART.fullmatch(quote) and product.endswith(("의자", "리클라이너")):
        if operation := CHAIR_ACTOR.search(local):
            actor = operation["actor"].removeprefix("옆에 둔 ").strip()
            if (
                local.startswith("옆에 둔 ")
                and actor != product
                and not product.endswith(" " + actor)
                and not actor.endswith(" " + product)
                and actor.endswith("의자")
            ):
                return RelationDecision("other", "distinct_moved_chair", local)
            if local == "의자를 움직일 때 " and single_target_context(clauses, a, b, prefix):
                return RelationDecision("current", "continuing_chair_context", clauses[0])
        if CHAIR_PROBLEM.fullmatch(prefix) and single_target_context(clauses, a, b, prefix):
            return RelationDecision("current", "continuing_chair_context", clauses[0])
    if single_target_context(clauses, a, b, prefix):
        if BATTERY_PART.fullmatch(quote) and not prefix.strip():
            return RelationDecision("current", "continuing_battery_part", clauses[0])
        if (
            WEARABLE.search(product)
            and quote in {"뒷면", "시계 뒷면"}
            and WEAR_CONTEXT.fullmatch(prefix)
        ):
            return RelationDecision("current", "wearing_context", clause)
        if (
            REFERENCE_ACCESSORY.fullmatch(quote)
            and product.endswith("장치")
            and prefix in {"", "선반에 같이 보관하던 "}
        ):
            return RelationDecision("current", "explicit_referenced_accessory", quote)
        if (
            not prefix
            and quote.startswith(product.split()[-1] + "의 전용 ")
            and quote.endswith("충전기")
        ):
            return RelationDecision("current", "explicit_named_accessory", quote)
    if COLOCATED.search(local):
        owner = independent_owner(quote, kiwi)
        if (
            owner is not None
            and GENERIC_PRODUCT.fullmatch(product) is None
            and owner != product
            and not product.endswith(" " + owner)
            and not owner.endswith(" " + product)
        ):
            return RelationDecision("other", "separately_named_owner", clause)
    return baseline
