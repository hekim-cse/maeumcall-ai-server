"""Development-only candidate-ID scope selection over a source-derived inventory.

An ID identifies an exact source coordinate, not a factuality decision. The
caller supplies the fixed event anchor and a source-only inventory; reviewed
core/cue evidence must never enter request construction. Distinct occurrences
of the same text have distinct IDs, unlike the prior quote-only contract.
"""

from __future__ import annotations

import hashlib
import json

from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS, MAX_CUES
from experiments.as_safety_v2.negation_scope_candidates import MODES, ScopeCandidateInventory
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.semantic_occurrence_ablation import _FOOTER
from experiments.as_safety_v2.source_lattice import SourceCandidate
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

_INSTRUCTION = (
    "고정 원문 후보가 가리키는 위험 사건의 핵심 구절 core와 "
    "전체 원문의 발생 상태 단서 cues를 분리해 찾으세요. "
    "core는 고정 후보 안에서 위험 현상과 대상이 드러나는 연속 원문 구절입니다. "
    "위험의 발생·부정·가정 판단 부분을 빼되 사건을 식별하는 동작의 어간은 유지할 수 있습니다. "
    "cues에는 명시적 부정(negation), 아직 일어나지 않은 가정이나 미래 가능성(hypothetical), "
    "발생 확인 불가(uncertainty), 이미 해결되었다는 명시적 진술(resolved)을 각각 찾으세요. "
    "불확실은 미발생 부정이 아니고 과거 발생 보고만으로는 해결이 아닙니다. "
    "각 단서의 kind와 relation을 구별하세요. relation은 대상 core 사건 자체를 수식하면 "
    "applies_to_event, 다른 사건이나 별개 고장만 수식하면 other_event, "
    "무엇을 수식하는지 불명확하면 unresolved입니다. "
    "다른 사건의 부정을 대상 사건에 연결하지 마세요. "
    "단서가 없으면 cues는 빈 배열입니다. 하나의 사건에 단서가 여럿이면 각각 기록하세요. "
    "core_id는 사건 핵심 목록의 E ID, 각 cue_id는 전체 원문 단서 목록의 C ID에서만 선택하세요. "
    "같은 문구가 반복되면 문장 번호와 시작·끝 위치를 확인하세요. "
    "각 ID의 구절과 위치를 그대로 사용하며 새 ID나 원문 구절을 만들지 마세요. "
    "core를 식별할 수 없거나 적절한 후보가 없으면 null과 빈 cues를 반환하세요. "
    "적절한 단서 후보가 없으면 그 단서는 선택하지 마세요. "
    "최종 발생 분류, 안전 조치를 만들지 마세요. "
    'JSON 객체 {"core_id": ID 또는 null, "cues": 배열} 하나만 반환하세요. '
    "cue 객체는 cue_id, kind, relation입니다. 동일 cue_id를 중복 선택하지 마세요."
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _position(candidate: SourceCandidate) -> tuple[int, int, int]:
    return candidate.clause_index, candidate.start, candidate.end


def _checked_role(generated, visible, clauses, anchor, *, role):
    if type(generated) is not tuple or type(visible) is not tuple:
        raise ValueError("scope candidate inventory list type differs")
    positions = set()
    for number, candidate in enumerate(generated, 1):
        if (
            type(candidate) is not SourceCandidate
            or type(candidate.id) is not str
            or candidate.id != f"{role}{number:03}"
        ):
            raise ValueError("scope candidate role ID differs")
        ci, start, end = _position(candidate)
        quote = candidate.quote
        if (
            any(type(value) is not int for value in (ci, start, end))
            or not 1 <= ci <= len(clauses)
            or not 0 <= start < end <= len(clauses[ci - 1])
            or type(quote) is not str
            or not quote.strip()
            or quote != quote.strip()
            or quote != clauses[ci - 1][start:end]
            or type(candidate.quote_sha256) is not str
            or candidate.quote_sha256 != _sha(quote)
            or (ci, start, end) in positions
        ):
            raise ValueError("scope candidate coordinate or source provenance differs")
        if role == "E" and (ci != anchor[0] or not anchor[1] <= start < end <= anchor[2]):
            raise ValueError("scope core candidate outside fixed anchor")
        positions.add((ci, start, end))
    # A caller must not smuggle an ungenerated, duplicate, reordered or dropped
    # interior candidate into a model-visible list. Publication of a manifest
    # remains responsible for independently regenerating the whole inventory.
    prefix = generated[: len(visible)]
    if len(prefix) != len(visible) or any(
        type(candidate) is not SourceCandidate
        or any(type(value) is not int for value in _position(candidate))
        or any(
            type(value) is not str
            for value in (candidate.id, candidate.quote, candidate.quote_sha256)
        )
        or candidate != expected
        for candidate, expected in zip(visible, prefix, strict=True)
    ):
        raise ValueError("scope candidate retained prefix differs")
    return {candidate.id: candidate for candidate in prefix}


def _checked_inventory(message, coordinate, inventory):
    clauses = split_clauses(message)
    anchor = historical._source_coordinate(coordinate, clauses)
    if (
        type(inventory) is not ScopeCandidateInventory
        or inventory.source_sha256 != _sha(message)
        or type(inventory.coordinate) is not tuple
        or len(inventory.coordinate) != 3
        or any(type(value) is not int for value in inventory.coordinate)
        or inventory.coordinate != anchor
        or type(inventory.mode) is not str
        or inventory.mode not in MODES
    ):
        raise ValueError("scope candidate inventory source or anchor identity differs")
    core = _checked_role(inventory.generated_core, inventory.core, clauses, anchor, role="E")
    cues = _checked_role(inventory.generated_cues, inventory.cues, clauses, anchor, role="C")
    return core, cues


def _choice_lines(candidates):
    return (
        "\n".join(
            f"{candidate.id} [{candidate.clause_index}:{candidate.start}-{candidate.end}] "
            + json.dumps(candidate.quote, ensure_ascii=False)
            for candidate in candidates
        )
        or "(후보 없음)"
    )


def build_request(message: str, coordinate: object, inventory: ScopeCandidateInventory):
    """Use the prior fixed source context, adding only visible candidate IDs."""
    core, cues = _checked_inventory(message, coordinate, inventory)
    messages, _ = historical.build_request("occurrence", message, coordinate)
    suffix = historical._INSTRUCTIONS["occurrence"] + _FOOTER
    contents = messages[1]["content"]
    if not contents.endswith(suffix):
        raise ValueError("historical diagnostic instruction suffix differs")
    messages[1]["content"] = (
        contents.removesuffix(suffix)
        + "사건 핵심 후보 (ID [문장:시작-끝] 구절):\n"
        + _choice_lines(core.values())
        + "\n\n전체 원문 단서 후보 (ID [문장:시작-끝] 구절):\n"
        + _choice_lines(cues.values())
        + "\n\n"
        + _INSTRUCTION
    )
    core_schema = {"anyOf": [{"enum": list(core)}, {"type": "null"}]} if core else {"type": "null"}
    cues_schema = {"type": "array", "minItems": 0, "maxItems": min(MAX_CUES, len(cues))}
    if cues:
        cues_schema["items"] = {
            "type": "object",
            "properties": {
                "cue_id": {"enum": list(cues)},
                "kind": {"enum": list(CUE_KINDS)},
                "relation": {"enum": list(CUE_RELATIONS)},
            },
            "required": ["cue_id", "kind", "relation"],
            "additionalProperties": False,
        }
    schema = {
        "type": "object",
        "properties": {"core_id": core_schema, "cues": cues_schema},
        "required": ["core_id", "cues"],
        "additionalProperties": False,
    }
    return messages, {"type": "json_object", "schema": schema}


def _wire_span(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _invalid(status):
    return {"status": status, "core": None, "cues": []}


def decode(raw: str, message: str, coordinate: object, inventory: ScopeCandidateInventory) -> dict:
    """Resolve only visible IDs to provenance-checked coordinates and typed links."""
    core_lookup, cue_lookup = _checked_inventory(message, coordinate, inventory)
    try:
        parsed = parse_finite_model_json(raw)
        if type(parsed) is not dict or set(parsed) != {"core_id", "cues"}:
            raise ValidationError("scope_ids_fields_invalid", "scope_ids")
        core_id = parsed["core_id"]
        if core_id is not None and (type(core_id) is not str or core_id not in core_lookup):
            raise ValidationError("scope_core_id_invalid", "core_id")
        selected = parsed["cues"]
        if type(selected) is not list or len(selected) > min(MAX_CUES, len(cue_lookup)):
            raise ValidationError("scope_cues_invalid", "cues")
        if core_id is None and selected:
            raise ValidationError("scope_abstain_inconsistent", "scope_ids")
        cues, seen = [], set()
        for cue in selected:
            if type(cue) is not dict or set(cue) != {"cue_id", "kind", "relation"}:
                raise ValidationError("scope_cue_fields_invalid", "cues")
            cue_id, kind, relation = cue["cue_id"], cue["kind"], cue["relation"]
            if type(cue_id) is not str or cue_id not in cue_lookup:
                raise ValidationError("scope_cue_id_invalid", "cues")
            if type(kind) is not str or kind not in CUE_KINDS:
                raise ValidationError("scope_cue_kind_invalid", "cues")
            if type(relation) is not str or relation not in CUE_RELATIONS:
                raise ValidationError("scope_cue_relation_invalid", "cues")
            if cue_id in seen:
                raise ValidationError("scope_cue_duplicate", "cues")
            seen.add(cue_id)
            cues.append(_wire_span(cue_lookup[cue_id]) | {"kind": kind, "relation": relation})
    except ValidationError as exc:
        return _invalid(exc.code)
    except (ValueError, RecursionError):
        return _invalid("invalid_json")
    return {
        "status": "ok",
        "core": None if core_id is None else _wire_span(core_lookup[core_id]),
        "cues": cues,
    }
