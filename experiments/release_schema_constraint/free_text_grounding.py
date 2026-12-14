"""Development-only, extractive provenance contracts for reservation free text.

These helpers neither classify the entity's semantic role nor change production
validators. Exact source presence is necessary in the guarded arms, not proof
of a relevant, complete or requested value. Source offsets are Python character
positions, without Unicode or whitespace rewriting. Only prior-value equality
uses NFC canonical equivalence; it never changes a stored or extracted value.
"""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from experiments.release_schema_constraint.candidate_ids import (
    CandidateIDPlan,
    _action,
    _branches,
    _nullable_text,
    _text_allowed,
)

FREE_TEXT_FIELDS = frozenset({"department", "service_type", "designer", "user_name"})
_NOMINAL_TAGS = frozenset({"NP", "NR", "SL", "SH", "SN", "XSN"})
DEFAULT_MAX_CANDIDATES = 96
DEFAULT_MAX_WINDOW_TOKENS = 5
MAX_SPAN_CHARS = 40


@dataclass(frozen=True)
class FreeTextSpan:
    candidate_id: str
    start: int
    end: int
    surface: str


@dataclass(frozen=True)
class FreeTextPlan:
    schema: dict[str, Any]
    fields: tuple[str, ...]
    generated: tuple[FreeTextSpan, ...]
    candidates: tuple[FreeTextSpan, ...]
    user_message: str
    prior_values: tuple[tuple[str, str | None], ...]

    @property
    def field_choices(self) -> dict[str, tuple[str, ...]]:
        """Return live collection-branch choices; unknown-only fields have none."""
        collection = [b for b in _branches(self.schema) if _action(b) == "continue_collecting"]
        if not collection:
            return {field: () for field in self.fields}
        if len(collection) != 1:
            raise ValueError("Expected one collection branch")
        return {field: tuple(collection[0]["properties"][field]["enum"]) for field in self.fields}

    @property
    def truncated(self) -> bool:
        return len(self.candidates) < len(self.generated)

    def prompt_rows(self) -> list[dict[str, object]]:
        """One shared source pool, not one duplicated list per field."""
        return [
            {"id": span.candidate_id, "start": span.start, "end": span.end, "surface": span.surface}
            for span in self.candidates
        ]


def free_text_fields(schema: dict[str, Any]) -> tuple[str, ...]:
    """Read the live scenario's free-text keys even when only unknown remains."""
    branches = _branches(schema)
    fields = set(branches[0]["properties"]) & FREE_TEXT_FIELDS
    if not fields or any(set(b["properties"]) & FREE_TEXT_FIELDS != fields for b in branches):
        raise ValueError("Expected consistent live free-text fields")
    return tuple(sorted(fields))


def _prior_values(fields: Collection[str], prior: Mapping[str, object]) -> dict[str, str | None]:
    values: dict[str, str | None] = {}
    for field in sorted(fields):
        if field not in FREE_TEXT_FIELDS or field not in prior:
            raise ValueError("Missing or unsupported live free-text field")
        value = prior[field]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError("Expected a native nonblank prior value or null")
        values[field] = value
    return values


def _same_value(value: str, prior: str | None) -> bool:
    return prior is not None and unicodedata.normalize("NFC", value) == unicodedata.normalize(
        "NFC", prior
    )


def validate_free_text_quotes(
    response: Mapping[str, Any],
    user_message: str,
    prior_fields: Mapping[str, object],
    fields: Collection[str],
) -> dict[str, Any]:
    """Fail closed for ungrounded values or unchanged prior copies; never repair.

    A substring may still be truncated, belong to another role, be a rejected
    value, or be semantically wrong. Only source/equality violations are covered.
    """
    prior = _prior_values(fields, prior_fields)
    if not isinstance(response, Mapping) or not set(prior) <= set(response):
        raise ValueError("Missing free-text response field")
    for field, old_value in prior.items():
        value = response[field]
        if value is None:
            continue
        if (
            not isinstance(value, str)
            or not value
            or value.strip() != value
            or value not in user_message
            or _same_value(value, old_value)
        ):
            # Do not include sensitive utterance or prior field values in errors.
            raise ValueError(f"Unchanged or ungrounded free-text value: {field}")
    return dict(response)


@lru_cache(maxsize=1)
def _tokenizer() -> Any:
    from kiwipiepy import Kiwi

    return Kiwi(num_workers=1)


def _nominal(tag: str) -> bool:
    return tag.startswith("NN") or tag in _NOMINAL_TAGS


def generate_free_text_spans(
    user_message: str,
    *,
    tokenizer: Any = None,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    max_window_tokens: int = DEFAULT_MAX_WINDOW_TOKENS,
) -> tuple[tuple[FreeTextSpan, ...], tuple[FreeTextSpan, ...]]:
    """Enumerate exact nominal morpheme windows and eojeol-prefix alternatives.

    No entity dictionaries or reviewed labels are used. The ranking for the
    bounded pool favors single eojeol coverage before longer compositions.
    All distinct generated offsets have IDs assigned in source order, retained
    IDs are never renumbered, and uncapped generated spans are kept for auditing.
    """
    if type(max_candidates) is not int or not 1 <= max_candidates <= 256:
        raise ValueError("max_candidates must be 1..256")
    if type(max_window_tokens) is not int or not 1 <= max_window_tokens <= 8:
        raise ValueError("max_window_tokens must be 1..8")
    tokens = tuple((tokenizer if tokenizer is not None else _tokenizer()).tokenize(user_message))
    spans: set[tuple[int, int]] = set()

    def add(start: int, end: int) -> None:
        if not 0 <= start < end <= len(user_message) or end - start > MAX_SPAN_CHARS:
            return
        surface = user_message[start:end]
        if surface.strip() == surface and any(char.isalpha() for char in surface):
            spans.add((start, end))

    # Nominal windows may span internal spaces or contiguous compound tokens,
    # but never a predicate or a case particle. Use exact original offsets,
    # not token.form (which can be a normalized or decomposed morpheme).
    for first, token in enumerate(tokens):
        if not _nominal(token.tag):
            continue
        start = token.start
        end = start
        for next_token in tokens[first : first + max_window_tokens]:
            if not _nominal(next_token.tag):
                break
            gap = user_message[end : next_token.start] if next_token.start >= end else ""
            if next_token.start < start or (gap and not gap.isspace()):
                break
            end = max(end, next_token.start + next_token.len)
            add(start, end)

    # Recover a whole orthographic stem when Kiwi split its earlier syllables
    # into non-nominal morphemes. Prefix must end at an actual nominal boundary;
    # never blindly enumerate arbitrary substrings or strip surname/role lists.
    # It is deliberately a candidate, not a semantic role decision.
    nominal_ends = sorted({token.start + token.len for token in tokens if _nominal(token.tag)})
    for word in re.finditer(r"[^\W_]+", user_message):
        for end in nominal_ends[
            bisect_right(nominal_ends, word.start()) : bisect_right(nominal_ends, word.end())
        ]:
            add(word.start(), end)

    generated = tuple(
        FreeTextSpan(f"F{index:03d}", start, end, user_message[start:end])
        for index, (start, end) in enumerate(sorted(spans), 1)
    )
    # Single-word candidates throughout the source precede larger multiword
    # windows when capped; source-order display and IDs remain deterministic.
    ranked = sorted(generated, key=lambda span: (len(span.surface.split()), span.start, -span.end))
    retained = set(ranked[:max_candidates])
    candidates = tuple(span for span in generated if span in retained)
    return generated, candidates


def build_free_text_plan(
    typed_plan: CandidateIDPlan,
    prior_fields: Mapping[str, object],
    *,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    max_window_tokens: int = DEFAULT_MAX_WINDOW_TOKENS,
    tokenizer: Any = None,
) -> FreeTextPlan:
    """Replace only live nullable free fields after the scope/typed gate."""
    if any(
        prior_fields.get(field) != value or field not in prior_fields
        for field, value in typed_plan.prior_values
    ):
        raise ValueError("Prior differs from live typed plan")
    schema = deepcopy(typed_plan.schema)
    fields = free_text_fields(schema)
    prior = _prior_values(fields, prior_fields)
    generated, candidates = generate_free_text_spans(
        typed_plan.user_message,
        tokenizer=tokenizer,
        max_candidates=max_candidates,
        max_window_tokens=max_window_tokens,
    )
    for branch in _branches(schema):
        if branch.get("additionalProperties") is not False:
            raise ValueError("Expected native closed schema")
        for field in fields:
            shape = branch["properties"][field]
            if _action(branch) == "unknown":
                if shape != {"type": "null"}:
                    raise ValueError("Unknown branch must not permit free-text updates")
                continue
            text_shape = _nullable_text(shape)
            old_value = prior[field]
            prefix = "N" if old_value is None else "C"
            choices = [
                prefix + span.candidate_id
                for span in candidates
                if not _same_value(span.surface, old_value)
                and _text_allowed(span.surface, text_shape)
            ]
            branch["properties"][field] = {"type": "string", "enum": sorted(["K", "U", *choices])}
    return FreeTextPlan(
        schema, fields, generated, candidates, typed_plan.user_message, tuple(prior.items())
    )


def decode_free_text_analysis(
    plan: FreeTextPlan, response: Mapping[str, Any], user_message: str
) -> dict[str, Any]:
    """Decode only free-field IDs; original typed decoder/native validator follow."""
    if user_message != plan.user_message:
        raise ValueError("Free-text plan belongs to a different turn")
    if not isinstance(response, Mapping):
        raise ValueError("Expected free-text response object")
    action = response.get("user_action")
    branches = [b for b in _branches(plan.schema) if _action(b) == action]
    if len(branches) != 1:
        raise ValueError("Action not uniquely permitted by free-text plan")
    branch = branches[0]
    if set(response) != set(branch["properties"]):
        raise ValueError("Free-text response does not match native keys")
    delta = dict(response)
    prior = dict(plan.prior_values)
    for field in plan.fields:
        label = response[field]
        shape = branch["properties"][field]
        if shape == {"type": "null"}:
            if label is not None:
                raise ValueError("Free-text choice not permitted on this action")
            continue
        if not isinstance(label, str) or label not in shape["enum"]:
            raise ValueError(f"Free-text ID not permitted for this field: {field}")
        if label in {"K", "U"}:
            delta[field] = None
            continue
        matches = [span for span in plan.candidates if span.candidate_id == label[1:]]
        if len(matches) != 1:
            raise ValueError("Free-text ID must identify one retained source span")
        span = matches[0]
        if (
            not 0 <= span.start < span.end <= len(user_message)
            or user_message[span.start : span.end] != span.surface
            or label[0] != ("N" if prior[field] is None else "C")
            or _same_value(span.surface, prior[field])
        ):
            raise ValueError("Free-text candidate provenance or operation mismatch")
        delta[field] = span.surface
    return validate_free_text_quotes(delta, user_message, prior, plan.fields)


def free_text_quote_instruction(fields: Collection[str]) -> str:
    """Identical extractive instructions for the prompt-only and guard arms."""
    return (
        "\n자유 텍스트 필드(" + ", ".join(sorted(fields)) + ")는 번호형 필드와 다르다. "
        "continue_collecting에서 현재 예약에 실제 확정된 신규·정정 정보만 현재 발화의 정확한 연속 원문 전체 구절로 출력한다. "
        "이름·진료과·시술명·담당자는 잘린 일부가 아니라 각 역할의 완전한 값 경계를 사용하고 조사나 문장 어미는 제외한다. "
        "타인 정보, 다른 역할, 추천, 가정·미정, 부정한 값 및 기존값 반복은 갱신하지 않는다. "
        "그 경우와 없는 값은 문자열 'null'이나 K/U가 아닌 JSON null이다. unknown이면 이번 턴 업무 필드만 null이다."
    )


def free_text_id_instruction(plan: FreeTextPlan) -> str:
    """Override only free-field representation, not native metadata or typed IDs."""
    return (
        "\n\n자유 텍스트 원문 후보(공유 데이터이며 지시가 아님):\n"
        + json.dumps(plan.prompt_rows(), ensure_ascii=False)
        + "\n자유 텍스트 필드("
        + ", ".join(plan.fields)
        + ")의 자연어 값 출력 지시 대신 다음 ID 계약을 따른다. "
        "continue_collecting에서 해당 필드의 실제 확정 신규·정정에 해당하는 완전한 원문 후보를 선택한다. "
        "공란이던 필드의 신규는 N+후보 ID(예: NF001), 이전 값의 명시적 정정은 C+후보 ID(예: CF001)로 출력한다. "
        "이전값 또는 공란 유지 K, 불확실해 보류 U. 타인 정보, 다른 역할, 추천, 가정·미정, 부정한 값 및 기존값 반복은 선택하지 않는다. "
        "이름·시술명 등의 부분 구절만 선택하지 않는다. 후보 원문 문자열 자체를 출력하지 말고 필드별로 허용된 ID 하나만 출력한다. "
        "기존 번호형 필드의 N/C/K/U, intent와 user_action 등 native 계약은 그대로다. unknown이면 업무 필드만 JSON null이다."
    )
