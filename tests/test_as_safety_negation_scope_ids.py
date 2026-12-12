"""Source-only candidate ID contract tests, without completion requests."""

import hashlib
import json
from dataclasses import replace

import pytest

from experiments.as_safety_v2 import negation_scope_ids as ids
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline
from experiments.as_safety_v2.negation_scope import combine
from experiments.as_safety_v2.negation_scope_candidates import (
    ScopeCandidateInventory,
    generate_scope_candidates,
)
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

MESSAGE = "접점에서 불꽃이 나지 않았고 냄새도 나지 않았어요. 흔적은 사라졌습니다."
CLAUSES = split_clauses(MESSAGE)
ANCHOR = "접점에서 불꽃이 나지 않았고"
COORDINATE = [1, 0, len(ANCHOR)]


def candidate(id_, ci, quote, *, start=None):
    if start is None:
        start = CLAUSES[ci - 1].index(quote)
    end = start + len(quote)
    assert CLAUSES[ci - 1][start:end] == quote
    return SourceCandidate(id_, ci, start, end, quote, hashlib.sha256(quote.encode()).hexdigest())


CORE = (
    candidate("E001", 1, "접점에서 불꽃"),
    candidate("E002", 1, "불꽃"),
    candidate("E003", 1, "접점에서 불꽃이"),
)
CUES = (
    candidate("C001", 1, "나지 않", start=CLAUSES[0].index("나지 않")),
    candidate("C002", 1, "나지 않", start=CLAUSES[0].rindex("나지 않")),
    candidate("C003", 2, "사라졌습니다"),
    candidate("C004", 1, "나지 않았고"),
)
INVENTORY = ScopeCandidateInventory(
    hashlib.sha256(MESSAGE.encode()).hexdigest(),
    tuple(COORDINATE),
    "surface",
    CORE[:2],
    CUES[:3],
    CORE,
    CUES,
)
NEGATION = {"cue_id": "C001", "kind": "negation", "relation": "applies_to_event"}
OTHER = {"cue_id": "C002", "kind": "negation", "relation": "other_event"}
RESOLVED = {"cue_id": "C003", "kind": "resolved", "relation": "applies_to_event"}


def wire(c):
    return {"clause_index": c.clause_index, "start": c.start, "end": c.end, "quote": c.quote}


def decode(core_id, cues=(), inventory=INVENTORY):
    return ids.decode(
        json.dumps({"core_id": core_id, "cues": list(cues)}), MESSAGE, COORDINATE, inventory
    )


def test_request_keeps_source_prefix_and_only_retained_ids():
    messages, fmt = ids.build_request(MESSAGE, COORDINATE, INVENTORY)
    historical, _ = baseline.build_request("occurrence", MESSAGE, COORDINATE)
    assert messages[0] == historical[0]
    prompt = messages[1]["content"]
    assert prompt.split("\n\n", 2)[:2] == historical[1]["content"].split("\n\n", 2)[:2]
    assert "다른 사건의 부정을 대상 사건에 연결하지 마세요" in prompt
    assert "불확실은 미발생 부정이 아니고" in prompt
    assert "새 ID나 원문 구절을 만들지 마세요" in prompt
    for item in (*INVENTORY.core, *INVENTORY.cues):
        assert f'{item.id} [{item.clause_index}:{item.start}-{item.end}] "{item.quote}"' in prompt
    assert "E003" not in prompt and "C004" not in prompt
    assert fmt["type"] == "json_object"
    schema = fmt["schema"]
    assert schema["required"] == ["core_id", "cues"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["core_id"] == {
        "anyOf": [{"enum": ["E001", "E002"]}, {"type": "null"}]
    }
    cue_schema = schema["properties"]["cues"]
    assert cue_schema["maxItems"] == len(INVENTORY.cues)
    assert cue_schema["items"]["properties"]["cue_id"] == {"enum": ["C001", "C002", "C003"]}
    assert cue_schema["items"]["required"] == ["cue_id", "kind", "relation"]
    assert cue_schema["items"]["additionalProperties"] is False


def test_duplicate_quote_text_is_resolved_by_distinct_coordinates():
    assert CUES[0].quote == CUES[1].quote and CUES[0].start != CUES[1].start
    result = decode("E001", [NEGATION, OTHER, RESOLVED])
    assert result == {
        "status": "ok",
        "core": wire(CORE[0]),
        "cues": [
            wire(CUES[0]) | {"kind": "negation", "relation": "applies_to_event"},
            wire(CUES[1]) | {"kind": "negation", "relation": "other_event"},
            wire(CUES[2]) | {"kind": "resolved", "relation": "applies_to_event"},
        ],
    }
    assert combine({"status": "ok", "decision": "observed"}, result)["decision"] == "nonoccurring"


def test_missing_core_is_explicit_abstention_and_no_cue_is_distinct():
    assert decode(None) == {"status": "ok", "core": None, "cues": []}
    assert decode("E002") == {"status": "ok", "core": wire(CORE[1]), "cues": []}
    assert decode(None, [NEGATION])["status"] == "scope_abstain_inconsistent"


def test_empty_visible_role_list_schema_and_decoder_are_consistent():
    inv = replace(INVENTORY, core=(), cues=())
    _, fmt = ids.build_request(MESSAGE, COORDINATE, inv)
    assert fmt["schema"]["properties"] == {
        "core_id": {"type": "null"},
        "cues": {"type": "array", "minItems": 0, "maxItems": 0},
    }
    assert decode(None, inventory=inv) == {"status": "ok", "core": None, "cues": []}
    assert decode("E001", inventory=inv)["status"] == "scope_core_id_invalid"


@pytest.mark.parametrize("core_id", ["E003", "E999", "C001", False, 1, {}, " E001"])
def test_truncated_foreign_or_malformed_core_ids_are_rejected(core_id):
    assert decode(core_id) == {"status": "scope_core_id_invalid", "core": None, "cues": []}


@pytest.mark.parametrize("cue_id", ["C004", "C999", "E001", None, False, {}, " C001"])
def test_truncated_foreign_or_malformed_cue_ids_are_rejected(cue_id):
    assert decode("E001", [{**NEGATION, "cue_id": cue_id}]) == {
        "status": "scope_cue_id_invalid",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize(
    "cue,status",
    [
        (None, "scope_cue_fields_invalid"),
        ({**NEGATION, "quote": "직접 인용"}, "scope_cue_fields_invalid"),
        ({**NEGATION, "kind": "bogus"}, "scope_cue_kind_invalid"),
        ({**NEGATION, "kind": False}, "scope_cue_kind_invalid"),
        ({**NEGATION, "relation": "self"}, "scope_cue_relation_invalid"),
        ({**NEGATION, "relation": []}, "scope_cue_relation_invalid"),
    ],
)
def test_malformed_cue_contracts_are_not_partial_evidence(cue, status):
    assert decode("E001", [OTHER, cue]) == {"status": status, "core": None, "cues": []}


def test_duplicate_cue_id_rejected_even_with_different_relation():
    assert decode("E001", [NEGATION, {**NEGATION, "relation": "other_event"}]) == {
        "status": "scope_cue_duplicate",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("", "invalid_json"),
        ("[]", "scope_ids_fields_invalid"),
        ('{"core_id":null,"core_id":null,"cues":[]}', "duplicate_key"),
        ('{"core_id":null,"cues":[],"decision":"observed"}', "scope_ids_fields_invalid"),
        ('{"core_id":1e400,"cues":[]}', "nonfinite_number"),
        ('{"core_id":NaN,"cues":[]}', "nonfinite_number"),
        ('{"core_id":"E001","cues":null}', "scope_cues_invalid"),
    ],
)
def test_exact_strict_json_fields_and_failure_codes(raw, status):
    assert ids.decode(raw, MESSAGE, COORDINATE, INVENTORY) == {
        "status": status,
        "core": None,
        "cues": [],
    }


def _replace_generated(inv, role, changed):
    count = len(getattr(inv, role))
    return replace(inv, **{role: changed[:count], f"generated_{role}": changed})


@pytest.mark.parametrize(
    "inventory",
    [
        replace(INVENTORY, source_sha256="a" * 64),
        replace(INVENTORY, coordinate=(True, 0, len(ANCHOR))),
        replace(INVENTORY, coordinate=(1, 0, len(ANCHOR) - 1)),
        replace(INVENTORY, mode="bogus"),
        replace(INVENTORY, core=INVENTORY.core[::-1]),
        replace(INVENTORY, core=[*INVENTORY.core]),
        replace(INVENTORY, core=(replace(CORE[0], clause_index=True), CORE[1])),
        _replace_generated(INVENTORY, "core", (replace(CORE[0], id="C001"), *CORE[1:])),
        _replace_generated(INVENTORY, "core", (replace(CORE[0], start=False), *CORE[1:])),
        _replace_generated(INVENTORY, "core", (replace(CORE[0], quote="창작"), *CORE[1:])),
        _replace_generated(INVENTORY, "core", (replace(CORE[0], quote_sha256="b" * 64), *CORE[1:])),
        _replace_generated(INVENTORY, "core", (candidate("E001", 2, "사라졌습니다"), *CORE[1:])),
        _replace_generated(INVENTORY, "core", (CORE[0], replace(CORE[0], id="E002"), CORE[2])),
        _replace_generated(INVENTORY, "cues", (*CUES[:-1], replace(CUES[-1], end=9999))),
        replace(INVENTORY, generated_core=tuple(reversed(CORE))),
    ],
)
def test_forged_or_inconsistent_inventories_raise_before_model_contract(inventory):
    with pytest.raises(ValueError, match="scope candidate|scope core"):
        ids.build_request(MESSAGE, COORDINATE, inventory)
    with pytest.raises(ValueError, match="scope candidate|scope core"):
        ids.decode("{}", MESSAGE, COORDINATE, inventory)


def test_invalid_source_cannot_reuse_inventory():
    with pytest.raises(ValueError, match="source or anchor"):
        ids.build_request(MESSAGE + " 다른 문장.", COORDINATE, INVENTORY)


def test_surface_generator_integration_never_uses_gold_or_completion():
    inv = generate_scope_candidates(MESSAGE, COORDINATE, mode="surface")
    assert inv.core
    assert inv.cues
    messages, fmt = ids.build_request(MESSAGE, COORDINATE, inv)
    assert messages and fmt
    result = decode(inv.core[0].id, inventory=inv)
    assert result == {"status": "ok", "core": wire(inv.core[0]), "cues": []}
