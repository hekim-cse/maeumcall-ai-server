"""Development-only flat versus group-aware scope ID selection over one inventory.

The groups are source-coordinate proposals, not evidence of semantic identity.
Both arms see the same compact candidate spans. The flat arm keeps the old
wire contract; the grouped arm changes presentation and imposes at most one
selection in each retained group. This is a joint presentation/constraint
comparison, not an isolated causal test of semantic grouping.
"""

from __future__ import annotations

import json
import re

from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as historical
from experiments.as_safety_v2.json_contract import ValidationError
from experiments.as_safety_v2.negation_scope import MAX_CUES
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.semantic_occurrence_ablation import _FOOTER
from experiments.as_safety_v2.staged_event_ablation_v2 import parse_finite_model_json

ARMS = ("compact", "grouped")
GROUP_STATUSES = (
    "ok",
    "duplicate_group",
    "group_id_invalid",
    "cue_group_mismatch",
    "group_fields_invalid",
    "decode_invalid",
    "not_evaluated",
)
_GROUP_INSTRUCTION = (
    "단서 그룹은 비슷한 원문 경계의 선택지입니다. 그룹의 존재만으로 실제 단서라고 단정하지 마세요. "
    "각 그룹에서 적절한 단서 한 개만 고르고, 적절한 단서가 없는 그룹은 생략하세요. "
    "group_id는 그 cue_id가 표시된 G ID여야 합니다. 동일 group_id를 중복 선택하지 마세요. "
    "그룹을 전부 채울 필요가 없습니다. 서로 다른 그룹의 적절한 단서는 모두 선택할 수 있습니다. "
    "cue 객체는 group_id, cue_id, kind, relation입니다."
)
_FLAT_SCHEMA_SUFFIX = "cue 객체는 cue_id, kind, relation입니다. 동일 cue_id를 중복 선택하지 마세요."


def _check_arm(arm):
    if type(arm) is not str or arm not in ARMS:
        raise ValueError("unknown scope group selection arm")


def _group_number(group):
    if type(group) is not str or not re.fullmatch(r"G[0-9]{3,}", group):
        raise ValueError("scope cue group ID differs")
    n = int(group[1:])
    if n < 1 or group != f"G{n:03}":
        raise ValueError("scope cue group ID differs")
    return n


def _checked_groups(message, coordinate, inventory, groups):
    core, cues = ids._checked_inventory(message, coordinate, inventory)
    if (
        type(groups) is not dict
        or any(type(key) is not str for key in groups)
        or set(groups) != set(cues)
    ):
        raise ValueError("scope cue group visible membership differs")
    members = {}
    # Preserve visible candidate order in each group; group IDs themselves
    # are sorted in source-derived numeric order, including allowed gaps.
    for cue_id, candidate in cues.items():
        group_id = groups[cue_id]
        _group_number(group_id)
        group = members.setdefault(group_id, [])
        if group and group[0].clause_index != candidate.clause_index:
            raise ValueError("scope cue group crosses source clauses")
        group.append(candidate)
    ordered = {key: tuple(members[key]) for key in sorted(members, key=_group_number)}
    return core, cues, ordered


def build_request(
    arm: str,
    message: str,
    coordinate: object,
    inventory: ScopeCandidateInventory,
    groups: dict[str, str],
):
    """Render the identical visible inventory under the two declared contracts."""
    _check_arm(arm)
    core, _, members = _checked_groups(message, coordinate, inventory, groups)
    messages, fmt = ids.build_request(message, coordinate, inventory)
    if arm == "compact":
        return messages, fmt

    historical_messages, _ = historical.build_request("occurrence", message, coordinate)
    content = historical_messages[1]["content"]
    suffix = historical._INSTRUCTIONS["occurrence"] + _FOOTER
    if not content.endswith(suffix) or not ids._INSTRUCTION.endswith(_FLAT_SCHEMA_SUFFIX):
        raise ValueError("scope request instruction suffix differs")
    group_lines = (
        "\n".join(
            f"그룹 {group_id}:\n" + ids._choice_lines(candidates)
            for group_id, candidates in members.items()
        )
        or "(후보 없음)"
    )
    messages[1]["content"] = (
        content.removesuffix(suffix)
        + "사건 핵심 후보 (ID [문장:시작-끝] 구절):\n"
        + ids._choice_lines(core.values())
        + "\n\n전체 원문 단서 그룹 (G ID와 소속 C ID [문장:시작-끝] 구절):\n"
        + group_lines
        + "\n\n"
        + ids._INSTRUCTION.removesuffix(_FLAT_SCHEMA_SUFFIX)
        + _GROUP_INSTRUCTION
    )
    # The grammar constrains both ID enums. Their cross-membership and the
    # one-selection-per-group invariant are strict runtime checks because
    # the compact sparse array does not enumerate all group/ID combinations.
    cues_schema = fmt["schema"]["properties"]["cues"]
    cues_schema["maxItems"] = min(MAX_CUES, len(members))
    if members:
        cue_schema = cues_schema["items"]
        cue_schema["properties"] = {
            "group_id": {"enum": list(members)},
            **cue_schema["properties"],
        }
        cue_schema["required"] = ["group_id", *cue_schema["required"]]
    return messages, fmt


def _group_invalid(status, group_status="decode_invalid"):
    return {"status": status, "core": None, "cues": [], "group_status": group_status}


def _position(span):
    return span["clause_index"], span["start"], span["end"]


def _compact_decode(raw, message, coordinate, inventory, groups, cues):
    result = ids.decode(raw, message, coordinate, inventory)
    if result["status"] != "ok":
        return result | {"group_status": "decode_invalid"}
    by_position = {ids._position(candidate): groups[cid] for cid, candidate in cues.items()}
    chosen = [by_position[_position(cue)] for cue in result["cues"]]
    return result | {"group_status": "duplicate_group" if len(set(chosen)) != len(chosen) else "ok"}


def decode(
    arm: str,
    raw: str,
    message: str,
    coordinate: object,
    inventory: ScopeCandidateInventory,
    groups: dict[str, str],
) -> dict:
    """Normalize selected IDs to exact source spans; group violations fail closed.

    Flat same-group selections remain valid and are reported, not repaired.
    Grouped violations retain a finite existing scope error code and an
    additional group-status diagnostic; no partial evidence is accepted.
    """
    _check_arm(arm)
    core, cues, members = _checked_groups(message, coordinate, inventory, groups)
    if arm == "compact":
        return _compact_decode(raw, message, coordinate, inventory, groups, cues)
    try:
        value = parse_finite_model_json(raw)
    except ValidationError as exc:
        return _group_invalid(exc.code)
    except (ValueError, RecursionError):
        return _group_invalid("invalid_json")
    if type(value) is not dict or set(value) != {"core_id", "cues"}:
        return _group_invalid("scope_ids_fields_invalid")
    core_id, selected = value["core_id"], value["cues"]
    if core_id is not None and (type(core_id) is not str or core_id not in core):
        return _group_invalid("scope_core_id_invalid")
    if type(selected) is not list or len(selected) > min(MAX_CUES, len(cues)):
        return _group_invalid("scope_cues_invalid")
    if core_id is None and selected:
        return _group_invalid("scope_abstain_inconsistent")
    seen_groups = set()
    flat_cues = []
    for cue in selected:
        if type(cue) is not dict or set(cue) != {"group_id", "cue_id", "kind", "relation"}:
            return _group_invalid("scope_cue_fields_invalid", "group_fields_invalid")
        group_id, cue_id = cue["group_id"], cue["cue_id"]
        if type(group_id) is not str or group_id not in members:
            return _group_invalid("scope_cue_id_invalid", "group_id_invalid")
        if type(cue_id) is not str or cue_id not in cues:
            return _group_invalid("scope_cue_id_invalid")
        if groups[cue_id] != group_id:
            return _group_invalid("scope_cue_id_invalid", "cue_group_mismatch")
        if group_id in seen_groups:
            return _group_invalid("scope_cue_duplicate", "duplicate_group")
        seen_groups.add(group_id)
        flat_cues.append({key: cue[key] for key in ("cue_id", "kind", "relation")})
    # Delegate the original strict cue kind/relation validation and source
    # coordinate normalization. The sparse omitted groups require no repair.
    normalized = ids.decode(
        json.dumps({"core_id": core_id, "cues": flat_cues}, ensure_ascii=False),
        message,
        coordinate,
        inventory,
    )
    return normalized | {"group_status": "ok" if normalized["status"] == "ok" else "decode_invalid"}
