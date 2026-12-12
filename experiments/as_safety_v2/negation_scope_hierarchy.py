"""Development-only hierarchy: cue selection, kind, and independent relation.

Selection fixes grounded source IDs (at most one per source-derived group).
The two label stages see exactly those IDs and the selected core, not reference
labels, alternate choices, or each other's predictions. Strict exact-set
labeling cannot repair, invent, drop, or substitute upstream selections.
Only a complete valid chain can supply evidence to the historical gate.
"""

from __future__ import annotations

from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS, MAX_CUES
from experiments.as_safety_v2.negation_scope_group_ids import _checked_groups
from experiments.as_safety_v2.semantic_occurrence_ablation import _FOOTER
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

_LABEL_OPTIONS = {"kind": CUE_KINDS, "relation": CUE_RELATIONS}
_SELECTION_INSTRUCTION = (
    "고정 후보가 가리키는 위험 사건의 핵심 구절과 전체 원문의 발생 상태 단서 구절을 각각 찾으세요. "
    "핵심 구절은 위험 현상과 대상이 드러나는 연속 원문이며, 발생·부정·가정 판단 부분을 빼되 "
    "사건을 식별하는 동작의 어간은 유지할 수 있습니다. "
    "단서는 명시적 부정, 아직 일어나지 않은 가정이나 미래 가능성, 발생 확인 불가 또는 "
    "이미 해결되었다는 명시적인 진술을 표현하는 구절입니다. "
    "일반 고장·수리 요청·위치·후속 행동이나 과거 발생 보고만으로는 단서가 아닙니다. "
    "다른 사건에 실제로 쓰인 단서도 찾되, 지금은 단서 종류나 수식 관계를 분류하지 마세요. "
    "그룹은 비슷한 원문 경계의 선택지일 뿐 단서 존재의 증거가 아닙니다. "
    "그룹별로 가장 적절한 단서 한 개만 선택하고, 적절한 단서 후보가 없으면 그룹을 생략하세요. "
    "단서 후보가 하나도 적절하지 않으면 cue_ids는 빈 배열입니다. "
    "core_id는 E ID 또는 null, cue_ids는 선택한 C ID 배열입니다. "
    "같은 문구가 반복되면 문장 번호와 시작·끝 위치를 확인하고 새 ID나 구절을 만들지 마세요. "
    "core를 식별할 수 없거나 적절한 핵심 후보가 없으면 null과 빈 배열을 반환하세요. "
    "그룹 ID는 반환하지 마세요. 최종 발생 분류와 안전 조치는 만들지 마세요. "
    'JSON 객체 {"core_id": ID 또는 null, "cue_ids": 배열} 하나만 반환하세요.'
)
_LABEL_INSTRUCTIONS = {
    "kind": (
        "선택된 각 단서 구절의 종류만 원문 문맥으로 분류하세요. "
        "명시적 부정은 negation, 아직 일어나지 않은 가정이나 미래 가능성은 hypothetical, "
        "발생 확인 불가는 uncertainty, 이미 해결되었다는 명시적 진술은 resolved입니다. "
        "불확실은 미발생 부정이 아니고 과거 발생 보고만으로는 해결이 아닙니다. "
        "단서가 어느 사건을 수식하는지, 최종 발생 상태나 조치는 분류하지 마세요. "
    ),
    "relation": (
        "선택된 각 단서 구절이 어떤 사건을 수식하는지만 원문 문맥으로 분류하세요. "
        "지정된 핵심 구절의 사건 자체를 수식하면 applies_to_event, "
        "다른 사건이나 별개 고장만 수식하면 other_event, 무엇을 수식하는지 "
        "불명확하면 unresolved입니다. "
        "다른 사건의 부정을 지정된 사건에 연결하지 마세요. "
        "단서 종류, 최종 발생 상태나 조치는 분류하지 마세요. "
    ),
}


def _source_messages(message, coordinate):
    messages, _ = historical.build_request("occurrence", message, coordinate)
    content = messages[1]["content"]
    suffix = historical._INSTRUCTIONS["occurrence"] + _FOOTER
    if not content.endswith(suffix):
        raise ValueError("historical diagnostic instruction suffix differs")
    messages[1]["content"] = content.removesuffix(suffix)
    return messages


def _label_options(stage):
    if type(stage) is not str or stage not in _LABEL_OPTIONS:
        raise ValueError("unknown hierarchy label stage")
    return _LABEL_OPTIONS[stage]


def _wire_schema(properties):
    return {
        "type": "json_object",
        "schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


def build_selection(message, coordinate, inventory, groups):
    """Render the entire fixed compact inventory, without type or edge output."""
    core, cues, members = _checked_groups(message, coordinate, inventory, groups)
    messages = _source_messages(message, coordinate)
    group_lines = (
        "\n".join(
            f"그룹 {group_id}:\n" + ids._choice_lines(candidates)
            for group_id, candidates in members.items()
        )
        or "(후보 없음)"
    )
    messages[1]["content"] += (
        "사건 핵심 후보 (ID [문장:시작-끝] 구절):\n"
        + ids._choice_lines(core.values())
        + "\n\n전체 원문 단서 그룹 (G ID와 소속 C ID [문장:시작-끝] 구절):\n"
        + group_lines
        + "\n\n"
        + _SELECTION_INSTRUCTION
    )
    core_schema = {"anyOf": [{"enum": list(core)}, {"type": "null"}]} if core else {"type": "null"}
    cue_schema = {"type": "array", "minItems": 0, "maxItems": min(MAX_CUES, len(members))}
    if cues:
        cue_schema["items"] = {"enum": list(cues)}
    return messages, _wire_schema({"core_id": core_schema, "cue_ids": cue_schema})


def _selection_invalid(status):
    return {"status": status, "core_id": None, "cue_ids": []}


def _selection_value(value, core, cues, groups):
    if type(value) is not dict or set(value) != {"core_id", "cue_ids"}:
        raise ValidationError("scope_ids_fields_invalid", "selection")
    core_id, selected = value["core_id"], value["cue_ids"]
    if core_id is not None and (type(core_id) is not str or core_id not in core):
        raise ValidationError("scope_core_id_invalid", "core_id")
    if type(selected) is not list or len(selected) > min(MAX_CUES, len(cues)):
        raise ValidationError("scope_cues_invalid", "cue_ids")
    if core_id is None and selected:
        raise ValidationError("scope_abstain_inconsistent", "selection")
    seen_groups = set()
    for cue_id in selected:
        if type(cue_id) is not str or cue_id not in cues:
            raise ValidationError("scope_cue_id_invalid", "cue_ids")
        group_id = groups[cue_id]
        if group_id in seen_groups:
            raise ValidationError("scope_cue_duplicate", "cue_ids")
        seen_groups.add(group_id)
    # Canonicalize valid IDs to visible inventory order, not model emission
    # order, for deterministic downstream request bytes.
    return {"status": "ok", "core_id": core_id, "cue_ids": [cid for cid in cues if cid in selected]}


def decode_selection(raw, message, coordinate, inventory, groups):
    """Select only visible IDs; group membership is derived, never predicted."""
    core, cues, _ = _checked_groups(message, coordinate, inventory, groups)
    try:
        return _selection_value(parse_finite_model_json(raw), core, cues, groups)
    except ValidationError as exc:
        return _selection_invalid(exc.code)
    except (ValueError, RecursionError):
        return _selection_invalid("invalid_json")


def _checked_status(status):
    if type(status) is not str or not status or status != status.strip():
        raise ValueError("hierarchy stage status differs")


def _checked_selection(selection, core, cues, groups):
    """Require our *canonical* normalized result (or a normalized failure)."""
    if type(selection) is not dict or set(selection) != {"status", "core_id", "cue_ids"}:
        raise ValueError("normalized hierarchy selection fields differ")
    _checked_status(selection["status"])
    if selection["status"] != "ok":
        if selection != _selection_invalid(selection["status"]):
            raise ValueError("invalid hierarchy selection must have no predictions")
        return
    value = {key: selection[key] for key in ("core_id", "cue_ids")}
    if selection != _selection_value(value, core, cues, groups):
        raise ValueError("hierarchy selection not canonical")


def _selected_lookups(message, coordinate, inventory, groups, selection):
    core, cues, _ = _checked_groups(message, coordinate, inventory, groups)
    _checked_selection(selection, core, cues, groups)
    if selection["status"] != "ok" or not selection["cue_ids"]:
        raise ValueError("label stage requires valid nonempty hierarchy selection")
    return core[selection["core_id"]], [cues[cid] for cid in selection["cue_ids"]]


def build_labels(stage, message, coordinate, inventory, groups, selection):
    """Render one independent label head over the frozen nonempty selection."""
    options = _label_options(stage)
    chosen_core, chosen_cues = _selected_lookups(message, coordinate, inventory, groups, selection)
    messages = _source_messages(message, coordinate)
    messages[1]["content"] += (
        "선택된 사건 핵심 (ID [문장:시작-끝] 구절):\n"
        + ids._choice_lines([chosen_core])
        + "\n\n선택된 단서 구절 (ID [문장:시작-끝] 구절):\n"
        + ids._choice_lines(chosen_cues)
        + "\n\n"
        + _LABEL_INSTRUCTIONS[stage]
        + "선택된 C ID 전부에 대해 각 분류값 한 개를 반드시 반환하세요. "
        "선택된 ID를 누락·추가·변경하거나 새 원문 구절을 만들지 마세요. "
        'JSON 객체 {"labels": {선택된 C ID: 지정된 분류값}} 하나만 반환하세요.'
    )
    properties = {candidate.id: {"enum": list(options)} for candidate in chosen_cues}
    return messages, _wire_schema(
        {
            "labels": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            }
        }
    )


def _labels_invalid(status):
    return {"status": status, "labels": {}}


def _labels_value(stage, value, selected_ids):
    if (
        type(value) is not dict
        or set(value) != {"labels"}
        or type(value["labels"]) is not dict
        or set(value["labels"]) != set(selected_ids)
    ):
        raise ValidationError("scope_cue_fields_invalid", "labels")
    labels = value["labels"]
    options = _label_options(stage)
    if any(type(label) is not str or label not in options for label in labels.values()):
        raise ValidationError(f"scope_cue_{stage}_invalid", "labels")
    return {"status": "ok", "labels": {cid: labels[cid] for cid in selected_ids}}


def decode_labels(stage, raw, message, coordinate, inventory, groups, selection):
    """Return a complete exact-ID map or an empty failed head, never partial."""
    _label_options(stage)
    _selected_lookups(message, coordinate, inventory, groups, selection)
    try:
        return _labels_value(stage, parse_finite_model_json(raw), selection["cue_ids"])
    except ValidationError as exc:
        return _labels_invalid(exc.code)
    except (ValueError, RecursionError):
        return _labels_invalid("invalid_json")


def _checked_labels(stage, value, selected_ids):
    if type(value) is not dict or set(value) != {"status", "labels"}:
        raise ValueError("normalized hierarchy labels fields differ")
    _checked_status(value["status"])
    if value["status"] != "ok":
        if value != _labels_invalid(value["status"]):
            raise ValueError("invalid hierarchy labels must have no predictions")
        return
    _labels_value(stage, {"labels": value["labels"]}, selected_ids)


def combine(selection, kind, relation, message, coordinate, inventory, groups):
    """Combine a valid complete pipeline into prior coordinate-native evidence.

    When a required label head is missing or invalid, emit no evidence. With
    a valid empty selection, no label head is planned; its core (if selected)
    remains valid with no cues. Invalid normalized shapes are caller errors.
    """
    core, cues, _ = _checked_groups(message, coordinate, inventory, groups)
    _checked_selection(selection, core, cues, groups)
    if selection["status"] != "ok" or not selection["cue_ids"]:
        if kind is not None or relation is not None:
            raise ValueError("unexpected hierarchy label stage for empty or failed selection")
        if selection["status"] != "ok":
            return ids._invalid(selection["status"])
        return {
            "status": "ok",
            "core": None
            if selection["core_id"] is None
            else ids._wire_span(core[selection["core_id"]]),
            "cues": [],
        }
    for stage, output in (("kind", kind), ("relation", relation)):
        if output is not None:
            _checked_labels(stage, output, selection["cue_ids"])
    for output in (kind, relation):
        if output is None:
            return ids._invalid("scope_cue_fields_invalid")
        if output["status"] != "ok":
            return ids._invalid(output["status"])
    return {
        "status": "ok",
        "core": ids._wire_span(core[selection["core_id"]]),
        "cues": [
            ids._wire_span(cues[cid])
            | {"kind": kind["labels"][cid], "relation": relation["labels"][cid]}
            for cid in selection["cue_ids"]
        ],
    }
