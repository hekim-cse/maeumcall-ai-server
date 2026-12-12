"""Source-only boundary inventories for fixed-anchor scope development.

The two proposal strategies are surface windows from the existing lattice and
windows whose endpoints come from Kiwi's original-source offsets. Their union
adds no gold or normalized text. The same deterministic bounded ranking is used
for each strategy so generation loss and budget loss can be audited separately.
No candidate asserts that a risk, factuality cue or relation actually exists.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import version
from typing import Literal

from kiwipiepy import Kiwi

from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_diagnostic import _source_coordinate
from experiments.as_safety_v2.source_lattice import SourceCandidate, generate_source_lattice

MODES = ("surface", "morphology", "union")
KIWI_VERSION = "0.23.2"
KIWI_MODEL_VERSION = "0.23.0"
MAX_WINDOW_TOKENS = 8
MAX_CORE_CANDIDATES = 32
MAX_CUE_CANDIDATES = 80
_EDGE_PUNCTUATION = ".,!?。！？;:()[]{}\"'“”‘’"

Coordinate = tuple[int, int, int]


@dataclass(frozen=True)
class ScopeCandidateInventory:
    """IDs are rank-based and unchanged when only the retained cap changes."""

    source_sha256: str
    coordinate: Coordinate
    mode: str
    core: tuple[SourceCandidate, ...]
    cues: tuple[SourceCandidate, ...]
    generated_core: tuple[SourceCandidate, ...]
    generated_cues: tuple[SourceCandidate, ...]


@dataclass(frozen=True)
class _ClauseBoundaries:
    words: tuple[tuple[int, int], ...]
    starts: frozenset[int]
    ends: frozenset[int]
    lexical_starts: frozenset[int]
    lexical_ends: frozenset[int]
    predicate_starts: frozenset[int]
    predicate_ends: frozenset[int]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_kiwi_versions() -> None:
    if version("kiwipiepy") != KIWI_VERSION or version("kiwipiepy_model") != KIWI_MODEL_VERSION:
        raise ValueError("Kiwi or model version differs")


@lru_cache(maxsize=1)
def _default_kiwi() -> Kiwi:
    return Kiwi(num_workers=1)


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and (text[start].isspace() or text[start] in _EDGE_PUNCTUATION):
        start += 1
    while start < end and (text[end - 1].isspace() or text[end - 1] in _EDGE_PUNCTUATION):
        end -= 1
    return start, end


def _lexical(tag: str) -> bool:
    return tag.startswith(("NN", "V")) or tag in {
        "NP",
        "NR",
        "SL",
        "SH",
        "SN",
        "XR",
        "XSN",
        "XSV",
        "XSA",
        "MAG",
        "MAJ",
        "MM",
    }


def _predicate_start(tag: str) -> bool:
    return tag.startswith("V") or tag in {"XR", "MAG", "MAJ", "XSV", "XSA"}


def _predicate_end(tag: str) -> bool:
    return _predicate_start(tag) or tag.startswith("E")


def _boundaries(clause: str, kiwi: Kiwi) -> _ClauseBoundaries:
    words = tuple(
        bounds
        for word in re.finditer(r"\S+", clause)
        if (bounds := _trim(clause, word.start(), word.end()))[0] < bounds[1]
    )
    starts, ends, lexical_starts, lexical_ends, predicate_starts, predicate_ends = (
        set() for _ in range(6)
    )
    for token in kiwi.tokenize(clause):
        start, end = token.start, token.start + token.len
        if not 0 <= start <= end <= len(clause):
            raise ValueError("Kiwi offset outside source")
        if start == end:
            # A zero-width analyzer token contributes no extractable substring.
            continue
        if token.tag.startswith("S") and token.tag not in {"SL", "SH", "SN"}:
            continue
        starts.add(start)
        ends.add(end)
        if _lexical(token.tag):
            lexical_starts.add(start)
            lexical_ends.add(end)
        if _predicate_start(token.tag):
            predicate_starts.add(start)
        if _predicate_end(token.tag):
            predicate_ends.add(end)
    return _ClauseBoundaries(
        words,
        frozenset(starts),
        frozenset(ends),
        frozenset(lexical_starts),
        frozenset(lexical_ends),
        frozenset(predicate_starts),
        frozenset(predicate_ends),
    )


def _morphology_spans(
    clauses: tuple[str, ...], bounds: tuple[_ClauseBoundaries, ...], width: int
) -> set[Coordinate]:
    """Pair original-source endpoints; never splice normalized morpheme forms.

    Kiwi morphemes can overlap (e.g. a conjugated syllable may also be an
    ending). Both endpoints remain candidates only if they are real, nonempty
    source slices. We do not search inside a normalized token form to invent a
    boundary the analyzer did not return. Each window touches at most `width`
    whitespace tokens, just as the surface comparison does.
    """
    coordinates: set[Coordinate] = set()
    for clause_index, (clause, boundary) in enumerate(zip(clauses, bounds, strict=True), 1):
        starts = tuple(
            sorted(pos for pos in boundary.starts if start <= pos < end)
            for start, end in boundary.words
        )
        ends = tuple(
            sorted(pos for pos in boundary.ends if start < pos <= end)
            for start, end in boundary.words
        )
        for left in range(len(boundary.words)):
            for right in range(left, min(left + width, len(boundary.words))):
                for start in starts[left]:
                    for end in ends[right]:
                        if start >= end:
                            continue
                        if _trim(clause, start, end) != (start, end):
                            continue
                        coordinates.add((clause_index, start, end))
    return coordinates


def _core_rank(span: Coordinate, anchor: Coordinate, b: _ClauseBoundaries) -> tuple:
    _, start, end = span
    # Prefer a plausible lexical ending and retain source prefixes of the
    # fixed candidate. Internal starts are still allowed. For equal rank use
    # larger spans first to preserve event context, then source order.
    return (
        end not in b.lexical_ends,
        start != anchor[1],
        start not in b.lexical_starts,
        -(end - start),
        start,
        end,
    )


def _cue_rank(span: Coordinate, b: _ClauseBoundaries, anchor: Coordinate) -> tuple:
    clause_index, start, end = span
    word_starts = {s for s, _ in b.words}
    word_ends = {e for _, e in b.words}
    # A predicate/adverbial start and grammatical or predicate end are broad
    # syntactic signals only; never filter by a handpicked factuality lexicon.
    # Complete whitespace boundaries are also prioritized over arbitrary
    # internal slices. The ranking is identical for all generation modes.
    distance = max(anchor[1] - end, start - anchor[2], 0) if clause_index == anchor[0] else 0
    return (
        end not in b.predicate_ends,
        start not in b.predicate_starts,
        end not in word_ends,
        start not in word_starts,
        distance,
        start,
        end,
    )


def _cue_order(
    spans: set[Coordinate], bounds: tuple[_ClauseBoundaries, ...], anchor: Coordinate
) -> list[Coordinate]:
    """Interleave source-clause/width strata rather than fill budget with short spans.

    Multiword evidence and other clauses get a transparent allocation even
    when endpoint expansion increases the total inventory. Strata order is
    nearest-clause first with narrower windows first; inside every stratum
    the syntactic order remains deterministic. All generated spans stay
    available to the offline audit; the displayed subset is a rank prefix.
    """
    buckets: dict[tuple[int, int], list[Coordinate]] = defaultdict(list)
    for coord in spans:
        clause_index, start, end = coord
        b = bounds[clause_index - 1]
        # Count intersected whitespace words. Punctuation-only candidates are
        # already removed by both source-window generators.
        words = sum(s < end and start < e for s, e in b.words)
        buckets[(clause_index, words)].append(coord)
    keys = sorted(buckets, key=lambda k: (abs(k[0] - anchor[0]), k[1], k[0]))
    for key, candidates in buckets.items():
        candidates.sort(key=lambda c: _cue_rank(c, bounds[key[0] - 1], anchor))
    return [
        buckets[key][index]
        for index in range(max((len(x) for x in buckets.values()), default=0))
        for key in keys
        if index < len(buckets[key])
    ]


def _as_candidates(
    role: Literal["E", "C"], coords: list[Coordinate], clauses: tuple[str, ...]
) -> tuple[SourceCandidate, ...]:
    candidates = []
    for rank, (clause_index, start, end) in enumerate(coords, 1):
        quote = clauses[clause_index - 1][start:end]
        candidates.append(
            SourceCandidate(f"{role}{rank:03}", clause_index, start, end, quote, _sha(quote))
        )
    return tuple(candidates)


def generate_scope_candidates(
    message: str,
    coordinate: object,
    *,
    mode: str = "union",
    kiwi: Kiwi | None = None,
    max_window_tokens: int = MAX_WINDOW_TOKENS,
    max_core_candidates: int = MAX_CORE_CANDIDATES,
    max_cue_candidates: int = MAX_CUE_CANDIDATES,
) -> ScopeCandidateInventory:
    """Generate with only the utterance, fixed event anchor and declared policy.

    `surface` reuses the existing lattice's complete whitespace-window and
    particle-stripped proposal set; `morphology` generates new windows from
    source offsets; `union` deduplicates their coordinates. All modes share a
    morphology-aware ranking, isolating the effect of proposal membership in
    the comparison. The complete generated role lists are retained regardless
    of prompt budget. Source coordinates, not textual equality, identify spans.
    """
    if type(mode) is not str or mode not in MODES:
        raise ValueError("invalid scope candidate mode")
    for value, cap, label in (
        (max_window_tokens, MAX_WINDOW_TOKENS, "window tokens"),
        (max_core_candidates, MAX_CORE_CANDIDATES, "core candidates"),
        (max_cue_candidates, MAX_CUE_CANDIDATES, "cue candidates"),
    ):
        if type(value) is not int or not 1 <= value <= cap:
            raise ValueError(f"{label} must be 1..{cap}")
    clauses = split_clauses(message)
    anchor = _source_coordinate(coordinate, clauses)
    _check_kiwi_versions()
    kiwi = kiwi if kiwi is not None else _default_kiwi()
    if not isinstance(kiwi, Kiwi) or kiwi.num_workers != 1:
        raise ValueError("scope candidate ranking requires Kiwi with one worker")
    bounds = tuple(_boundaries(clause, kiwi) for clause in clauses)
    spans: set[Coordinate] = set()
    if mode in ("surface", "union"):
        lattice = generate_source_lattice(
            message, max_window_tokens=max_window_tokens, max_candidates=256
        )
        spans.update((c.clause_index, c.start, c.end) for c in lattice.generated)
    if mode in ("morphology", "union"):
        spans.update(_morphology_spans(clauses, bounds, max_window_tokens))
    clause_index, left, right = anchor
    core_coords = sorted(
        (span for span in spans if span[0] == clause_index and left <= span[1] < span[2] <= right),
        key=lambda span: _core_rank(span, anchor, bounds[clause_index - 1]),
    )
    generated_core = _as_candidates("E", core_coords, clauses)
    generated_cues = _as_candidates("C", _cue_order(spans, bounds, anchor), clauses)
    return ScopeCandidateInventory(
        _sha(message),
        anchor,
        mode,
        generated_core[:max_core_candidates],
        generated_cues[:max_cue_candidates],
        generated_core,
        generated_cues,
    )


def candidate_status(
    inventory: ScopeCandidateInventory,
    role: Literal["E", "C"],
    *,
    clause_index: int,
    start: int,
    end: int,
) -> str:
    """Offline exact-coordinate coverage, never used to construct an inventory."""
    if role not in ("E", "C"):
        raise ValueError("scope role must be E or C")
    key = (clause_index, start, end)
    if any(type(v) is not int for v in key) or clause_index < 1 or not 0 <= start < end:
        raise ValueError("invalid coverage coordinate")
    visible, generated = (
        (inventory.core, inventory.generated_core)
        if role == "E"
        else (inventory.cues, inventory.generated_cues)
    )
    if any((c.clause_index, c.start, c.end) == key for c in visible):
        return "selected"
    if any((c.clause_index, c.start, c.end) == key for c in generated):
        return "truncated"
    return "not_generated"
