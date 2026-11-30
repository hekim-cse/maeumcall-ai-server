"""Identify a complete origin phrase at a directly asserted smoke or spark event."""

import re
from itertools import pairwise

from kiwipiepy import Kiwi

from experiments.as_safety_adjacent_pad_source import SEPARATE_EVENT, source_retracted
from experiments.as_safety_atomic_edges_v12.pair_contract import FixedPair
from experiments.as_safety_compound_change import compound_change_source
from experiments.as_safety_cross_clause_correction import CORRECTION_START
from experiments.as_safety_explicit_source import DirectSource
from experiments.as_safety_source_scope import PHYSICAL_HEADS, event_kinds, unresolved_on_same_event
from experiments.as_safety_temporal_action import TIME_PREFIX
from experiments.as_safety_wire_coordination import NOMINAL_TAGS, is_place_name

ORIGIN_MARKERS = {"에서", "에서는", "로부터", "으로부터"}
FINAL = r"(?:어요|습니다)"
OBSERVED_EVENT = re.compile(
    rf"(?:(?:작은 |큰 |짧은 )?불꽃이 (?:바깥으로 )?튀었{FINAL}"
    rf"|(?:(?:탄 |매캐한 )?냄새와 )?연기가 (?:났(?:{FINAL}|지만)|나서))"
)
FOLLOW_UP = re.compile(rf" (?:바로 )?(?:전원을 )?(?:껐|뺐|차단했){FINAL}[.。]?")
CONTRAST_REPORT = re.compile(
    rf",\s*(?P<target>(?:[가-힣]+ ){{0,12}}[가-힣]+?)(?:에서는|에서|은|는) "
    rf"(?:(?P<negated>(?:연기(?:나 열감)?이 없었|연기가 나지 않았){FINAL})"
    rf"|{OBSERVED_EVENT.pattern})[.。]?"
)
EARLIER_SEGMENT = re.compile(r"(?:멈추는데|연기가 났지만)$")
PREPARATION = re.compile(r"(?:[가-힣]+(?:을|를) (?:움직이다가|데우다가)|요리하다가) ")
STORAGE = re.compile(
    r"(?:[가-힣]+(?: [가-힣]+){0,3}(?:에서|에) )?"
    r"(?:(?:같이 |함께 )?보관하던|(?:세워 )?둔|있던) "
)
STORAGE_POSSESSIVE = re.compile(r"(?:같은 서랍|보관장 안|다른 선반)의 ")
PART_POINT = re.compile(r"(?:^| )(등받이|손잡이) (?:뒤|뒤쪽|안쪽|바깥쪽)$")
ORIGIN_HEADS = PHYSICAL_HEADS | {"전원선", "충전대", "손잡이"}
PART_REFERENCE = "그 제품의 "
LATER_ORIGIN = re.compile(
    r"(?:에서(?:는)?|로부터|으로부터) +(?:[가-힣]+ ){0,5}(?:튀었|났|나왔|나서)"
)
RECHECK = re.compile(r"(?:(?:나중에|이후에|다시) )?확인해 ?보니(?:까)? ")
DEMONSTRATIVE = re.compile(r"^(?:그|이) ")


def contextual_prefix(prefix: str) -> bool:
    earlier, comma, tail = prefix.rpartition(",")
    if comma:
        if not EARLIER_SEGMENT.search(earlier.rstrip()):
            return False
        prefix = tail.lstrip()
    if time := TIME_PREFIX.match(prefix):
        prefix = prefix[time.end() :]
    return not prefix or any(
        pattern.fullmatch(prefix) for pattern in (PREPARATION, STORAGE, STORAGE_POSSESSIVE)
    )


def observed_report(event: str, suffix: str, origin: str) -> bool:
    if not OBSERVED_EVENT.fullmatch(event):
        return False
    if event.endswith("지만"):
        contrast = CONTRAST_REPORT.fullmatch(suffix)
        if not contrast:
            return False
        target = contrast["target"]
        target_name = DEMONSTRATIVE.sub("", target)
        origin_name = DEMONSTRATIVE.sub("", origin)
        same_origin = (
            target_name == origin_name
            or target_name.endswith(f" {origin_name}")
            or origin_name.endswith(f" {target_name}")
            or target in {"거기", "그곳", "이곳", "그 제품", "이 제품", "같은 곳"}
        )
        return not (contrast["negated"] and same_origin)
    if event.endswith("나서"):
        return FOLLOW_UP.fullmatch(suffix) is not None
    return suffix in {"", ".", "。"}


def origin_nominal(
    quote: str,
    *,
    has_previous_clause: bool,
    kiwi: Kiwi,
    extra_heads: frozenset[str] = frozenset(),
) -> bool:
    if quote.startswith(PART_REFERENCE):
        if not has_previous_clause or not PART_POINT.search(quote):
            return False
        quote = quote.removeprefix(PART_REFERENCE)
    tokens = kiwi.tokenize(quote)
    return (
        bool(tokens)
        and tokens[0].tag in NOMINAL_TAGS
        and all(
            token.tag in NOMINAL_TAGS
            # 작업등 can be split at 등, but spaced 등 is a list marker.
            or (token.form == "등" and token.tag == "NNB" and previous.end == token.start)
            for previous, token in pairwise(tokens)
        )
        and (
            quote.split()[-1] in ORIGIN_HEADS | extra_heads or PART_POINT.search(quote) is not None
        )
    )


def conflicting_followup(pair: FixedPair, kiwi: Kiwi) -> bool:
    event = pair.event
    following = pair.clauses[event["clause_index"] :]
    kinds = event_kinds(kiwi.tokenize(event["quote"]))
    return unresolved_on_same_event(following, kinds, kiwi) or any(
        CORRECTION_START.match(clause)
        or RECHECK.match(clause)
        or (
            not SEPARATE_EVENT.match(clause)
            and LATER_ORIGIN.search(clause)
            and not kinds.isdisjoint(event_kinds(kiwi.tokenize(clause)))
        )
        for clause in following
    )


def modified_origin_source(pair: FixedPair, occurrence: str, kiwi: Kiwi) -> DirectSource | None:
    baseline = compound_change_source(pair, occurrence, kiwi)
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
    if not observed_report(event["quote"], clause[end:], candidate.quote) or not contextual_prefix(
        clause[: candidate.start]
    ):
        return None
    if not origin_nominal(candidate.quote, has_previous_clause=index > 1, kiwi=kiwi):
        return None
    if (
        is_place_name(candidate.quote, pair.clauses)
        or source_retracted(pair, kiwi)
        or conflicting_followup(pair, kiwi)
    ):
        return None
    return DirectSource(index, candidate.start, candidate.end, start, end)
