"""Select a later source only when a correction refers to the anchored event."""

import re
from dataclasses import dataclass
from functools import partial

from kiwipiepy import Kiwi

from experiments.as_safety_adjacent_pad_source import pad_nominal
from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_explicit_source import DirectSource
from experiments.as_safety_incomplete_action_source import DETECTORS as PREVIOUS
from experiments.as_safety_source_scope import PHYSICAL_HEADS, event_kinds
from experiments.as_safety_wire_coordination import NOMINAL_TAGS, is_place_name, wire_evidence

CORRECTION_LEAD = r"(?:다시 보니|다시 확인하니|정정하면|정확히는|사실은|알고 보니) "
FIRST_REFERENCE = r"(?:첫(?: 번째)?|처음(?:의)?)"
NOUN_PHRASE = r"[가-힣]+(?: [가-힣]+){0,6}"
DENIAL = rf"(?:{NOUN_PHRASE}(?:이|가|은|는) (?:아니라|아니고) )?"
ADJACENT = r"(?:(?:그 옆의|옆의|옆에 둔) )?"
PREDICATES = {
    "spark": ("불꽃", r"(?:튀었어요|튀었습니다|튄 불꽃이었어요)"),
    "smoke": ("연기", r"(?:나왔어요|나왔습니다|났어요|났습니다|나온 연기였어요)"),
}
CORRECTIONS = {
    kind: re.compile(
        rf"{CORRECTION_LEAD}(?:(?P<ref>그|{FIRST_REFERENCE}) {noun}(?:은|는) )?"
        rf"{DENIAL}{ADJACENT}(?P<source>{NOUN_PHRASE})(?:에서|로부터|으로부터) "
        rf"{predicate}[.。]?"
    )
    for kind, (noun, predicate) in PREDICATES.items()
}
CORRECTION_START = re.compile(CORRECTION_LEAD)


@dataclass(frozen=True)
class CorrectedSource(DirectSource):
    """Source offsets use clause_index. Event offsets use the original clause."""

    event_clause_index: int


def correction_span(pair: FixedPair, kiwi: Kiwi) -> tuple[int, re.Match[str] | None] | None:
    index = pair.event["clause_index"]
    kinds = event_kinds(kiwi.tokenize(pair.event["quote"]))
    if len(kinds) != 1:
        return None
    (kind,) = kinds
    pattern = CORRECTIONS.get(kind)
    if pattern is None:
        return None
    earlier_same = any(
        kind in event_kinds(kiwi.tokenize(clause)) for clause in pair.clauses[: index - 1]
    )
    intervening_same = False
    latest = None
    for clause_index, clause in enumerate(pair.clauses[index:], index + 1):
        match = pattern.fullmatch(clause)
        if match:
            explicitly_first = match["ref"] not in {None, "그"}
            if (explicitly_first and not earlier_same) or (
                not explicitly_first and not earlier_same and not intervening_same
            ):
                latest = clause_index, match
            elif match["ref"] == "그":
                # The correction may apply to this incident, but its referent is unclear.
                latest = clause_index, None
        elif kind in event_kinds(kiwi.tokenize(clause)):
            if CORRECTION_START.match(clause):
                if not earlier_same and not intervening_same:
                    latest = clause_index, None
            else:
                intervening_same = True
    return latest


def physical_source(quote: str, kiwi: Kiwi, *, allow_split_outlet: bool = False) -> bool:
    if pad_nominal(quote) or wire_evidence(quote, kiwi):
        return True
    tokens = kiwi.tokenize(quote)
    # Kiwi may split this registered part into 송 + 풍구. Require the
    # complete source quote to end with the original surface noun.
    return (
        bool(tokens)
        and all(token.tag in NOMINAL_TAGS for token in tokens)
        and (
            tokens[-1].form in PHYSICAL_HEADS
            or (allow_split_outlet and quote.rsplit(" ", 1)[-1] == "송풍구")
        )
    )


def corrected_source(
    pair: FixedPair, occurrence: str, kiwi: Kiwi, *, allow_split_outlet: bool = False
) -> DirectSource | None:
    baseline = PREVIOUS["incomplete_action"](pair, occurrence, kiwi)
    if occurrence != "observed" or (resolved := correction_span(pair, kiwi)) is None:
        return baseline
    index, match = resolved
    candidate = pair.candidate
    if (
        match is None
        or (candidate.clause_index, candidate.start, candidate.end)
        != (index, *match.span("source"))
        or candidate.quote != match["source"]
        or not physical_source(candidate.quote, kiwi, allow_split_outlet=allow_split_outlet)
        or is_place_name(candidate.quote, pair.clauses)
    ):
        return None
    event = pair.event
    return CorrectedSource(
        index, candidate.start, candidate.end, event["start"], event["end"], event["clause_index"]
    )


DETECTORS = {"baseline": PREVIOUS["incomplete_action"], "cross_clause_correction": corrected_source}

corrected_air_outlet_source = partial(corrected_source, allow_split_outlet=True)
