"""Experimental finite, field-bound typed source IDs for reservation collection.

A selectable source is an exact current-turn substring, not a claim of user
intent. The model still decides whether the source applies, including for
negated, hypothetical, earlier and third-party mentions. No production action
or field is introduced. Only the live nullable collection fields are replaced.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from experiments.release_schema_constraint.reservation_grounding import (
    _LOOSE_DATE,
    _LOOSE_TIME,
    _SOURCE_PATTERNS,
    TYPED_FIELDS,
    _matched_value,
    normalize_typed_value,
)


@dataclass(frozen=True)
class SourceCandidate:
    field: str
    start: int
    end: int
    surface: str
    canonical: object | None
    candidate_id: str
    selection_id: str | None


@dataclass(frozen=True)
class CandidateIDPlan:
    schema: dict[str, Any]
    candidates: tuple[SourceCandidate, ...]
    fields: tuple[str, ...]
    user_message: str
    prior_values: tuple[tuple[str, object], ...]

    def prompt_rows(self) -> list[dict[str, object]]:
        """Display all parseable/detectable mentions in original source order."""
        return [
            {
                "field": c.field,
                "candidate_id": c.candidate_id,
                "selection_id": c.selection_id,
                "start": c.start,
                "end": c.end,
                "surface": c.surface,
            }
            for c in self.candidates
        ]


def _spans(field: str, text: str) -> list[tuple[int, int, str, object | None]]:
    matches = list(_SOURCE_PATTERNS[field].finditer(text))
    if field == "duration":
        clocks = list(_SOURCE_PATTERNS["time"].finditer(text)) + list(_LOOSE_TIME.finditer(text))
        matches = [
            match
            for match in matches
            if not any(
                match.start() < clock.end() and clock.start() < match.end() for clock in clocks
            )
        ]
    spans = [(m.start(), m.end(), m.group(0), _matched_value(field, m)) for m in matches]
    loose = (
        _LOOSE_DATE if field == "date" else _LOOSE_TIME if field in {"time", "start_time"} else None
    )
    if loose is not None:
        spans.extend(
            (m.start(), m.end(), m.group(0), None)
            for m in loose.finditer(text)
            if not any(m.start() < full.end() and full.start() < m.end() for full in matches)
        )
    return sorted(spans, key=lambda span: (span[0], span[1]))


def _branches(schema: dict[str, Any]) -> list[dict[str, Any]]:
    if schema.get("type") == "object":
        return [schema]
    branches = schema.get("anyOf")
    if (
        not isinstance(branches, list)
        or not branches
        or any(
            not isinstance(branch, dict) or branch.get("type") != "object" for branch in branches
        )
    ):
        raise ValueError("Expected flat conditioned action branches")
    return branches


def _action(branch: Mapping[str, Any]) -> str:
    values = branch["properties"]["user_action"].get("enum")
    if values not in (["continue_collecting"], ["unknown"]):
        raise ValueError("Candidate IDs support only conditioned reservation collection")
    return values[0]


def _nullable_text(shape: dict[str, Any]) -> dict[str, Any]:
    parts = shape.get("anyOf")
    if (
        not isinstance(parts, list)
        or len(parts) != 2
        or {part.get("type") for part in parts} != {"string", "null"}
    ):
        raise ValueError("Expected nullable native collection text")
    result = next(part for part in parts if part["type"] == "string")
    if set(result) - {"type", "minLength", "maxLength", "enum"}:
        raise ValueError("Unsupported native text restriction")
    return result


def _text_allowed(text: str, shape: dict[str, Any]) -> bool:
    return (
        len(text) >= shape.get("minLength", 0)
        and ("maxLength" not in shape or len(text) <= shape["maxLength"])
        and ("enum" not in shape or text in shape["enum"])
    )


def build_candidate_id_plan(
    native_schema: dict[str, Any],
    user_message: str,
    prior_fields: Mapping[str, object],
    *,
    reverse_fields: Collection[str] = (),
) -> CandidateIDPlan:
    """Build choices from live state and current utterance only.

    Reverse ID assignment within explicitly chosen fields, not display order.
    Eligible new/correction IDs depend on prior field presence and canonical
    inequality. Repeated old values and unresolved mentions stay visible but
    cannot update. Unknown actions retain native null-only fields.
    """
    schema = deepcopy(native_schema)
    branches = _branches(schema)
    field_shapes: dict[str, dict[str, Any]] = {}
    for branch in branches:
        action = _action(branch)
        if branch.get("additionalProperties") is not False:
            raise ValueError("Expected native closed schema")
        for field, shape in branch["properties"].items():
            if field not in TYPED_FIELDS:
                continue
            if shape == {"type": "null"}:
                continue
            if action != "continue_collecting":
                raise ValueError("Unknown branch must not permit typed updates")
            text = _nullable_text(shape)
            if field in field_shapes and text != field_shapes[field]:
                raise ValueError("Inconsistent typed field restrictions")
            field_shapes[field] = text
    if not field_shapes or not set(reverse_fields) <= set(field_shapes):
        raise ValueError("Unsupported collection fields or reversal")
    if not set(field_shapes) <= set(prior_fields):
        raise ValueError("Missing live prior field values")
    candidates: list[SourceCandidate] = []
    fields = tuple(sorted(field_shapes))
    prior_values = tuple((field, deepcopy(prior_fields[field])) for field in fields)
    for field, prior in prior_values:
        prior_canonical = normalize_typed_value(field, prior)
        spans = _spans(field, user_message)
        for index, (start, end, surface, value) in enumerate(spans, 1):
            ordinal = len(spans) - index + 1 if field in reverse_fields else index
            candidate_id = f"{ordinal:02d}"
            kind = None
            if value is not None and _text_allowed(surface, field_shapes[field]):
                if prior is None:
                    kind = "N"
                elif prior_canonical is not None and prior_canonical != value:
                    kind = "C"
            candidates.append(
                SourceCandidate(
                    field,
                    start,
                    end,
                    surface,
                    value,
                    candidate_id,
                    kind + candidate_id if kind is not None else None,
                )
            )
    for branch in branches:
        if _action(branch) != "continue_collecting":
            continue
        for field in fields:
            if branch["properties"].get(field) == {"type": "null"}:
                continue
            labels = ["K", "U"] + [
                c.selection_id
                for c in candidates
                if c.field == field and c.selection_id is not None
            ]
            branch["properties"][field] = {"type": "string", "enum": sorted(labels)}
    return CandidateIDPlan(schema, tuple(candidates), fields, user_message, prior_values)


def decode_candidate_analysis(
    plan: CandidateIDPlan, response: Mapping[str, Any], user_message: str
) -> dict[str, Any]:
    """Decode labels to native deltas; caller must invoke native validator next.

    Reject field-bound invalid IDs, updates in unknown branches, altered source,
    ineligible labels and canonical mismatch. Do not infer or force intent.
    """
    if user_message != plan.user_message:
        raise ValueError("Candidate plan belongs to a different turn")
    action = response.get("user_action")
    if action not in {"continue_collecting", "unknown"}:
        raise ValueError("Invalid candidate action")
    branches = [branch for branch in _branches(plan.schema) if _action(branch) == action]
    if not branches:
        raise ValueError("Action not permitted by native contract")
    # Current reservation collection has one native branch per action. Fail
    # closed on changes rather than decode against a broader union.
    if len(branches) != 1:
        raise ValueError("Multiple candidate action branches are unsupported")
    branch = branches[0]
    if set(response) != set(branch["properties"]):
        raise ValueError("Candidate response does not match native keys")
    native = dict(response)
    prior_values = dict(plan.prior_values)
    for field in plan.fields:
        label = response[field]
        shape = branch["properties"][field]
        if shape == {"type": "null"}:
            if label is not None:
                raise ValueError("Candidate selection not permitted for this action")
            continue
        if not isinstance(label, str) or label not in shape["enum"]:
            raise ValueError("Candidate label not permitted for this field")
        if label in {"K", "U"}:
            native[field] = None
            continue
        matches = [c for c in plan.candidates if c.field == field and c.selection_id == label]
        if len(matches) != 1:
            raise ValueError("Candidate label must identify one source span")
        candidate = matches[0]
        prior = prior_values[field]
        prior_canonical = normalize_typed_value(field, prior)
        if (
            not 0 <= candidate.start < candidate.end <= len(user_message)
            or user_message[candidate.start : candidate.end] != candidate.surface
            or candidate.canonical is None
            or normalize_typed_value(field, candidate.surface) != candidate.canonical
            or (label.startswith("N") and prior is not None)
            or (
                label.startswith("C")
                and (prior is None or prior_canonical in (None, candidate.canonical))
            )
            or not label.startswith(("N", "C"))
        ):
            raise ValueError("Candidate provenance or operation mismatch")
        native[field] = candidate.surface
    return native
