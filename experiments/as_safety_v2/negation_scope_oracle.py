"""Source-only fixed-coordinate oracle probes for factuality cue classification.

The caller fixes the event core and a reviewed mixed candidate set. Coordinates
and opaque IDs are evidence, not reference decisions: the request interface
never accepts kind, relation, presence, provenance or prior prediction fields.
Every arm sees the exact same source prefix and candidate order; only its
classification question and response schema differ. No model output may
select, repair, add or drop a candidate. An invalid map has no partial credit.
"""

from __future__ import annotations

import json
import re

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS
from experiments.as_safety_v2.negation_scope_hierarchy import _source_messages, _wire_schema
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

ARMS = ("presence", "kind", "relation", "joint")
PRESENCE = ("cue", "not_cue")
KINDS = (*CUE_KINDS, "not_cue")
RELATIONS = (*CUE_RELATIONS, "not_cue")
DECODE_FAILURES = (
    "invalid_json",
    "duplicate_key",
    "nonfinite_number",
    "response_type_invalid",
    "oracle_labels_fields_invalid",
    "oracle_label_value_invalid",
    "oracle_joint_fields_invalid",
    "oracle_joint_inconsistent",
)
_OPTIONS = {"presence": PRESENCE, "kind": KINDS, "relation": RELATIONS}
_SPAN_FIELDS = {"clause_index", "start", "end", "quote"}
_ID = re.compile(r"[A-Z](?:00[1-9]|0[1-9][0-9]|[1-9][0-9]{2,})")

_COMMON_INSTRUCTION = (
    "후보 구절마다 독립적으로 원문 문맥에서 발생 상태 단서인지 확인하세요. "
    "단서란 명시적 부정, 아직 일어나지 않은 가정이나 미래 가능성, 발생 확인 불가, "
    "또는 이미 해결되었다는 명시적인 진술을 표현한 구절입니다. "
    "다른 사건이나 별개 고장의 발생 상태를 표현한 실제 단서도 단서입니다. "
    "일반 고장 보고, 제품 부위나 위치, 수리 요청, 서비스 이용 가능 여부 질문, 실제 발생 보고, "
    "과거에 일어났다는 사실만으로는 단서가 아닙니다. "
    "후보라는 이유만으로 단서라고 가정하지 마세요. "
)
_KIND_DEFINITION = (
    "명시적 부정은 negation, 아직 일어나지 않은 가정이나 미래 가능성은 hypothetical, "
    "발생 확인 불가는 uncertainty, 이미 해결되었다는 명시적인 진술은 resolved입니다. "
    "불확실은 미발생 부정이 아니고 과거 발생 보고만으로는 해결이 아닙니다. "
)
_RELATION_DEFINITION = (
    "단서가 지정된 사건 핵심 구절의 사건 자체를 수식하면 applies_to_event, "
    "다른 사건이나 별개 고장만 수식하면 other_event, 무엇을 수식하는지 "
    "불명확하면 unresolved입니다. 다른 사건의 부정을 지정된 사건에 연결하지 마세요. "
)
_INSTRUCTIONS = {
    "presence": (
        "각 후보의 단서 여부만 분류하세요. 실제 단서이면 cue, 아니면 not_cue입니다. "
        "단서 종류와 수식 관계는 분류하지 마세요. "
    ),
    "kind": (
        "각 후보의 단서 종류만 분류하세요. "
        + _KIND_DEFINITION
        + "실제 단서가 아닌 후보는 not_cue입니다. 수식 관계는 분류하지 마세요. "
    ),
    "relation": (
        "각 후보의 단서 수식 관계만 분류하세요. "
        + _RELATION_DEFINITION
        + "실제 단서가 아닌 후보는 not_cue입니다. 단서 종류는 분류하지 마세요. "
    ),
    "joint": (
        "각 후보의 단서 여부, 종류, 수식 관계를 함께 분류하세요. "
        "presence는 실제 단서일 경우 cue, 아닐 경우 not_cue입니다. "
        + _KIND_DEFINITION
        + _RELATION_DEFINITION
        + "presence가 cue이면 kind와 relation을 각각 지정하세요. "
        "presence가 not_cue이면 kind와 relation은 모두 null입니다. "
    ),
}
_FOOTER = (
    "지정된 후보 ID 전부에 대해 정확히 한 값을 반환하세요. "
    "후보 ID를 누락·추가·변경하거나 후보 경계를 수정하지 마세요. "
    "최종 발생 상태나 안전 조치는 분류하지 마세요. "
)


def _check_arm(arm):
    if type(arm) is not str or arm not in ARMS:
        raise ValueError("unknown oracle classification arm")


def _checked_span(span, clauses, *, candidate=False):
    fields = _SPAN_FIELDS | {"id"} if candidate else _SPAN_FIELDS
    if type(span) is not dict or set(span) != fields:
        raise ValueError("oracle span fields differ")
    if candidate and (type(span["id"]) is not str or _ID.fullmatch(span["id"]) is None):
        raise ValueError("oracle candidate ID differs")
    ci, start, end = (span[key] for key in ("clause_index", "start", "end"))
    quote = span["quote"]
    if (
        any(type(value) is not int for value in (ci, start, end))
        or not 1 <= ci <= len(clauses)
        or not 0 <= start < end <= len(clauses[ci - 1])
        or type(quote) is not str
        or not quote.strip()
        or quote != quote.strip()
        or clauses[ci - 1][start:end] != quote
    ):
        raise ValueError("oracle span coordinate/source provenance differs")
    return ci, start, end


def _checked_inputs(message, coordinate, core, candidates):
    clauses = split_clauses(message)
    anchor_ci, anchor_start, anchor_end = historical._source_coordinate(coordinate, clauses)
    ci, start, end = _checked_span(core, clauses)
    if ci != anchor_ci or not anchor_start <= start < end <= anchor_end:
        raise ValueError("oracle core outside fixed anchor")
    if type(candidates) not in (tuple, list) or not candidates:
        raise ValueError("oracle candidate inventory differs")
    seen_positions = set()
    ids = []
    for candidate in candidates:
        position = _checked_span(candidate, clauses, candidate=True)
        identifier = candidate["id"]
        if position in seen_positions or identifier in ids:
            raise ValueError("oracle candidate coordinate or ID duplicated")
        seen_positions.add(position)
        ids.append(identifier)
    # Overlapping but distinct source coordinates are intentionally allowed
    # for audited, non-independent contrast cases such as NG14.
    return tuple(ids)


def _line(span):
    return f"[{span['clause_index']}:{span['start']}-{span['end']}] " + json.dumps(
        span["quote"], ensure_ascii=False
    )


def _object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _label_schema(arm):
    if arm != "joint":
        return {"enum": list(_OPTIONS[arm])}
    # Enforce the conditional output shape in both the exposed grammar and
    # the decoder; no interpretation/repair of contradictory model fields.
    return {
        "anyOf": [
            _object_schema(
                {
                    "presence": {"enum": ["cue"]},
                    "kind": {"enum": list(CUE_KINDS)},
                    "relation": {"enum": list(CUE_RELATIONS)},
                }
            ),
            _object_schema(
                {
                    "presence": {"enum": ["not_cue"]},
                    "kind": {"type": "null"},
                    "relation": {"type": "null"},
                }
            ),
        ]
    }


def build_request(arm, message, coordinate, core, candidates):
    """Use identical fixed spans for every head, with source-only metadata."""
    _check_arm(arm)
    ids = _checked_inputs(message, coordinate, core, candidates)
    messages = _source_messages(message, coordinate)
    source = (
        "지정된 사건 핵심 [문장:시작-끝] 구절:\n"
        + _line(core)
        + "\n\n판별할 원문 후보 (ID [문장:시작-끝] 구절):\n"
        + "\n".join(f"{c['id']} {_line(c)}" for c in candidates)
        + "\n\n"
    )
    response_shape = (
        'JSON 객체 {"labels": {ID: {"presence": 값, "kind": 값, "relation": 값}}}만 반환하세요.'
        if arm == "joint"
        else 'JSON 객체 {"labels": {ID: 지정된 분류값}}만 반환하세요.'
    )
    messages[1]["content"] += (
        source + _COMMON_INSTRUCTION + _INSTRUCTIONS[arm] + _FOOTER + response_shape
    )
    return messages, _wire_schema(
        {"labels": _object_schema({identifier: _label_schema(arm) for identifier in ids})}
    )


def _valid_enum(value, options):
    return type(value) is str and value in options


def _joint_value(value):
    if type(value) is not dict or set(value) != {"presence", "kind", "relation"}:
        raise ValidationError("oracle_joint_fields_invalid", "labels")
    presence, kind, relation = value["presence"], value["kind"], value["relation"]
    if not _valid_enum(presence, PRESENCE):
        raise ValidationError("oracle_label_value_invalid", "labels")
    if presence == "not_cue":
        if kind is not None or relation is not None:
            raise ValidationError("oracle_joint_inconsistent", "labels")
    elif not _valid_enum(kind, CUE_KINDS) or not _valid_enum(relation, CUE_RELATIONS):
        # Distinguish a valid not-cue/null signal used with cue from an unknown
        # enum. Neither condition receives partial normalized evidence.
        if kind is None or relation is None or kind == "not_cue" or relation == "not_cue":
            raise ValidationError("oracle_joint_inconsistent", "labels")
        raise ValidationError("oracle_label_value_invalid", "labels")
    return {"presence": presence, "kind": kind, "relation": relation}


def decode(arm, raw, message, coordinate, core, candidates):
    """Strict exact-set normalization; no failure is interpreted as not_cue."""
    _check_arm(arm)
    ids = _checked_inputs(message, coordinate, core, candidates)
    try:
        value = parse_finite_model_json(raw)
        if (
            type(value) is not dict
            or set(value) != {"labels"}
            or type(value["labels"]) is not dict
            or set(value["labels"]) != set(ids)
        ):
            raise ValidationError("oracle_labels_fields_invalid", "labels")
        supplied = value["labels"]
        if arm == "joint":
            labels = {identifier: _joint_value(supplied[identifier]) for identifier in ids}
        else:
            if any(not _valid_enum(supplied[identifier], _OPTIONS[arm]) for identifier in ids):
                raise ValidationError("oracle_label_value_invalid", "labels")
            labels = {identifier: supplied[identifier] for identifier in ids}
    except ValidationError as exc:
        return {"status": exc.code, "labels": {}}
    except (ValueError, RecursionError):
        return {"status": "invalid_json", "labels": {}}
    return {"status": "ok", "labels": labels}
