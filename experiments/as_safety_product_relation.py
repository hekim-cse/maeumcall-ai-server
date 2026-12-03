"""Offline conditional B→A attribution from anchored product and source spans."""

import re
from dataclasses import dataclass

from experiments.as_safety_v2.quotes import anchor_span, split_clauses

# Conservative device vocabulary for this development diagnostic.
DEVICE_NAMES = frozenset(
    {
        "공기순환기",
        "제습기",
        "스피커",
        "게임기",
        "토스터",
        "그릴",
        "건조기",
        "공기청정기",
        "전기장판",
        "믹서기",
        "전동 칫솔",
        "냉장고",
        "커피머신",
        "헤어드라이어",
        "TV",
        "멀티탭",
        "게임패드",
        "세탁기",
        "전등",
        "가습기",
        "전기포트",
        "선풍기",
        "전기레인지",
        "청소기",
    }
)
BARE_PARTS = {"바닥 틈", "손잡이", "뒤쪽", "표면", "내부", "본체", "바닥", "손잡이 안쪽"}
OTHER_HOLDER = re.compile(r"(?P<holder>친구|동생|가족|지인)(?:의 |(?:가|이) 쓰는 )")
AMBIGUOUS_ADJACENCY = re.compile(r"(?:^| )(?:옆|근처|주변)(?:에|의|에서)? ")
REFERENCE = re.compile(r"^그 제품의 ")
OPERATION = re.compile(r"(?P<device>[가-힣]+)(?:을|를) 작동시키자")
AFFILIATION_UNKNOWN = re.compile(r"(?:포함된 것인지|어느 제품인지|다른 제품의 .*일 수도)")
TARGET_PREFIX = re.compile(r"^수리 맡길 ")
ACCESSORY = re.compile(r"^이 (?P<device>[가-힣]+)에 딸려 온 ")


@dataclass(frozen=True)
class RelationDecision:
    relation: str
    reason: str
    evidence: str


def names(text: str) -> set[str]:
    return {
        name
        for name in DEVICE_NAMES
        if re.search(
            rf"(?<![가-힣]){re.escape(name)}(?:[이가은는의을를에와과랑]|이랑|\s|$|[.,])", text
        )
    }


def owner_name(target: str) -> str:
    return TARGET_PREFIX.sub("", target)


def same_name(name: str, target: str) -> bool:
    return name == target or target.endswith(" " + name)


def decide(user_message: str, target: dict, event: dict, source: dict) -> RelationDecision:
    clauses = split_clauses(user_message)
    a, e, b = (
        anchor_span(span, clauses, field=field)
        for field, span in (("target", target), ("event", event), ("source", source))
    )
    if a is None or b is None or e is None:
        return RelationDecision("unknown", "missing_anchor", "")
    target_name = owner_name(a["quote"])
    source_quote = b["quote"]
    target_clause = clauses[a["clause_index"] - 1]
    source_clause = clauses[b["clause_index"] - 1]
    prefix = source_clause[: b["start"]]
    context = " ".join(clauses)
    if AFFILIATION_UNKNOWN.search(context):
        return RelationDecision("unknown", "explicit_affiliation_uncertainty", context)
    if (holder := OTHER_HOLDER.match(source_quote)) and (
        "같은 모델" in source_quote or names(source_quote)
    ):
        owner_context = target_clause[: a["end"]]
        target_holder = OTHER_HOLDER.search(owner_context)
        if target_holder is not None:
            if target_holder["holder"] != holder["holder"]:
                return RelationDecision("other", "distinct_holder", source_quote)
            if names(source_quote) == names(target_name) and names(target_name):
                return RelationDecision("current", "matching_named_holder", source_quote)
            return RelationDecision("unknown", "ambiguous_holder_context", source_quote)
        if re.search(r"(?:^| )(?:제|내) ", owner_context):
            return RelationDecision("other", "distinct_holder", source_quote)
        return RelationDecision("unknown", "ambiguous_holder_context", source_quote)
    if any(OTHER_HOLDER.search(part) for part in (prefix, target_clause)):
        return RelationDecision("unknown", "ambiguous_holder_context", source_clause)
    source_names = names(source_quote)
    distinct_names = {name for name in source_names if not same_name(name, target_name)}
    if (
        not distinct_names
        and not AMBIGUOUS_ADJACENCY.search(source_quote)
        and (
            source_quote == target_name
            or source_quote.startswith(target_name + "의 ")
            or (
                source_quote.startswith(target_name + " ")
                and source_quote.removeprefix(target_name + " ") == "물통"
            )
        )
    ):
        return RelationDecision("current", "explicit_named_product", source_quote)
    if source_quote.startswith("제 "):
        named = names(source_quote)
        if len(named) == 1 and same_name(next(iter(named)), target_name):
            return RelationDecision("current", "matching_named_holder", source_quote)
    if accessory := ACCESSORY.match(prefix):
        if same_name(accessory["device"], target_name):
            return RelationDecision("current", "explicit_accessory", prefix)
    operations = list(OPERATION.finditer(prefix)) if source_quote in BARE_PARTS else []
    if operations:
        operation = operations[-1]
        if prefix[operation.end() :].strip():
            return RelationDecision("unknown", "ambiguous_operation_context", prefix)
        relation = "current" if same_name(operation["device"], target_name) else "other"
        if relation == "current" or operation["device"] in DEVICE_NAMES:
            return RelationDecision(relation, "operated_product", operation[0])
    if (
        source_quote in BARE_PARTS
        and b["clause_index"] == a["clause_index"]
        and source_clause[a["end"] : b["start"]] == " 전원을 켜자 "
    ):
        return RelationDecision("current", "operated_product", prefix)
    if len(source_names) == 1:
        name = next(iter(source_names))
        if not same_name(name, target_name):
            return RelationDecision("other", "distinct_named_product", source_quote)
    if b["clause_index"] == a["clause_index"] + 1:
        competing_names = names(target_clause) | names(prefix)
        if all(same_name(name, target_name) for name in competing_names):
            if REFERENCE.match(source_quote):
                return RelationDecision(
                    "current", "single_preceding_product_reference", target_clause
                )
            if source_quote in BARE_PARTS:
                return RelationDecision("current", "adjacent_product_part_context", target_clause)
    return RelationDecision("unknown", "insufficient_affiliation_evidence", source_quote)
