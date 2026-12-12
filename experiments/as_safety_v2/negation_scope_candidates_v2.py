"""Future scope candidate inventory with a shared raw-token width contract.

V1 is byte-pinned to the completed ID-selection protocol. It counted detached
punctuation-only whitespace tokens when enumerating surface windows but not
morphological windows. V2 corrects that asymmetry without mutating historical
results. It uses the V1 source hypotheses, removes spans that cross more raw
whitespace tokens than the configured width, and applies the same V1 ranking
with raw-width strata (keeping trimmed lexical endpoints). No punctuation-only
token becomes a span endpoint. Callers of a new protocol must pin this version.
"""

from __future__ import annotations

import re
from dataclasses import replace

from kiwipiepy import Kiwi

from experiments.as_safety_v2 import negation_scope_candidates as historical
from experiments.as_safety_v2.quotes import split_clauses


def _raw_width(span, raw_words):
    _, start, end = span
    return sum(word_start < end and start < word_end for word_start, word_end in raw_words)


def _raw_width_boundaries(clause, raw_words, kiwi):
    # V1's lexical offsets remain unchanged. Insert a raw interval only for a
    # detached punctuation-only token so every width stratum counts it when
    # crossed. Trimmed endpoints are unchanged for all other tokens.
    boundary = historical._boundaries(clause, kiwi)
    words = []
    for raw in raw_words:
        trimmed = historical._trim(clause, *raw)
        words.append(trimmed if trimmed[0] < trimmed[1] else raw)
    return replace(boundary, words=tuple(words))


def generate_scope_candidates(
    message: str,
    coordinate: object,
    *,
    mode: str = "union",
    kiwi: Kiwi | None = None,
    max_window_tokens: int = historical.MAX_WINDOW_TOKENS,
    max_core_candidates: int = historical.MAX_CORE_CANDIDATES,
    max_cue_candidates: int = historical.MAX_CUE_CANDIDATES,
) -> historical.ScopeCandidateInventory:
    """Regenerate bounded inventories with identical raw width across modes."""
    # Reuse the strict validated inputs, exact source proposal generation,
    # version attestation, and rank behavior of the immutable prior code.
    inventory = historical.generate_scope_candidates(
        message,
        coordinate,
        mode=mode,
        kiwi=kiwi,
        max_window_tokens=max_window_tokens,
        max_core_candidates=max_core_candidates,
        max_cue_candidates=max_cue_candidates,
    )
    clauses = split_clauses(message)
    raw_words = tuple(
        tuple((word.start(), word.end()) for word in re.finditer(r"\S+", clause))
        for clause in clauses
    )
    if not any(
        (trimmed := historical._trim(clause, *raw))[0] == trimmed[1]
        for clause, words in zip(clauses, raw_words, strict=True)
        for raw in words
    ):
        return inventory
    kiwi = kiwi if kiwi is not None else historical._default_kiwi()
    bounds = tuple(
        _raw_width_boundaries(clause, words, kiwi)
        for clause, words in zip(clauses, raw_words, strict=True)
    )
    anchor = inventory.coordinate

    def positions(candidates):
        result = set()
        for c in candidates:
            span = c.clause_index, c.start, c.end
            if _raw_width(span, raw_words[c.clause_index - 1]) <= max_window_tokens:
                result.add(span)
        return result

    # Each V1 morphological window spans at most the configured number of
    # non-punctuation-only words. Filtering those windows by the raw measure
    # therefore yields precisely the corrected raw-width subset; it does not
    # require creating or combining any new source endpoint. Surface windows
    # already obey the raw-width bound, so their full membership is preserved.
    core = sorted(
        positions(inventory.generated_core),
        key=lambda span: historical._core_rank(span, anchor, bounds[anchor[0] - 1]),
    )
    cues = historical._cue_order(positions(inventory.generated_cues), bounds, anchor)
    generated_core = historical._as_candidates("E", core, clauses)
    generated_cues = historical._as_candidates("C", cues, clauses)
    return replace(
        inventory,
        core=generated_core[:max_core_candidates],
        cues=generated_cues[:max_cue_candidates],
        generated_core=generated_core,
        generated_cues=generated_cues,
    )
