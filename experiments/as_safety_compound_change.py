"""Find the full subject of the first physical change in an anchored event."""

import re

from kiwipiepy import Kiwi, Token

from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_cross_clause_correction import (
    CORRECTION_START,
    corrected_air_outlet_source,
)
from experiments.as_safety_explicit_source import DirectSource
from experiments.as_safety_source_role import CHANGE_VERBS, SOURCE_UNKNOWN
from experiments.as_safety_wire_coordination import NOMINAL_TAGS, is_place_name

CHANGE_PREDICATE = re.compile(
    r"(?:부풀어(?:\s+올랐(?:는데|고|어요|습니다))?|부풀면서|부풀었(?:고|어요|습니다)"
    r"|(?:갈라지|녹|휘)(?:어|아|으면서|면서)|(?:갈라졌|녹았|휘었)(?:는데|고|어요|습니다)"
    r"|뜨거워(?:져|지면서|지며|졌어요|졌습니다)|과열(?:돼|되면서|되었어요|됐어요))"
    r"(?=\s|[,.?!。]|$)"
)
ASSERTION_DOUBT = re.compile(r"(?:것 같|다고 (?:생각|추정)|수도 있|확인하지 못|알 수 없)")
# Decline short matches ending before a modal or an unrecognized auxiliary.
UNVERIFIED_CONTINUATION = re.compile(r"\s+(?:보(?:이|였|인)|오[르를른]|올[라랐]|있|않|것 같)")
SAME_CLAUSE_CORRECTION = re.compile(rf"[\s,，]+{CORRECTION_START.pattern}")
DEGREE_MODIFIERS = {"갑자기", "심하게", "급격히", "많이"}
SUBJECT_TAGS = NOMINAL_TAGS | {"JKG"}
PHYSICAL_CHANGES = CHANGE_VERBS | {"뜨거워지", "과열"}


def subject_span(tokens: list[Token], predicate_index: int) -> tuple[int, int] | None:
    """Walk back from the verb to the complete nominal with its subject particle."""
    index = predicate_index - 1
    while index >= 0 and tokens[index].form in DEGREE_MODIFIERS:
        index -= 1
    if index < 1 or tokens[index].tag != "JKS":
        return None
    end = tokens[index].start
    index -= 1
    last = index
    while index >= 0 and tokens[index].tag in SUBJECT_TAGS:
        if tokens[index].form == "때" and index > 0 and tokens[index - 1].tag == "ETM":
            break
        index -= 1
    subject = tokens[index + 1 : last + 1]
    if not subject or subject[0].tag not in NOMINAL_TAGS or subject[-1].tag not in NOMINAL_TAGS:
        return None
    return subject[0].start, end


def first_change_subject(pair: FixedPair, kiwi: Kiwi) -> tuple[int, int] | None:
    event = pair.event
    clause = pair.clauses[event["clause_index"] - 1]
    start, end = event["start"], event["end"]
    tokens = kiwi.tokenize(clause)
    for index, token in enumerate(tokens):
        if token.start < start:
            continue
        if token.start >= end:
            break
        if token.form not in PHYSICAL_CHANGES:
            continue
        predicate = CHANGE_PREDICATE.match(clause, token.start)
        if not predicate:
            continue
        subject = subject_span(tokens, index)
        if (
            predicate.end() > end
            or subject is None
            or subject[0] > start
            or ASSERTION_DOUBT.search(clause, token.start, end)
            or UNVERIFIED_CONTINUATION.match(clause, predicate.end())
            or SAME_CLAUSE_CORRECTION.search(clause, predicate.end())
        ):
            return None
        return subject
    return None


def compound_change_source(pair: FixedPair, occurrence: str, kiwi: Kiwi) -> DirectSource | None:
    baseline = corrected_air_outlet_source(pair, occurrence, kiwi)
    if baseline is not None or occurrence != "observed":
        return baseline
    event, candidate = pair.event, pair.candidate
    index = event["clause_index"]
    if candidate.clause_index != index or candidate.start > event["start"]:
        return None
    if first_change_subject(pair, kiwi) != (candidate.start, candidate.end):
        return None
    if is_place_name(candidate.quote, pair.clauses) or any(
        SOURCE_UNKNOWN.search(clause) or CORRECTION_START.match(clause)
        for clause in pair.clauses[index:]
    ):
        return None
    return DirectSource(index, candidate.start, candidate.end, event["start"], event["end"])
