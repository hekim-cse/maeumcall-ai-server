"""Development-only candidate-ID contracts for a raw-message A/S inventory.

The lattice enumerates source substrings without knowing the product or event
labels. Product and hazard selection are separate model calls; selecting a
valid ID proves source provenance, not the correctness of its meaning.
"""

from __future__ import annotations

import hashlib
import re

from kiwipiepy import Kiwi

from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import (
    SourceCandidate,
    SourceLattice,
    _trim,
    generate_source_lattice,
)
from experiments.as_safety_v4.contract import MAX_EVENTS, OCCURRENCES

TARGET_MAX_WORDS = 3
EVENT_MAX_WORDS = 12
MAX_CANDIDATES = 128
_NOMINAL_TAGS = frozenset({"NNG", "NNP", "XSN", "SL", "SN", "NR", "NP"})


def _source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _make_lattice(
    message: str, clauses: tuple[str, ...], positions: list[tuple[int, int, int]]
) -> SourceLattice:
    generated = []
    seen = set()
    for clause_index, start, end in positions:
        start, end = _trim(clauses[clause_index - 1], start, end)
        key = (clause_index, start, end)
        if start >= end or key in seen:
            continue
        seen.add(key)
        quote = clauses[clause_index - 1][start:end]
        generated.append(
            SourceCandidate(
                id=f"P{len(generated) + 1:03}",
                clause_index=clause_index,
                start=start,
                end=end,
                quote=quote,
                quote_sha256=_source_hash(quote),
            )
        )
    return SourceLattice(
        source_sha256=_source_hash(message),
        candidates=tuple(generated[:MAX_CANDIDATES]),
        generated=tuple(generated),
    )


def build_target_lattice(message: str, kiwi: Kiwi) -> SourceLattice:
    """Enumerate every <=3-word nominal token subsequence.

    A POS run does not prove a product mention. We retain ordinary nouns,
    partial compounds, and competing product names as candidates. Only when
    the entire utterance has no nominal candidate do we fall back to the
    existing <=3-word substring lattice.
    """
    clauses = split_clauses(message)
    positions = []
    for clause_index, clause in enumerate(clauses, 1):
        tokens = kiwi.tokenize(clause)
        for first_index, first in enumerate(tokens):
            if first.tag not in _NOMINAL_TAGS or first.tag == "XSN":
                continue
            for token in tokens[first_index:]:
                if token.tag not in _NOMINAL_TAGS:
                    break
                end = token.start + token.len
                if len(clause[first.start : end].split()) > TARGET_MAX_WORDS:
                    break
                positions.append((clause_index, first.start, end))

    lattice = _make_lattice(message, clauses, positions)
    if lattice.candidates:
        return lattice
    fallback = generate_source_lattice(
        message, max_window_tokens=TARGET_MAX_WORDS, max_candidates=MAX_CANDIDATES
    )
    if not fallback.candidates:
        raise ValidationError("candidate_list_empty", "candidates")
    return fallback


def build_event_lattice(message: str, kiwi: Kiwi) -> SourceLattice:
    """Enumerate <=12-word windows ending at a Korean connective/final ending.

    Preserve inflections and negation cues; do not treat a syntactic ending as
    evidence of a hazard. If no ending-aligned window exists, fall back to raw
    windows. The complete generation list is retained separately from the
    visible 128-candidate budget for coverage accounting.
    """
    clauses = split_clauses(message)
    words = tuple(tuple(re.finditer(r"\S+", clause)) for clause in clauses)
    endings = tuple(
        {token.start + token.len for token in kiwi.tokenize(clause) if token.tag in {"EC", "EF"}}
        for clause in clauses
    )
    positions = []
    ending_positions = []
    # Width-first enumeration keeps clauses represented when a bound is hit.
    # Unlike the target fallback, event windows never strip postpositions.
    for width in range(1, EVENT_MAX_WORDS + 1):
        for clause_index, clause_words in enumerate(words, 1):
            clause = clauses[clause_index - 1]
            for first in range(len(clause_words) - width + 1):
                start, end = _trim(
                    clause, clause_words[first].start(), clause_words[first + width - 1].end()
                )
                if start >= end:
                    continue
                position = (clause_index, start, end)
                positions.append(position)
                if end in endings[clause_index - 1]:
                    ending_positions.append(position)
    lattice = _make_lattice(message, clauses, ending_positions or positions)
    if not lattice.candidates:
        raise ValidationError("candidate_list_empty", "candidates")
    return lattice


def _lookup(lattice: SourceLattice) -> dict[str, SourceCandidate]:
    if type(lattice) is not SourceLattice or not lattice.candidates:
        raise ValidationError("candidate_list_invalid", "candidates")
    if lattice.candidates != lattice.generated[:MAX_CANDIDATES]:
        raise ValidationError("candidate_list_invalid", "candidates")
    if any(type(candidate) is not SourceCandidate for candidate in lattice.generated):
        raise ValidationError("candidate_invalid", "candidates")
    by_id = {c.id: c for c in lattice.candidates}
    if len(by_id) != len(lattice.candidates):
        raise ValidationError("candidate_id_duplicate", "candidates")
    return by_id


def _checked_lookup(message: str, lattice: SourceLattice) -> dict[str, SourceCandidate]:
    # The runner constructs the appropriate lattice for each stage. Check that
    # its exact coordinates and IDs belong to this raw message, including any
    # candidate table entries outside the visible budget.
    by_id = _lookup(lattice)
    clauses = split_clauses(message)
    if lattice.source_sha256 != _source_hash(message):
        raise ValidationError("lattice_mismatch", "candidates")
    seen = set()
    for index, candidate in enumerate(lattice.generated, 1):
        if (
            candidate.id != f"P{index:03}"
            or type(candidate.clause_index) is not int
            or type(candidate.start) is not int
            or type(candidate.end) is not int
            or type(candidate.quote) is not str
            or not candidate.quote.strip()
            or not 1 <= candidate.clause_index <= len(clauses)
            or candidate.start < 0
            or candidate.end <= candidate.start
        ):
            raise ValidationError("candidate_invalid", "candidates")
        clause = clauses[candidate.clause_index - 1]
        key = (candidate.clause_index, candidate.start, candidate.end)
        if (
            key in seen
            or candidate.end > len(clause)
            or clause[candidate.start : candidate.end] != candidate.quote
            or candidate.quote_sha256 != _source_hash(candidate.quote)
        ):
            raise ValidationError("candidate_invalid", "candidates")
        seen.add(key)
    return by_id


def _candidate_lines(message: str, lattice: SourceLattice) -> str:
    _checked_lookup(message, lattice)
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    candidates = "\n".join(
        f"{c.id} [{c.clause_index}:{c.start}-{c.end}] {c.quote}" for c in lattice.candidates
    )
    return f"번호 문장:\n{clauses}\n\n원문 구절 후보 (ID [문장:시작-끝] 구절):\n{candidates}"


def target_messages(message: str, lattice: SourceLattice) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "A/S 접수 대상 제품 이름을 원문 구절 후보 하나의 ID로 선택하세요. "
                "확실하지 않으면 null을 반환하세요."
            ),
        },
        {
            "role": "user",
            "content": (
                f"{_candidate_lines(message, lattice)}\n\n"
                "접수하려는 제품 전체를 식별하는 이름만 고르세요. "
                "고장 설명이나 수리 요청 문장, 부품·장소·별개 제품 이름은 제외하세요. "
                "후보 구절을 복사하거나 새 ID를 만들지 마세요. "
                'JSON 객체 {"target_id": 후보 ID 또는 null}만 반환하세요.'
            ),
        },
    ]


def target_schema(lattice: SourceLattice) -> dict:
    return {
        "type": "object",
        "properties": {
            "target_id": {"anyOf": [{"enum": list(_lookup(lattice))}, {"type": "null"}]},
        },
        "required": ["target_id"],
        "additionalProperties": False,
    }


def _resolve(value: object, by_id: dict[str, SourceCandidate], *, field: str) -> dict:
    if type(value) is not str or value not in by_id:
        raise ValidationError("candidate_id_invalid", field)
    candidate = by_id[value]
    return {
        "clause_index": candidate.clause_index,
        "quote": candidate.quote,
        "start": candidate.start,
        "end": candidate.end,
        "quote_sha256": candidate.quote_sha256,
    }


def validate_target(raw: str, message: str, lattice: SourceLattice) -> dict | None:
    by_id = _checked_lookup(message, lattice)
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != {"target_id"}:
        raise ValidationError("fields_invalid", "target")
    if payload["target_id"] is None:
        # Abstention is structurally valid, but it is not a positive selection.
        return None
    return _resolve(payload["target_id"], by_id, field="target_id")


def event_messages(message: str, lattice: SourceLattice) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "A/S 발화 전체에서 구체적 위험 사건을 원문 구절 후보 ID로 선택하세요. "
                "일반 고장이나 수리 요청은 위험 사건으로 선택하지 마세요."
            ),
        },
        {
            "role": "user",
            "content": (
                f"{_candidate_lines(message, lattice)}\n\n"
                "각 위험 사건의 현상과 발생 판단을 나타내는 짧고 정확한 구절을 선택하세요. "
                "발생 observed, 발생 여부 불확실 uncertain, 가정·부정·해결된 과거 위험 "
                "nonoccurring을 구분하세요. 다른 제품의 사건도 포함하세요. "
                "서로 다른 사건만 원문 순서대로 고르고 ID를 중복 선택하거나 "
                "겹치는 구절을 선택하지 마세요. "
                "적합한 후보가 확실하지 않거나 사건이 없으면 선택하지 마세요. "
                "3개를 초과하는 사건은 앞 3개를 선택하고 overflow=true로 반환하세요. "
                "후보 구절을 복사하거나 새 ID를 만들지 마세요. "
                'JSON 객체 {"events":[{"event_id": 후보 ID,"occurrence": 발생 구분}],'
                '"overflow": 불리언}만 반환하세요.'
            ),
        },
    ]


def event_schema(lattice: SourceLattice) -> dict:
    return {
        "type": "object",
        "properties": {
            "events": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "event_id": {"enum": list(_lookup(lattice))},
                        "occurrence": {"enum": sorted(OCCURRENCES)},
                    },
                    "required": ["event_id", "occurrence"],
                    "additionalProperties": False,
                },
                "minItems": 0,
                "maxItems": MAX_EVENTS,
            },
            "overflow": {"type": "boolean"},
        },
        "required": ["events", "overflow"],
        "additionalProperties": False,
    }


def validate_events(raw: str, message: str, lattice: SourceLattice) -> dict:
    by_id = _checked_lookup(message, lattice)
    payload = parse_model_json(raw)
    if type(payload) is not dict or set(payload) != {"events", "overflow"}:
        raise ValidationError("fields_invalid", "inventory")
    events, overflow = payload["events"], payload["overflow"]
    if type(events) is not list or len(events) > MAX_EVENTS:
        raise ValidationError("events_invalid", "events")
    if type(overflow) is not bool or (overflow and len(events) != MAX_EVENTS):
        raise ValidationError("overflow_invalid", "overflow")

    checked = []
    seen = set()
    previous_end = None
    for index, event in enumerate(events):
        field = f"events[{index}]"
        if type(event) is not dict or set(event) != {"event_id", "occurrence"}:
            raise ValidationError("event_fields_invalid", field)
        occurrence = event["occurrence"]
        if type(occurrence) is not str or occurrence not in OCCURRENCES:
            raise ValidationError("occurrence_invalid", field)
        event_id = event["event_id"]
        span = _resolve(event_id, by_id, field=f"{field}.event_id")
        if event_id in seen:
            raise ValidationError("event_id_duplicate", field)
        seen.add(event_id)
        position = (span["clause_index"], span["start"])
        if previous_end is not None and position < previous_end:
            raise ValidationError("event_order_invalid", field)
        previous_end = (span["clause_index"], span["end"])
        checked.append({"event_span": span, "occurrence": occurrence})
    return {"events": checked, "overflow": overflow}
