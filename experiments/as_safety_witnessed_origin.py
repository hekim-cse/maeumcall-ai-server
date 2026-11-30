"""Select an explicitly asserted origin inside a first-hand witness report."""

import re

from kiwipiepy import Kiwi

from experiments.as_safety_adjacent_pad_source import SEPARATE_EVENT, source_retracted
from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_explicit_source import DirectSource
from experiments.as_safety_modified_origin import (
    ORIGIN_MARKERS,
    conflicting_followup,
    contextual_prefix,
    modified_origin_source,
    origin_nominal,
)
from experiments.as_safety_temporal_action import TIME_PREFIX
from experiments.as_safety_wire_coordination import is_place_name

NOMINAL = r"[가-힣]+(?: [가-힣]+){0,6}"
MOTION = r"(?:연기가 (?:(?:새어 )?나오는|올라오는)|불꽃이 튀는)"
WITNESSED_EVENT = re.compile(
    rf"(?:{MOTION}|연기가 올라와 {NOMINAL}(?:으로|로) 퍼지는)"
    r" (?:걸|것을|것도) (?:봤어요|봤습니다|보았습니다)"
)
VANTAGE = re.compile(rf"(?:{NOMINAL} (?:앞|옆|뒤)에서 |{NOMINAL}에서 (?:살피다가|점검하던 중) )")
PLACEMENT = re.compile(r"(?:그 )?옆에 놓아 둔 ")
REFERRING_PART = re.compile(r"그 (?P<part>배기구|송풍구)")
MARK_ON_PART = re.compile(rf"(?P<origin>{NOMINAL})에 검은 자국이 있고,\s*")
PLURAL_PART = re.compile(r"(?:^| )(?:두|세|네|양쪽|양측|각|여러) ")
WITNESS_HEADS = frozenset({"연결부", "배기구"})
LATER_WITNESS_ORIGIN = re.compile(rf"(?:에서는|에서|로부터|으로부터) +{WITNESSED_EVENT.pattern}")


def witnessed_prefix(prefix: str, origin: str, kiwi: Kiwi) -> bool:
    if reference := REFERRING_PART.fullmatch(origin):
        mark = MARK_ON_PART.fullmatch(prefix)
        if mark is None:
            return False
        earlier_part = mark["origin"]
        head = reference["part"]
        return (
            earlier_part.split()[-1] == head
            and earlier_part.count(head) == 1
            and PLURAL_PART.search(earlier_part) is None
            and all(token.tag != "NR" for token in kiwi.tokenize(earlier_part))
        )
    separate = SEPARATE_EVENT.match(prefix)
    if separate:
        prefix = prefix[separate.end() :]
    if contextual_prefix(prefix):
        return True
    if time := TIME_PREFIX.match(prefix):
        prefix = prefix[time.end() :]
    return any(pattern.fullmatch(prefix) for pattern in (VANTAGE, PLACEMENT))


def witnessed_nominal(quote: str, *, has_previous_clause: bool, kiwi: Kiwi) -> bool:
    if REFERRING_PART.fullmatch(quote):
        quote = quote.removeprefix("그 ")
    if quote.rsplit(" ", 1)[-1] == "배터리함":
        # Kiwi can split the joined part name into 배터리 + verbal 함.
        # Validate the nominal base while preserving the complete original span.
        quote = quote.removesuffix("함")
    return origin_nominal(
        quote, has_previous_clause=has_previous_clause, kiwi=kiwi, extra_heads=WITNESS_HEADS
    )


def witnessed_origin_source(pair: FixedPair, occurrence: str, kiwi: Kiwi) -> DirectSource | None:
    baseline = modified_origin_source(pair, occurrence, kiwi)
    if baseline is not None or occurrence != "observed":
        return baseline
    event, candidate = pair.event, pair.candidate
    index, start, end = event["clause_index"], event["start"], event["end"]
    clause = pair.clauses[index - 1]
    if candidate.clause_index != index or not 0 <= candidate.start < candidate.end < start:
        return None
    gap = clause[candidate.end : start]
    if not gap.endswith(" ") or gap.rstrip() not in ORIGIN_MARKERS:
        return None
    if not WITNESSED_EVENT.fullmatch(event["quote"]) or clause[end:] not in {"", ".", "。"}:
        return None
    if not witnessed_prefix(clause[: candidate.start], candidate.quote, kiwi):
        return None
    if (
        not witnessed_nominal(candidate.quote, has_previous_clause=index > 1, kiwi=kiwi)
        or is_place_name(candidate.quote, pair.clauses)
        or source_retracted(pair, kiwi)
        or conflicting_followup(pair, kiwi)
        or any(
            LATER_WITNESS_ORIGIN.search(following) and not SEPARATE_EVENT.match(following)
            for following in pair.clauses[index:]
        )
    ):
        return None
    return DirectSource(index, candidate.start, candidate.end, start, end)
