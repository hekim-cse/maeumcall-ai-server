"""Conservative open-name relation extension for offline development."""

import re

from kiwipiepy import Kiwi

from experiments.as_safety_product_relation import RelationDecision, decide, owner_name
from experiments.as_safety_v2.quotes import anchor_span, split_clauses

# Product identity is drawn from the anchored target and local predicates.
# These are part/evidence boundaries, not a catalog of complete product names.
PART_END = re.compile(
    r"(?:부|구|판|선|모터|배터리|케이스|부분|옆면|뒷면|가장자리|뒤쪽|뒤|손잡이|단자)$"
)
UNCERTAIN_OWNER = re.compile(
    r"(?:어느 (?:장비|제품)에 속하는지|어느 쪽이었는지|연결된 것인지|어느 제품인지|포함된 것인지|다른 제품의 .*일 수도)"
)
ATTACHMENT = re.compile(r"(?P<owner>[가-힣 ]+?)(?:에 장착된|에 딸려 온) $")
ACTOR = re.compile(
    r"(?P<actor>[가-힣]+(?: [가-힣]+){0,5}?)(?:을|를) (?:작동시키자|사용하던 중|켰을 때) $"
)
PLACEMENT = re.compile(
    r"(?:옆에서 쓰던|옆에 둔|함께 보관하던|함께 넣어 둔|옆에서 충전하던|벽에 달린|그 옆의|같은 서랍의) $"
)
DISTINCT_OWNER = re.compile(r"(?:다른 (?:기기|장비)의 |다른 (?:기기|장비)에 딸려 온 )")
NOMINAL_TAGS = {"NNG", "NNP", "XSN", "NR", "JKG"}
NAMING_CONTEXT = re.compile(r"(?:수리 맡길|접수할|접수하려는|옆에 있던|오늘은) ")


def nominal(text: str, kiwi: Kiwi) -> bool:
    tokens = kiwi.tokenize(text)
    return bool(tokens) and all(token.tag in NOMINAL_TAGS for token in tokens)


def matches_name(mention: str, target: str) -> bool:
    return mention == target or target.endswith(" " + mention)


def strip_actor(text: str) -> str:
    return NAMING_CONTEXT.split(text)[-1].strip()


def part_phrase(text: str, kiwi: Kiwi) -> bool:
    return PART_END.search(text) is not None and nominal(text, kiwi)


def distinct_named_device(text: str, kiwi: Kiwi) -> bool:
    # A device-shaped nominal is accepted only with independent placement evidence.
    # Generic power/charging components are not independent devices by name alone.
    first = text.split("의 ", 1)[0]
    words = first.split()
    components = {"전동기", "발동기", "변압기", "충전기", "어댑터", "모듈", "패드", "배터리"}
    if len(words) < 2 or any(word in components for word in words):
        return False
    return nominal(first, kiwi) and (
        any(word.endswith(("기", "터")) and not word.endswith("배터리") for word in first.split())
        or any(word == "조명" for word in first.split())
    )


def open_decide(
    message: str, target: dict, event: dict, source: dict, kiwi: Kiwi
) -> RelationDecision:
    baseline = decide(message, target, event, source)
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
    # A comma-separated later event cannot inherit a previous event's owner.
    local_prefix = prefix.rsplit(",", 1)[-1].lstrip()
    earlier = " ".join(clauses[: b["clause_index"] - 1])
    head = product.split()[-1]
    if UNCERTAIN_OWNER.search(message):
        return RelationDecision("unknown", "explicit_affiliation_uncertainty", message)
    distinct_context = DISTINCT_OWNER.search(local_prefix)
    if DISTINCT_OWNER.match(quote) or (
        distinct_context is not None and distinct_context.end() == len(local_prefix)
    ):
        return RelationDecision("other", "explicit_distinct_owner", clause)
    if nominal(product, kiwi):
        for separator in ("의 ", " "):
            if quote.startswith(product + separator):
                remainder = quote[len(product + separator) :]
                if part_phrase(remainder, kiwi):
                    return RelationDecision("current", "anchored_product_part", quote)
    if attachment := ATTACHMENT.search(local_prefix):
        owner = attachment["owner"].strip().removeprefix("이 ")
        if matches_name(owner, product):
            return RelationDecision("current", "explicit_attachment", prefix)
    if head != product and quote.startswith((head + "의 ", head + " ")):
        remainder = quote[len(head) :].lstrip("의 ")
        if (earlier + " " + prefix).count(head) == 1 and part_phrase(remainder, kiwi):
            return RelationDecision("current", "unique_short_name", quote)
    if part_phrase(quote, kiwi):
        if operation := ACTOR.search(local_prefix):
            actor = strip_actor(operation["actor"]).removeprefix("이 ")
            # A generic demonstrative needs an immediately preceding,
            # unambiguous registration statement.
            registration = (
                rf"(?:고장 난 )?{re.escape(product)}(?:을|를) 접수하려고 (?:합니다|해요)[.。]?"
            )
            if (
                actor == "제품"
                and a["clause_index"] == b["clause_index"] - 1
                and re.fullmatch(registration, clauses[a["clause_index"] - 1])
            ):
                return RelationDecision("current", "explicit_operated_reference", prefix)
            if matches_name(actor, product):
                if actor == product or (earlier + " " + prefix).count(actor) == 2:
                    return RelationDecision("current", "explicit_operated_product", prefix)
                return RelationDecision("unknown", "ambiguous_operation_reference", prefix)
            if (
                " 이 " in actor
                and matches_name(actor.rsplit(" 이 ", 1)[-1], product)
                and (earlier + " " + prefix).count(head) == 2
            ):
                return RelationDecision("current", "explicit_operated_reference", prefix)
            if (
                a["clause_index"] > b["clause_index"]
                and actor.endswith(" " + product)
                and clauses[a["clause_index"] - 1].startswith("이 " + product)
            ):
                return RelationDecision("current", "later_explicit_reference", prefix)
            if "옆에 있던 " in local_prefix and nominal(actor, kiwi):
                return RelationDecision("other", "explicit_distinct_operation", prefix)
    if PLACEMENT.search(local_prefix) and distinct_named_device(quote, kiwi):
        return RelationDecision("other", "independent_placed_device", clause)
    return baseline
