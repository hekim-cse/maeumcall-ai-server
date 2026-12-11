"""Development-only extraction of an event core and its factuality cues.

The caller fixes the event candidate and supplies the complete utterance. The
model never sees gold evidence or other classification outputs. A conservative
composition can correct a valid baseline to nonoccurring only when the model
links grounded nonoccurrence evidence to this event without conflicting cues.
This is an experimental diagnostic, not an operational safety guard.
"""

from __future__ import annotations

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.nonoccurrence_gate import _outcome
from experiments.as_safety_v2.quotes import anchor_span, split_clauses
from experiments.as_safety_v2.semantic_occurrence_ablation import _FOOTER
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

CUE_KINDS = ("negation", "hypothetical", "uncertainty", "resolved")
CUE_RELATIONS = ("applies_to_event", "other_event", "unresolved")
NONOCCURRENCE_KINDS = ("negation", "hypothetical", "resolved")
MAX_CUES = 8
_QUOTE_FIELDS = {"clause_index", "quote"}
_ANCHOR_FIELDS = _QUOTE_FIELDS | {"start", "end"}
_CUE_LABEL_FIELDS = {"kind", "relation"}

_INSTRUCTION = (
    "고정 원문 후보가 가리키는 위험 사건의 핵심 구절 core와 "
    "전체 원문의 발생 상태 단서 cues를 분리해 찾으세요. "
    "core는 고정 후보 안에서 위험 현상과 대상이 드러나는 연속 원문 구절입니다. "
    "위험의 발생·부정·가정 판단 부분을 빼되 사건을 식별하는 동작의 어간은 유지할 수 있습니다. "
    "cues에는 명시적 부정(negation), 아직 일어나지 않은 가정이나 미래 가능성(hypothetical), "
    "발생 확인 불가(uncertainty), 이미 해결되었다는 명시적 진술(resolved)을 각각 인용하세요. "
    "불확실은 미발생 부정이 아니고 과거 발생 보고만으로는 해결이 아닙니다. "
    "각 단서의 kind와 relation을 구별하세요. relation은 대상 core 사건 자체를 수식하면 "
    "applies_to_event, 다른 사건이나 별개 고장만 수식하면 other_event, "
    "무엇을 수식하는지 불명확하면 unresolved입니다. "
    "다른 사건의 부정을 대상 사건에 연결하지 마세요. "
    "단서가 없으면 cues는 빈 배열입니다. 하나의 사건에 단서가 여럿이면 각각 기록하세요. "
    "core와 각 cue는 실제 연속 구절을 그대로 인용하고 문장 번호(clause_index)를 붙이세요. "
    "같은 문장 안에서 인용이 모호하게 반복되면 더 구체적인 연속 구절을 인용하세요. "
    "core를 식별할 수 없으면 null과 빈 cues를 반환하세요. "
    "원문에 없는 구절, 최종 발생 분류, 안전 조치를 만들지 마세요. "
    'JSON 객체 {"core": 객체 또는 null, "cues": 배열} 하나만 반환하세요. '
    "core 객체는 clause_index와 quote, cue 객체는 clause_index, quote, kind, relation입니다."
)


def _quote_schema(indices: list[int], max_length: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "clause_index": {"enum": indices},
            "quote": {"type": "string", "minLength": 1, "maxLength": max_length},
        },
        "required": ["clause_index", "quote"],
        "additionalProperties": False,
    }


def build_request(message: str, coordinate: object) -> tuple[list[dict], dict]:
    """Keep the historical numbered source and fixed candidate byte-identical."""
    messages, _ = historical.build_request("occurrence", message, coordinate)
    clauses = split_clauses(message)
    clause, start, end = historical._source_coordinate(coordinate, clauses)
    suffix = historical._INSTRUCTIONS["occurrence"] + _FOOTER
    contents = messages[1]["content"]
    if not contents.endswith(suffix):
        raise ValueError("historical diagnostic instruction suffix differs")
    messages[1]["content"] = contents.removesuffix(suffix) + _INSTRUCTION
    core = _quote_schema([clause], end - start)
    cue = _quote_schema(list(range(1, len(clauses) + 1)), max(map(len, clauses)))
    cue["properties"].update(
        {"kind": {"enum": list(CUE_KINDS)}, "relation": {"enum": list(CUE_RELATIONS)}}
    )
    cue["required"] += ["kind", "relation"]
    schema = {
        "type": "object",
        "properties": {
            "core": {"anyOf": [core, {"type": "null"}]},
            "cues": {"type": "array", "items": cue, "minItems": 0, "maxItems": MAX_CUES},
        },
        "required": ["core", "cues"],
        "additionalProperties": False,
    }
    return messages, {"type": "json_object", "schema": schema}


def _anchor(item: object, clauses: tuple[str, ...], field: str) -> dict | None:
    anchored = anchor_span(item, clauses, field=field)
    if anchored is not None:
        anchored.pop("quote_sha256")
    return anchored


def _span_key(anchor: dict) -> tuple[int, int, int]:
    return (anchor["clause_index"], anchor["start"], anchor["end"])


def _invalid(status: str) -> dict:
    return {"status": status, "core": None, "cues": []}


def decode(raw: str, message: str, coordinate: object) -> dict:
    """Normalize exact source evidence, not a model-supplied occurrence label."""
    clauses = split_clauses(message)
    clause, start, end = historical._source_coordinate(coordinate, clauses)
    try:
        value = parse_finite_model_json(raw)
        if type(value) is not dict or set(value) != {"core", "cues"}:
            raise ValidationError("scope_fields_invalid", "scope")
        core = _anchor(value["core"], clauses, "core")
        if core is not None and (
            core["clause_index"] != clause or not start <= core["start"] < core["end"] <= end
        ):
            raise ValidationError("scope_core_outside_candidate", "core")
        candidates = value["cues"]
        if type(candidates) is not list or len(candidates) > MAX_CUES:
            raise ValidationError("scope_cues_invalid", "cues")
        if core is None and candidates:
            raise ValidationError("scope_abstain_inconsistent", "scope")
        cues = []
        seen = set()
        for candidate in candidates:
            if type(candidate) is not dict or set(candidate) != _QUOTE_FIELDS | _CUE_LABEL_FIELDS:
                raise ValidationError("scope_cue_fields_invalid", "cues")
            kind, relation = candidate["kind"], candidate["relation"]
            if type(kind) is not str or kind not in CUE_KINDS:
                raise ValidationError("scope_cue_kind_invalid", "cues")
            if type(relation) is not str or relation not in CUE_RELATIONS:
                raise ValidationError("scope_cue_relation_invalid", "cues")
            cue = _anchor({field: candidate[field] for field in _QUOTE_FIELDS}, clauses, "cues")
            key = _span_key(cue)
            if key in seen:
                raise ValidationError("scope_cue_duplicate", "cues")
            seen.add(key)
            cues.append(cue | {"kind": kind, "relation": relation})
    except ValidationError as exc:
        return _invalid(exc.code)
    except (RecursionError, ValueError):
        return _invalid("invalid_json")
    return {"status": "ok", "core": core, "cues": cues}


def _validate_anchor(span: object, *, is_cue: bool = False) -> None:
    expected = _ANCHOR_FIELDS | _CUE_LABEL_FIELDS if is_cue else _ANCHOR_FIELDS
    if type(span) is not dict or set(span) != expected:
        raise ValueError("normalized scope anchor fields differ")
    clause, start, end, quote = (span[field] for field in ("clause_index", "start", "end", "quote"))
    if (
        type(clause) is not int
        or type(start) is not int
        or type(end) is not int
        or clause < 1
        or not 0 <= start < end
        or type(quote) is not str
        or not quote.strip()
        or quote != quote.strip()
        or end - start != len(quote)
    ):
        raise ValueError("normalized scope anchor values differ")
    if is_cue and (
        type(span["kind"]) is not str
        or span["kind"] not in CUE_KINDS
        or type(span["relation"]) is not str
        or span["relation"] not in CUE_RELATIONS
    ):
        raise ValueError("normalized scope cue labels differ")


def _scope_support(result: dict) -> bool:
    """Accept only normalized evidence and reject contradictory linked cues."""
    if type(result) is not dict or not {"status", "core", "cues"}.issubset(result):
        raise ValueError("normalized scope outcome fields differ")
    status, core, cues = (result[field] for field in ("status", "core", "cues"))
    if type(status) is not str or not status.strip():
        raise ValueError("normalized scope status differs")
    if type(cues) is not list or len(cues) > MAX_CUES:
        raise ValueError("normalized scope cues differ")
    if status != "ok" or core is None:
        if core is not None or cues:
            raise ValueError("normalized scope error/abstention has evidence")
        return False
    _validate_anchor(core)
    seen = set()
    positive = False
    blocker = False
    for cue in cues:
        _validate_anchor(cue, is_cue=True)
        key = _span_key(cue)
        if key in seen:
            raise ValueError("normalized scope cues duplicate")
        seen.add(key)
        if cue["relation"] == "unresolved":
            blocker = True
        elif cue["relation"] == "applies_to_event":
            if cue["kind"] == "uncertainty":
                blocker = True
            elif cue["kind"] in NONOCCURRENCE_KINDS:
                positive = True
    return positive and not blocker


def combine(baseline: dict, scope: dict) -> dict:
    """Correct only a valid baseline with a grounded, unambiguous linked cue.

    No cue, irrelevant cue, conflicting linked uncertainty, unresolved
    relation, abstention, and contract/transport failures all preserve the
    original decision. Keep both independent calls for reporting.
    """
    status, decision = _outcome(baseline, historical.OCCURRENCE_DECISIONS)
    supported = _scope_support(scope)
    applied = status == "ok" and supported and decision != "nonoccurring"
    return {
        "status": status,
        "decision": "nonoccurring" if applied else decision,
        "gate_applied": applied,
    }
