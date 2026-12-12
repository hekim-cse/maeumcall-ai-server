"""Flat versus grouped ID scope wire and strict normalization contracts."""

import hashlib
import json
from dataclasses import replace

import pytest

from experiments.as_safety_v2 import negation_scope_group_ids as grouped
from experiments.as_safety_v2 import negation_scope_ids as flat
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline
from experiments.as_safety_v2.negation_scope import combine
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

MESSAGE = "접점에서 불꽃이 나지 않았고 냄새도 나지 않았어요. 흔적은 사라졌습니다."
CLAUSES = split_clauses(MESSAGE)
ANCHOR = "접점에서 불꽃이 나지 않았고"
COORDINATE = (1, 0, len(ANCHOR))


def candidate(i, clause, quote, start=None):
    start = CLAUSES[clause - 1].index(quote) if start is None else start
    end = start + len(quote)
    return SourceCandidate(
        i, clause, start, end, quote, hashlib.sha256(quote.encode("utf-8")).hexdigest()
    )


CORE = (candidate("E001", 1, "접점에서 불꽃"), candidate("E002", 1, "불꽃"))
CUES = (
    candidate("C001", 1, "나지 않", CLAUSES[0].index("나지 않")),
    candidate("C002", 1, "나지 않", CLAUSES[0].rindex("나지 않")),
    candidate("C003", 1, "나지 않았고"),
    candidate("C004", 2, "사라졌습니다"),
    candidate("C005", 1, "않았어요"),
)
INVENTORY = ScopeCandidateInventory(
    hashlib.sha256(MESSAGE.encode("utf-8")).hexdigest(),
    COORDINATE,
    "morphology",
    CORE,
    CUES[:4],
    CORE,
    CUES,
)
# Noncontiguous group IDs intentionally remain stable under retained caps.
GROUPS = {"C001": "G001", "C002": "G003", "C003": "G001", "C004": "G1000"}
NEGATION = {
    "group_id": "G001",
    "cue_id": "C001",
    "kind": "negation",
    "relation": "applies_to_event",
}
ALTERNATIVE = {**NEGATION, "cue_id": "C003"}
OTHER = {"group_id": "G003", "cue_id": "C002", "kind": "negation", "relation": "other_event"}
RESOLVED = {
    "group_id": "G1000",
    "cue_id": "C004",
    "kind": "resolved",
    "relation": "applies_to_event",
}


def _flat(cue):
    return {k: v for k, v in cue.items() if k != "group_id"}


def wire(candidate):
    return {
        "clause_index": candidate.clause_index,
        "start": candidate.start,
        "end": candidate.end,
        "quote": candidate.quote,
    }


def _decode(arm, core_id, cues=(), *, inventory=INVENTORY, groups=GROUPS):
    raw = json.dumps({"core_id": core_id, "cues": list(cues)})
    return grouped.decode(arm, raw, MESSAGE, COORDINATE, inventory, groups)


def test_flat_arm_request_unchanged_and_groups_not_exposed():
    request = grouped.build_request("compact", MESSAGE, COORDINATE, INVENTORY, GROUPS)
    assert request == flat.build_request(MESSAGE, COORDINATE, INVENTORY)
    assert "G001" not in request[0][1]["content"]
    assert "group_id" not in request[1]["schema"]["properties"]["cues"]["items"]["properties"]


def test_grouped_arm_same_candidates_and_source_prefix_different_schema():
    messages, fmt = grouped.build_request("grouped", MESSAGE, COORDINATE, INVENTORY, GROUPS)
    compact_messages, compact_fmt = grouped.build_request(
        "compact", MESSAGE, COORDINATE, INVENTORY, GROUPS
    )
    expected, _ = baseline.build_request("occurrence", MESSAGE, COORDINATE)
    assert messages[0] == compact_messages[0] == expected[0]
    assert (
        messages[1]["content"].split("\n\n", 2)[:2] == expected[1]["content"].split("\n\n", 2)[:2]
    )
    text = messages[1]["content"]
    for candidate in (*INVENTORY.core, *INVENTORY.cues):
        line = f'{candidate.id} [{candidate.clause_index}:{candidate.start}-{candidate.end}] "{candidate.quote}"'
        assert text.count(line) == compact_messages[1]["content"].count(line) == 1
    assert "C005" not in text
    assert text.index("그룹 G001:") < text.index("그룹 G003:") < text.index("그룹 G1000:")
    assert text.index("C001 [") < text.index("C003 [") < text.index("C002 [")
    assert "각 그룹에서 적절한 단서 한 개만" in text
    assert "적절한 단서가 없는 그룹은 생략" in text
    assert "그룹의 존재만으로 실제 단서라고 단정하지 마세요" in text
    assert "다른 사건의 부정을 대상 사건에 연결하지 마세요" in text
    schema = fmt["schema"]
    compact = compact_fmt["schema"]
    assert fmt["type"] == "json_object"
    assert schema["properties"]["core_id"] == compact["properties"]["core_id"]
    cue = schema["properties"]["cues"]
    assert cue["maxItems"] == 3
    assert cue["items"]["required"] == ["group_id", "cue_id", "kind", "relation"]
    assert cue["items"]["additionalProperties"] is False
    assert cue["items"]["properties"]["group_id"] == {"enum": ["G001", "G003", "G1000"]}
    assert (
        cue["items"]["properties"]["cue_id"]
        == compact["properties"]["cues"]["items"]["properties"]["cue_id"]
    )


def test_same_group_alternatives_legal_in_compact_but_rejected_in_grouped():
    result = _decode("compact", "E001", [_flat(NEGATION), _flat(ALTERNATIVE)])
    assert result["status"] == "ok" and result["group_status"] == "duplicate_group"
    assert [cue["quote"] for cue in result["cues"]] == ["나지 않", "나지 않았고"]
    assert _decode("grouped", "E001", [NEGATION, ALTERNATIVE]) == {
        "status": "scope_cue_duplicate",
        "group_status": "duplicate_group",
        "core": None,
        "cues": [],
    }


def test_grouped_selects_sparse_subset_without_forcing_all_groups():
    result = _decode("grouped", "E001", [OTHER, RESOLVED])
    assert result == {
        "status": "ok",
        "group_status": "ok",
        "core": wire(CORE[0]),
        "cues": [
            wire(CUES[1]) | {"kind": "negation", "relation": "other_event"},
            wire(CUES[3]) | {"kind": "resolved", "relation": "applies_to_event"},
        ],
    }
    assert combine({"status": "ok", "decision": "observed"}, result)["decision"] == "nonoccurring"
    assert _decode("grouped", "E002") == {
        "status": "ok",
        "group_status": "ok",
        "core": wire(CORE[1]),
        "cues": [],
    }


def test_identical_text_at_distinct_coordinates_maps_to_distinct_groups():
    result = _decode("grouped", "E001", [NEGATION, OTHER])
    assert result["status"] == result["group_status"] == "ok"
    assert result["cues"][0]["quote"] == result["cues"][1]["quote"]
    assert result["cues"][0]["start"] != result["cues"][1]["start"]


@pytest.mark.parametrize("arm", grouped.ARMS)
def test_explicit_abstention_requires_empty_cues(arm):
    assert _decode(arm, None) == {"status": "ok", "group_status": "ok", "core": None, "cues": []}
    cue = NEGATION if arm == "grouped" else _flat(NEGATION)
    assert _decode(arm, None, [cue]) == {
        "status": "scope_abstain_inconsistent",
        "group_status": "decode_invalid",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize("group_id", ["G000", "G002", "C001", None, 1, [], "G01", " ", "G001 "])
def test_unknown_group_ids_are_rejected(group_id):
    result = _decode("grouped", "E001", [{**NEGATION, "group_id": group_id}])
    assert result == {
        "status": "scope_cue_id_invalid",
        "group_status": "group_id_invalid",
        "core": None,
        "cues": [],
    }


def test_mismatched_group_and_cue_id_rejected():
    result = _decode("grouped", "E001", [{**NEGATION, "group_id": "G003"}])
    assert result == {
        "status": "scope_cue_id_invalid",
        "group_status": "cue_group_mismatch",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize("cue_id", ["C005", "E001", "C999", False, {}, None, " ", "C001 "])
def test_cue_id_must_be_visible_and_correct_role(cue_id):
    result = _decode("grouped", "E001", [{**NEGATION, "cue_id": cue_id}])
    assert result == {
        "status": "scope_cue_id_invalid",
        "group_status": "decode_invalid",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize("cue", [None, _flat(NEGATION), {**NEGATION, "extra": True}])
def test_grouped_shape_requires_exact_four_cue_fields(cue):
    assert _decode("grouped", "E001", [cue]) == {
        "status": "scope_cue_fields_invalid",
        "group_status": "group_fields_invalid",
        "core": None,
        "cues": [],
    }


def test_duplicate_cue_also_duplicate_group():
    assert _decode("grouped", "E001", [NEGATION, NEGATION]) == {
        "status": "scope_cue_duplicate",
        "group_status": "duplicate_group",
        "core": None,
        "cues": [],
    }
    result = _decode("compact", "E001", [_flat(NEGATION), _flat(NEGATION)])
    assert result["status"] == "scope_cue_duplicate" and result["group_status"] == "decode_invalid"


@pytest.mark.parametrize("arm", grouped.ARMS)
@pytest.mark.parametrize(
    "field,value,status",
    [
        ("kind", "invalid", "scope_cue_kind_invalid"),
        ("relation", "invalid", "scope_cue_relation_invalid"),
        ("kind", None, "scope_cue_kind_invalid"),
        ("relation", 0, "scope_cue_relation_invalid"),
        ("kind", " ", "scope_cue_kind_invalid"),
        ("relation", " ", "scope_cue_relation_invalid"),
        ("kind", "negation ", "scope_cue_kind_invalid"),
        ("relation", "applies_to_event ", "scope_cue_relation_invalid"),
    ],
)
def test_grouped_label_validation_uses_historical_contract(arm, field, value, status):
    cue = NEGATION if arm == "grouped" else _flat(NEGATION)
    assert _decode(arm, "E001", [{**cue, field: value}]) == {
        "status": status,
        "group_status": "decode_invalid",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize("arm", grouped.ARMS)
@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("", "invalid_json"),
        (" \t\n ", "invalid_json"),
        ("[]", "scope_ids_fields_invalid"),
        ('{"core_id":null,"cues":[],"extra":true}', "scope_ids_fields_invalid"),
        ('{"core_id":null,"core_id":null,"cues":[]}', "duplicate_key"),
        ('{"core_id":1e400,"cues":[]}', "nonfinite_number"),
        ('{"core_id":null,"cues":null}', "scope_cues_invalid"),
        ('{"core_id":"E999","cues":[]}', "scope_core_id_invalid"),
        ('{"core_id":" ","cues":[]}', "scope_core_id_invalid"),
        ('{"core_id":"E001 ","cues":[]}', "scope_core_id_invalid"),
    ],
)
def test_strict_parser_and_core_shape_errors_identical(arm, raw, status):
    assert grouped.decode(arm, raw, MESSAGE, COORDINATE, INVENTORY, GROUPS) == {
        "status": status,
        "group_status": "decode_invalid",
        "core": None,
        "cues": [],
    }


@pytest.mark.parametrize("arm", grouped.ARMS)
@pytest.mark.parametrize(
    "groups",
    [
        {},
        {**GROUPS, "C005": "G004"},
        {**GROUPS, "C004": "G001"},
        {**GROUPS, "C002": "G00"},
        {**GROUPS, "C002": "G0001"},
        {**GROUPS, "C002": True},
    ],
)
def test_bad_partition_rejected_as_caller_error_before_model_validation(arm, groups):
    with pytest.raises(ValueError, match="scope cue group"):
        grouped.build_request(arm, MESSAGE, COORDINATE, INVENTORY, groups)
    with pytest.raises(ValueError, match="scope cue group"):
        grouped.decode(arm, "{}", MESSAGE, COORDINATE, INVENTORY, groups)


def test_empty_visible_groups_and_schema_do_not_force_selection():
    inv = replace(INVENTORY, cues=())
    _, fmt = grouped.build_request("grouped", MESSAGE, COORDINATE, inv, {})
    assert fmt["schema"]["properties"]["cues"] == {"type": "array", "minItems": 0, "maxItems": 0}
    assert _decode("grouped", "E001", inventory=inv, groups={})["status"] == "ok"


def test_inventory_provenance_still_checked_by_flat_contract():
    inv = replace(INVENTORY, source_sha256="a" * 64)
    with pytest.raises(ValueError, match="source or anchor identity"):
        grouped.build_request("grouped", MESSAGE, COORDINATE, inv, GROUPS)
    with pytest.raises(ValueError, match="source or anchor identity"):
        grouped.decode("compact", "{}", MESSAGE, COORDINATE, inv, GROUPS)


@pytest.mark.parametrize("arm", grouped.ARMS)
def test_json_outer_whitespace_is_distinct_from_empty_response(arm):
    # Surrounding JSON whitespace is legal; an explicit null/empty payload
    # still communicates abstention, unlike a whitespace-only response.
    raw = ' \n{"core_id":null,"cues":[]}\t '
    assert grouped.decode(arm, raw, MESSAGE, COORDINATE, INVENTORY, GROUPS) == {
        "status": "ok",
        "group_status": "ok",
        "core": None,
        "cues": [],
    }
