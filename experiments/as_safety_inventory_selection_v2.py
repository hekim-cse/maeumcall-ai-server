"""Development-only append-only event lattice ending extensions.

The v1 generator remains unchanged for historical reconstruction. Additional
coordinates use only the raw message and tokenizer positions; no labels or
hazard vocabulary are consulted. Candidate membership is not risk detection.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from kiwipiepy import Kiwi

from experiments.as_safety_inventory_selection import (
    EVENT_MAX_WORDS,
    MAX_CANDIDATES,
    build_event_lattice,
)
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate, SourceLattice, _trim


@dataclass(frozen=True)
class EndingExtensions:
    """Independent switches for ablation, enabled together by default."""

    polite_yo: bool = True
    connect_de: bool = True
    terminal_question: bool = True

    def __post_init__(self):
        if any(
            type(value) is not bool
            for value in (self.polite_yo, self.connect_de, self.terminal_question)
        ):
            raise ValueError("ending extensions must be boolean")


DEFAULT_EXTENSIONS = EndingExtensions()


def _coords(candidate):
    return candidate.clause_index, candidate.start, candidate.end


def _endpoints(clause, tokens):
    """Return source-aligned baseline and two structurally motivated alternatives."""
    aligned = {t.start + t.len for t in tokens if t.tag in {"EC", "EF"}}
    polite, connective = set(), set()
    for left, right in zip(tokens, tokens[1:], strict=False):
        if left.start + left.len != right.start:
            continue
        end = right.start + right.len
        if (
            left.tag in {"EC", "EF"}
            and right.tag == "JX"
            and right.form == "요"
            and clause[right.start : end] == "요"
        ):
            polite.add(end)
        if (
            left.tag == "ETM"
            and right.tag == "NNB"
            and right.form == "데"
            and right.start >= 1
            and clause[right.start - 1 : end] == "는데"
        ):
            connective.add(end)
    return aligned, polite, connective


def _extra_positions(clauses, kiwi, baseline, extensions):
    """Build a deterministic suffix grouped by extension type and source order."""
    polite_positions, connective_positions, question_positions = [], [], []
    question_eligible = {}
    for clause_index, clause in enumerate(clauses, 1):
        tokens = kiwi.tokenize(clause)
        aligned, polite, connective = _endpoints(clause, tokens)
        words = tuple(re.finditer(r"\S+", clause))
        for width in range(1, EVENT_MAX_WORDS + 1):
            for first in range(len(words) - width + 1):
                start, end = _trim(clause, words[first].start(), words[first + width - 1].end())
                if start >= end:
                    continue
                position = (clause_index, start, end)
                if extensions.polite_yo and end in polite:
                    polite_positions.append(position)
                if extensions.connect_de and end in connective:
                    connective_positions.append(position)
        eligible = (
            aligned
            | (polite if extensions.polite_yo else set())
            | (connective if extensions.connect_de else set())
        )
        # A terminal ? variant is only for a grammatical ending already
        # aligned in one of the enabled methods. Do not expand fallback raw
        # words, arbitrary punctuation, or internal question marks.
        if extensions.terminal_question and clause.endswith("?") and len(clause) - 1 in eligible:
            question_eligible[clause_index] = len(clause) - 1

    if question_eligible:
        for clause_index, start, end in (
            *map(_coords, baseline.generated),
            *polite_positions,
            *connective_positions,
        ):
            if question_eligible.get(clause_index) == end:
                question_positions.append((clause_index, start, end + 1))
    return (*polite_positions, *connective_positions, *question_positions)


def build_event_lattice_v2(
    message: str,
    kiwi: Kiwi,
    *,
    extensions: EndingExtensions = DEFAULT_EXTENSIONS,
) -> SourceLattice:
    """Preserve all v1 generated positions and IDs; append new positions only.

    The original visible budget of 128 is unchanged. If v1 fills it, extra
    candidates remain generated-but-invisible, so coverage can distinguish
    structural recovery from budget truncation. This function is not a selector.
    """
    if type(extensions) is not EndingExtensions:
        raise TypeError("extensions must be EndingExtensions")
    baseline = build_event_lattice(message, kiwi)
    if not (extensions.polite_yo or extensions.connect_de or extensions.terminal_question):
        return baseline
    clauses = split_clauses(message)
    generated = list(baseline.generated)
    seen = set(map(_coords, generated))
    for clause_index, start, end in _extra_positions(clauses, kiwi, baseline, extensions):
        key = (clause_index, start, end)
        if key in seen:
            continue
        if not 1 <= clause_index <= len(clauses) or not 0 <= start < end <= len(
            clauses[clause_index - 1]
        ):
            raise ValueError("additional candidate source coordinates invalid")
        seen.add(key)
        # Do NOT pass the punctuation-preserving alternative through v1 trim.
        quote = clauses[clause_index - 1][start:end]
        generated.append(
            SourceCandidate(
                id=f"P{len(generated) + 1:03}",
                clause_index=clause_index,
                start=start,
                end=end,
                quote=quote,
                quote_sha256=hashlib.sha256(quote.encode("utf-8")).hexdigest(),
            )
        )
    return SourceLattice(
        source_sha256=baseline.source_sha256,
        candidates=tuple(generated[:MAX_CANDIDATES]),
        generated=tuple(generated),
    )
