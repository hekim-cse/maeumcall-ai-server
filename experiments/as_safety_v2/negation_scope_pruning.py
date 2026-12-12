"""Compact, source-only proposal ranking for fixed-anchor scope development.

The corrected morphology_w8 inventory supplies *all* coordinates. E keeps
its historical ordering; C either keeps historical order or groups candidate
boundary alternatives by a factuality-like morphology pivot (falling back to
the terminal raw word). A group denotes nearby source alternatives, not a
semantic cue or relation. No labels, risk judgments, or model responses enter
this module. All groups remain clause-local and are never linked transitively
through arbitrary span overlaps.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from itertools import islice

from kiwipiepy import Kiwi

from experiments.as_safety_v2 import negation_scope_candidates as historical
from experiments.as_safety_v2.negation_scope_candidates_v2 import generate_scope_candidates
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

STRATEGIES = ("original_rank", "cue_aware_grouping")
CORE_BUDGETS = (8, 16)
CUE_BUDGETS = (16, 32)
WINDOW_TOKENS = 8
PIVOT_ROUND = 3

# Broad Korean grammatical and lexical signals for proposal ranking only. They
# intentionally include polysemous words (e.g. 수리, 확인) because a cue may be
# mentioned without the intended factuality relation. They are not hazard- or
# cohort-specific heads, and no marker alone establishes a cue kind or status.
_NEGATION_ADVERBS = {"안", "못"}
_NEGATION_PREDICATES = {"않", "없", "아니", "말", "못하"}
_CONDITIONAL_ENDINGS = {"면", "으면", "다면", "라면", "거든", "더라면"}
_INTERROGATIVE_ENDINGS = {
    "나요",
    "습니까",
    "ᆸ니까",
    "을까요",
    "ᆯ까요",
    "까요",
    "는가",
    "은가",
    "ᆫ가",
    "인가요",
    "니",
}
_UNCERTAIN_ENDINGS = {"는지", "은지", "ᆫ지", "인지", "을지", "ᆯ지"}
_CONDITIONAL_LEXICAL = {"만약", "가정", "가능", "추후", "향후", "나중", "수"}
_UNCERTAIN_LEXICAL = {"모르", "확실", "혹시", "아마", "의심", "추측", "여부", "확인", "궁금하"}
_RESOLUTION_LEXICAL = {"해결", "사라지", "없어지", "복구", "정상", "완료", "수리", "고치", "멈추"}

Coordinate = tuple[int, int, int]


@dataclass(frozen=True)
class CueGroup:
    """An exact raw source-word interval used to group boundary alternatives."""

    id: str
    clause_index: int
    start: int
    end: int
    origin: str
    signals: tuple[str, ...]


@dataclass(frozen=True)
class PrunedScopeInventory:
    """Reordered full inventory, bounded visible prefixes, and grouping audit."""

    inventory: historical.ScopeCandidateInventory
    cue_groups: dict[str, str]
    strategy: str
    max_core_candidates: int
    max_cue_candidates: int
    group_metadata: tuple[CueGroup, ...]
    generated_cue_groups: dict[str, str]


@dataclass(frozen=True)
class _Word:
    clause_index: int
    start: int
    end: int
    trimmed_start: int
    trimmed_end: int
    markers: tuple[tuple[int, int, str], ...]

    @property
    def key(self) -> Coordinate:
        return self.clause_index, self.start, self.end

    @property
    def signals(self) -> tuple[str, ...]:
        return tuple(sorted({signal for _, _, signal in self.markers}))

    def contains_marker(self, candidate: SourceCandidate) -> bool:
        return any(
            candidate.start <= start < end <= candidate.end for start, end, _ in self.markers
        )


def _morphology_signals(form: str, tag: str) -> tuple[str, ...]:
    tag = tag.split("-", 1)[0]
    signals = []
    if (tag == "MAG" and form in _NEGATION_ADVERBS) or (
        tag.startswith("V") and form in _NEGATION_PREDICATES
    ):
        signals.append("negation_like")
    if (tag == "EC" and form in _CONDITIONAL_ENDINGS) or (
        historical._lexical(tag) and form in _CONDITIONAL_LEXICAL
    ):
        signals.append("conditional_like")
    if tag == "EF" and form in _INTERROGATIVE_ENDINGS:
        signals.append("question_like")
    if (tag == "EC" and form in _UNCERTAIN_ENDINGS) or (
        historical._lexical(tag) and form in _UNCERTAIN_LEXICAL
    ):
        signals.append("uncertainty_like")
    if historical._lexical(tag) and form in _RESOLUTION_LEXICAL:
        signals.append("resolution_like")
    return tuple(signals)


def _words(clauses: tuple[str, ...], kiwi: Kiwi) -> tuple[tuple[_Word, ...], ...]:
    words_by_clause = []
    for clause_index, clause in enumerate(clauses, 1):
        raw = tuple((word.start(), word.end()) for word in re.finditer(r"\S+", clause))
        # Keep detached punctuation in width measurement. It cannot become a
        # lexical pivot or terminal candidate endpoint under the V2 policy.
        words = [(start, end, *historical._trim(clause, start, end)) for start, end in raw]
        markers = defaultdict(set)
        for token in kiwi.tokenize(clause):
            start, end = token.start, token.start + token.len
            if not 0 <= start <= end <= len(clause):
                raise ValueError("Kiwi offset outside source")
            if start == end:
                continue
            signals = _morphology_signals(token.form, token.tag)
            # Group with the enclosing raw word only. Nothing is normalized,
            # and a rare token crossing whitespace is not a lexical pivot.
            if signals:
                for word_start, word_end, trim_start, trim_end in words:
                    if trim_start <= start < end <= trim_end:
                        markers[(word_start, word_end)].update(
                            (start, end, signal) for signal in signals
                        )
                        break
        # An explicit source question mark is a proposal signal, not a status.
        # Attach it to the final nonpunctuation raw word rather than making
        # punctuation itself a possible span anchor.
        if clause.endswith(("?", "？")):
            for word_start, word_end, trim_start, trim_end in reversed(words):
                if trim_start < trim_end:
                    markers[(word_start, word_end)].add((trim_start, trim_end, "question_like"))
                    break
        words_by_clause.append(
            tuple(
                _Word(
                    clause_index,
                    start,
                    end,
                    trim_start,
                    trim_end,
                    tuple(sorted(markers[(start, end)])),
                )
                for start, end, trim_start, trim_end in words
            )
        )
    return tuple(words_by_clause)


def _group_word(candidate: SourceCandidate, words: tuple[_Word, ...]) -> _Word:
    applicable = [
        (end, start, word.start, word)
        for word in words
        for start, end, _ in word.markers
        if candidate.start <= start < end <= candidate.end
    ]
    if applicable:
        # Every boundary alternative belongs to exactly one pivot: the
        # rightmost fully contained marker (ties resolved by source position).
        # This is NOT a transitive merge of overlapping candidate spans.
        return max(applicable, key=lambda match: match[:3])[3]
    for word in reversed(words):
        if word.trimmed_start < candidate.end and candidate.start < word.trimmed_end:
            if word.trimmed_start < word.trimmed_end:
                return word
    raise ValueError("candidate has no intersecting source word")


def _round_robin(groups: Iterable[Iterable[SourceCandidate]]) -> Iterable[SourceCandidate]:
    active = [iter(group) for group in groups]
    while active:
        keep = []
        for group in active:
            candidate = next(group, None)
            if candidate is not None:
                yield candidate
                keep.append(group)
        active = keep


def _width(candidate: SourceCandidate, words: tuple[_Word, ...]) -> int:
    return sum(word.start < candidate.end and candidate.start < word.end for word in words)


def _group_alternatives(
    candidates: list[SourceCandidate], word: _Word, words: tuple[_Word, ...], rank: dict[str, int]
) -> tuple[SourceCandidate, ...]:
    """Round-robin across widths inside one pivot's boundary alternatives."""
    starts = {w.trimmed_start for w in words if w.trimmed_start < w.trimmed_end}
    ends = {w.trimmed_end for w in words if w.trimmed_start < w.trimmed_end}
    buckets = defaultdict(list)
    for candidate in candidates:
        buckets[_width(candidate, words)].append(candidate)

    def quality(candidate):
        return (
            not word.contains_marker(candidate) if word.markers else False,
            not (candidate.start <= word.trimmed_start and word.trimmed_end <= candidate.end),
            abs(candidate.end - word.trimmed_end),
            candidate.start not in starts,
            candidate.end not in ends,
            rank[candidate.id],
        )

    for bucket in buckets.values():
        bucket.sort(key=quality)
    return tuple(_round_robin(buckets[width] for width in sorted(buckets)))


def _group_priority(word: _Word, anchor: Coordinate):
    distance = (
        max(anchor[1] - word.end, word.start - anchor[2], 0)
        if word.clause_index == anchor[0]
        else 0
    )
    return abs(word.clause_index - anchor[0]), distance, word.key


def _diverse_order(by_word, word_lookup, words_by_clause, original_rank, anchor):
    """Allocate three marked-pivot variants per one unmarked fallback variant.

    Inside each stratum, cycle through groups, taking one width-diverse
    alternative at a time. The fixed 3:1 proposal bias keeps unmarked source
    evidence available instead of requiring a lexicon match. If a stratum
    exhausts, use the other; every generated coordinate remains auditable.
    """
    marked, fallback = [], []
    for key in sorted(by_word, key=lambda key: _group_priority(word_lookup[key], anchor)):
        word = word_lookup[key]
        alternatives = _group_alternatives(
            by_word[key], word, words_by_clause[word.clause_index - 1], original_rank
        )
        (marked if word.markers else fallback).append(alternatives)
    marked, fallback = _round_robin(marked), _round_robin(fallback)
    while True:
        block = [*islice(marked, PIVOT_ROUND), *islice(fallback, 1)]
        if not block:
            return
        yield from block


def prune_scope_candidates(
    message: str,
    coordinate: object,
    *,
    max_core_candidates: int = 16,
    max_cue_candidates: int = 32,
    strategy: str = "cue_aware_grouping",
    kiwi: Kiwi | None = None,
) -> PrunedScopeInventory:
    """Generate two compact rankings under a fixed, source-only grouping policy."""
    if type(strategy) is not str or strategy not in STRATEGIES:
        raise ValueError("unknown scope pruning strategy")
    if type(max_core_candidates) is not int or max_core_candidates not in CORE_BUDGETS:
        raise ValueError("scope core pruning budget must be 8 or 16")
    if type(max_cue_candidates) is not int or max_cue_candidates not in CUE_BUDGETS:
        raise ValueError("scope cue pruning budget must be 16 or 32")
    kiwi = kiwi if kiwi is not None else historical._default_kiwi()
    inventory = generate_scope_candidates(
        message,
        coordinate,
        mode="morphology",
        kiwi=kiwi,
        max_window_tokens=WINDOW_TOKENS,
        max_core_candidates=max_core_candidates,
        max_cue_candidates=max_cue_candidates,
    )
    clauses = split_clauses(message)
    words = _words(clauses, kiwi)
    word_lookup, by_word, coordinate_to_group_key = {}, defaultdict(list), {}
    original_rank = {c.id: rank for rank, c in enumerate(inventory.generated_cues)}
    for candidate in inventory.generated_cues:
        word = _group_word(candidate, words[candidate.clause_index - 1])
        by_word[word.key].append(candidate)
        word_lookup[word.key] = word
        coordinate_to_group_key[(candidate.clause_index, candidate.start, candidate.end)] = word.key
    group_ids = {key: f"G{index:03}" for index, key in enumerate(sorted(by_word), 1)}
    group_metadata = tuple(
        CueGroup(
            gid,
            *key,
            "cue_pivot" if word_lookup[key].markers else "terminal_token",
            word_lookup[key].signals,
        )
        for key, gid in group_ids.items()
    )
    if strategy == "original_rank":
        ordered = inventory.generated_cues
    else:
        ordered = tuple(
            _diverse_order(by_word, word_lookup, words, original_rank, inventory.coordinate)
        )
    generated_cues = tuple(replace(c, id=f"C{index:03}") for index, c in enumerate(ordered, 1))
    if len(generated_cues) != len(inventory.generated_cues):
        raise ValueError("pruning ranking lost generated candidates")
    compact = replace(
        inventory, generated_cues=generated_cues, cues=generated_cues[:max_cue_candidates]
    )
    generated_cue_groups = {
        c.id: group_ids[coordinate_to_group_key[(c.clause_index, c.start, c.end)]]
        for c in generated_cues
    }
    return PrunedScopeInventory(
        compact,
        {c.id: generated_cue_groups[c.id] for c in compact.cues},
        strategy,
        max_core_candidates,
        max_cue_candidates,
        group_metadata,
        generated_cue_groups,
    )
