"""Frozen Stage3 enum-order and candidate-ID ablations.

Enum arms only reorder non-abstention values in the schema. ID permutation
keeps the semantic candidate order in both prompt and schema; each cluster's
bijection is decoded before the existing span validator sees the response.
No reviewed answers enter request construction or wire-ID mapping.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import replace

from experiments.as_safety_filtered_group_selection import _format_group
from experiments.as_safety_staged_event_selection import (
    ABSTENTION,
    _stage_inputs,
    _validate_values,
    build_stage_request,
    validate_stage_response,
)
from experiments.as_safety_v2.json_contract import ValidationError, parse_model_json
from experiments.as_safety_v2.quotes import split_clauses

ARMS = ("original", "enum_reverse", "enum_shuffle", "id_shuffle")
SHUFFLE_SEED = 20261209


def _permutation(domain, message, rep, ids):
    raw = json.dumps([SHUFFLE_SEED, domain, message, rep], ensure_ascii=False).encode("utf-8")
    rng = random.Random(int.from_bytes(hashlib.sha256(raw).digest(), "big"))
    shuffled = list(ids)
    rng.shuffle(shuffled)
    # A multi-candidate ID intervention must actually change IDs. The fixed
    # fallback rotates only if the seeded permutation is the identity.
    if domain == "id_shuffle" and len(ids) > 1 and tuple(shuffled) == ids:
        shuffled = shuffled[1:] + shuffled[:1]
    return tuple(shuffled)


def _layout(arm, message, lattice, gate_labels, state):
    if arm not in ARMS:
        raise ValidationError("span_enum_id_arm_invalid", "arm")
    groups, active, clusters, options = _stage_inputs(3, message, lattice, gate_labels, state)
    if not options:
        return {}, {
            "group_candidate_ids": {},
            "cluster_enum_ids": {},
            "canonical_to_wire": {},
            "wire_to_canonical": {},
            "wire_cluster_enum_ids": {},
        }
    members = {
        rep: tuple(groups[gid] for gid in active if state["clusters"][gid] == rep)
        for rep in clusters
    }
    group_candidate_ids = {
        group.id: tuple(c.id for c in group.candidates)
        for cluster_groups in members.values()
        for group in cluster_groups
    }
    canonical_to_wire = {}
    cluster_enum_ids = {}
    for rep, choices in options.items():
        ids = tuple(c.id for group in members[rep] for c in group.candidates)
        if choices != (ABSTENTION, *ids):
            raise ValidationError("span_enum_id_options_mismatch", rep)
        remapped = _permutation("id_shuffle", message, rep, ids) if arm == "id_shuffle" else ids
        if len(set(ids)) != len(ids) or any(pid in canonical_to_wire for pid in ids):
            raise ValidationError("span_enum_id_candidate_duplicate", rep)
        canonical_to_wire.update(zip(ids, remapped, strict=True))
        if arm == "enum_reverse":
            ids = ids[::-1]
        elif arm == "enum_shuffle":
            ids = _permutation("enum_shuffle", message, rep, ids)
        cluster_enum_ids[rep] = ids
    wire_to_canonical = {wire: pid for pid, wire in canonical_to_wire.items()}
    if len(wire_to_canonical) != len(canonical_to_wire):
        raise ValidationError("span_enum_id_candidate_duplicate", "mapping")
    return members, {
        "group_candidate_ids": group_candidate_ids,
        "cluster_enum_ids": cluster_enum_ids,
        "canonical_to_wire": canonical_to_wire,
        "wire_to_canonical": wire_to_canonical,
        "wire_cluster_enum_ids": {
            rep: tuple(canonical_to_wire[pid] for pid in ids)
            for rep, ids in cluster_enum_ids.items()
        },
    }


def candidate_metadata(arm, message, lattice, gate_labels, state):
    """Audit semantic prompt/enum order and the reversible wire-ID mapping."""
    return _layout(arm, message, lattice, gate_labels, state)[1]


def _source_block(members, mapping):
    return "\n".join(
        f"사건 묶음 {rep}:\n"
        + "\n".join(
            _format_group(
                replace(
                    group, candidates=tuple(replace(c, id=mapping[c.id]) for c in group.candidates)
                )
            )
            for group in groups
        )
        for rep, groups in members.items()
    )


def build_request(arm, message, lattice, gate_labels, state):
    """Return one-factor request with unchanged canonical candidate metadata."""
    members, metadata = _layout(arm, message, lattice, gate_labels, state)
    baseline = build_stage_request(3, message, lattice, gate_labels, state)
    if baseline is None or arm == "original":
        return baseline
    properties = baseline["schema"]["properties"]
    original = candidate_metadata("original", message, lattice, gate_labels, state)
    if tuple(properties) != tuple(original["cluster_enum_ids"]) or any(
        prop != {"enum": [ABSTENTION, *original["cluster_enum_ids"][rep]]}
        for rep, prop in properties.items()
    ):
        raise ValidationError("span_enum_id_schema_mismatch", "schema")
    schema = {
        **baseline["schema"],
        "properties": {
            rep: {"enum": [ABSTENTION, *ids]}
            for rep, ids in metadata["wire_cluster_enum_ids"].items()
        },
    }
    if arm != "id_shuffle":
        return {**baseline, "schema": schema}
    # Verify the exact source block prefix before replacing only candidate
    # labels. Source text and quote substrings can themselves contain IDs.
    clauses = "\n".join(f"{i}. {part}" for i, part in enumerate(split_clauses(message), 1))
    header = f"번호 문장:\n{clauses}\n\n원문 후보:\n"
    old_prefix = header + _source_block(members, original["canonical_to_wire"]) + "\n\n"
    content = baseline["messages"][1]["content"]
    if not content.startswith(old_prefix):
        raise ValidationError("span_enum_id_prefix_mismatch", "messages")
    new_content = (
        header
        + _source_block(members, metadata["canonical_to_wire"])
        + "\n\n"
        + content[len(old_prefix) :]
    )
    return {
        **baseline,
        "schema": schema,
        "messages": [baseline["messages"][0], {**baseline["messages"][1], "content": new_content}],
    }


def validate_response(arm, raw, message, lattice, gate_labels, state):
    """Reject invalid wire choices and return original, coordinate-bound IDs."""
    metadata = candidate_metadata(arm, message, lattice, gate_labels, state)
    if arm == "id_shuffle":
        allowed = {
            rep: (ABSTENTION, *ids) for rep, ids in metadata["wire_cluster_enum_ids"].items()
        }
        if not allowed:
            raise ValidationError("stage_skipped", "stage")
        payload = parse_model_json(raw)
        _validate_values(payload, allowed, "spans")
        decoded = {
            rep: ABSTENTION if wire == ABSTENTION else metadata["wire_to_canonical"][wire]
            for rep, wire in payload.items()
        }
        raw = json.dumps(decoded, ensure_ascii=False)
    return {"spans": validate_stage_response(3, raw, message, lattice, gate_labels, state)["spans"]}
