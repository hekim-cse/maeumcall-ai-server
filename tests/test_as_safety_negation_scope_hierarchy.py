"""Development hierarchy contract: source IDs, independent heads, no repair."""

import hashlib
import json
import re
from dataclasses import replace

import pytest

from experiments.as_safety_v2 import negation_scope_hierarchy as hierarchy
from experiments.as_safety_v2 import negation_scope_ids as flat
from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS
from experiments.as_safety_v2.negation_scope import combine as gate
from experiments.as_safety_v2.negation_scope_candidates import ScopeCandidateInventory
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.source_lattice import SourceCandidate

MESSAGE = "접점에서 불꽃이 나지 않았고 냄새도 나지 않았어요. 흔적은 사라졌습니다."
CLAUSES = split_clauses(MESSAGE)
ANCHOR = "접점에서 불꽃이 나지 않았고"
COORDINATE = (1, 0, len(ANCHOR))


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate(cid, ci, quote, start=None):
    start = CLAUSES[ci - 1].index(quote) if start is None else start
    return SourceCandidate(cid, ci, start, start + len(quote), quote, _sha(quote))


CORE = (_candidate("E001", 1, "접점에서 불꽃"), _candidate("E002", 1, "불꽃"))
CUES = (
    _candidate("C001", 1, "나지 않"),
    _candidate("C002", 1, "나지 않", CLAUSES[0].rindex("나지 않")),
    _candidate("C003", 1, "나지 않았고"),
    _candidate("C004", 2, "사라졌습니다"),
    _candidate("C005", 1, "않았어요"),
)
INVENTORY = ScopeCandidateInventory(
    _sha(MESSAGE), COORDINATE, "morphology", CORE, CUES[:4], CORE, CUES
)
GROUPS = {"C001": "G001", "C002": "G003", "C003": "G001", "C004": "G1000"}
ARGS = (MESSAGE, COORDINATE, INVENTORY, GROUPS)
SELECTION = {"status": "ok", "core_id": "E001", "cue_ids": ["C001", "C002"]}
KINDS = {"status": "ok", "labels": {"C001": "negation", "C002": "negation"}}
RELATIONS = {"status": "ok", "labels": {"C001": "applies_to_event", "C002": "other_event"}}


def _select(core_id, cue_ids, args=ARGS):
    return hierarchy.decode_selection(json.dumps({"core_id": core_id, "cue_ids": cue_ids}), *args)


def _labels(stage, labels, selection=SELECTION):
    return hierarchy.decode_labels(stage, json.dumps({"labels": labels}), *ARGS, selection)


def _combine(selection=SELECTION, kind=KINDS, relation=RELATIONS):
    return hierarchy.combine(selection, kind, relation, *ARGS)


def _line(candidate):
    return (
        f"{candidate.id} [{candidate.clause_index}:{candidate.start}-{candidate.end}] "
        + json.dumps(candidate.quote, ensure_ascii=False)
    )


def test_selection_request_retains_source_and_every_visible_candidate():
    messages, fmt = hierarchy.build_selection(*ARGS)
    compact, _ = flat.build_request(*ARGS[:3])
    assert messages[0] == compact[0]
    assert messages[1]["content"].split("\n\n", 2)[:2] == compact[1]["content"].split("\n\n", 2)[:2]
    text = messages[1]["content"]
    for candidate in (*INVENTORY.core, *INVENTORY.cues):
        assert text.count(_line(candidate)) == 1
    assert "C005" not in text
    assert "그룹 G001:" in text
    assert "그룹 G003:" in text
    assert "그룹 G1000:" in text
    assert "그룹 ID는 반환하지" in text
    assert "그룹을 생략" in text
    assert fmt == {
        "type": "json_object",
        "schema": {
            "type": "object",
            "properties": {
                "core_id": {"anyOf": [{"enum": ["E001", "E002"]}, {"type": "null"}]},
                "cue_ids": {
                    "type": "array",
                    "minItems": 0,
                    "maxItems": 3,
                    "items": {"enum": ["C001", "C002", "C003", "C004"]},
                },
            },
            "required": ["core_id", "cue_ids"],
            "additionalProperties": False,
        },
    }


def test_selection_order_is_canonical_without_losing_distinct_coordinates():
    assert _select("E001", ["C002", "C001"]) == SELECTION
    assert _select("E001", ["C001", "C002"]) == SELECTION
    # Identical source text at different positions in one clause remains
    # distinguishable and valid across two distinct groups.
    assert CUES[0].quote == CUES[1].quote
    assert CUES[0].start != CUES[1].start
    assert _select("E002", []) == {"status": "ok", "core_id": "E002", "cue_ids": []}
    assert _select(None, []) == {"status": "ok", "core_id": None, "cue_ids": []}


@pytest.mark.parametrize(
    "ids,status",
    [
        (["C001", "C001"], "scope_cue_duplicate"),
        (["C001", "C003"], "scope_cue_duplicate"),
        (["C005"], "scope_cue_id_invalid"),
        (["E001"], "scope_cue_id_invalid"),
        (["G001"], "scope_cue_id_invalid"),
        ([False], "scope_cue_id_invalid"),
        ([None], "scope_cue_id_invalid"),
        ([{}], "scope_cue_id_invalid"),
        (["C001 "], "scope_cue_id_invalid"),
        ([" "], "scope_cue_id_invalid"),
        (None, "scope_cues_invalid"),
        ({}, "scope_cues_invalid"),
        (["C001"] * 5, "scope_cues_invalid"),
    ],
)
def test_invalid_selection_rejects_entire_response(ids, status):
    assert _select("E001", ids) == {"status": status, "core_id": None, "cue_ids": []}


@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("", "invalid_json"),
        (" \t\n ", "invalid_json"),
        ("[]", "scope_ids_fields_invalid"),
        ('{"core_id":null,"cue_ids":[],"kind":"negation"}', "scope_ids_fields_invalid"),
        ('{"core_id":null,"core_id":"E001","cue_ids":[]}', "duplicate_key"),
        ('{"core_id":1e400,"cue_ids":[]}', "nonfinite_number"),
        ('{"core_id":"E999","cue_ids":[]}', "scope_core_id_invalid"),
        ('{"core_id":"C001","cue_ids":[]}', "scope_core_id_invalid"),
        ('{"core_id":"E001 ","cue_ids":[]}', "scope_core_id_invalid"),
        ('{"core_id":" ","cue_ids":[]}', "scope_core_id_invalid"),
        ('{"core_id":null,"cue_ids":["C001"]}', "scope_abstain_inconsistent"),
        (
            '{"core_id":"E001","cue_ids":[{"cue_id":"C001","group_id":"G001"}]}',
            "scope_cue_id_invalid",
        ),
    ],
)
def test_selection_parser_and_strict_shape_errors(raw, status):
    assert hierarchy.decode_selection(raw, *ARGS) == {
        "status": status,
        "core_id": None,
        "cue_ids": [],
    }


@pytest.mark.parametrize("stage,options", [("kind", CUE_KINDS), ("relation", CUE_RELATIONS)])
def test_label_heads_receive_only_frozen_ids_and_own_label_space(stage, options):
    messages, fmt = hierarchy.build_labels(stage, *ARGS, SELECTION)
    stage1, _ = hierarchy.build_selection(*ARGS)
    assert messages[0] == stage1[0]
    assert messages[1]["content"].split("\n\n", 2)[:2] == stage1[1]["content"].split("\n\n", 2)[:2]
    text = messages[1]["content"]
    for candidate in (CORE[0], CUES[0], CUES[1]):
        assert text.count(_line(candidate)) == 1
    for missing in ("E002", "C003", "C004", "C005", "G001", "G003", "G1000"):
        assert missing not in text
    other = CUE_RELATIONS if stage == "kind" else CUE_KINDS
    assert all(value in text for value in options)
    assert all(not re.search(rf"(?<![a-z_]){value}(?![a-z_])", text) for value in other)
    assert fmt == {
        "type": "json_object",
        "schema": {
            "type": "object",
            "properties": {
                "labels": {
                    "type": "object",
                    "properties": {cid: {"enum": list(options)} for cid in SELECTION["cue_ids"]},
                    "required": SELECTION["cue_ids"],
                    "additionalProperties": False,
                }
            },
            "required": ["labels"],
            "additionalProperties": False,
        },
    }


@pytest.mark.parametrize("stage,output", [("kind", KINDS), ("relation", RELATIONS)])
def test_head_canonical_map_with_exact_selected_set(stage, output):
    reversed_input = dict(reversed(list(output["labels"].items())))
    assert _labels(stage, reversed_input) == output
    assert list(_labels(stage, reversed_input)["labels"]) == SELECTION["cue_ids"]


@pytest.mark.parametrize("stage,output", [("kind", KINDS), ("relation", RELATIONS)])
@pytest.mark.parametrize("bad_id", ["C003", "C005", "C001 ", " ", "G001", "E001"])
def test_heads_reject_substitution_or_extra_id(stage, output, bad_id):
    labels = output["labels"]
    invalid = {"status": "scope_cue_fields_invalid", "labels": {}}
    assert _labels(stage, {"C002": labels["C002"], bad_id: labels["C001"]}) == invalid
    assert _labels(stage, labels | {bad_id: labels["C001"]}) == invalid
    assert _labels(stage, {"C001": labels["C001"]}) == invalid


@pytest.mark.parametrize("stage,output", [("kind", KINDS), ("relation", RELATIONS)])
@pytest.mark.parametrize("bad_label", ["invalid", " ", "", None, True, 0, [], {}])
def test_heads_reject_invalid_values_without_partial_label_map(stage, output, bad_label):
    labels = output["labels"] | {"C001": bad_label}
    assert _labels(stage, labels) == {"status": f"scope_cue_{stage}_invalid", "labels": {}}


@pytest.mark.parametrize("stage,output", [("kind", KINDS), ("relation", RELATIONS)])
def test_heads_reject_padded_valid_enum_and_other_stage_enum(stage, output):
    invalid = {"status": f"scope_cue_{stage}_invalid", "labels": {}}
    assert _labels(stage, output["labels"] | {"C001": output["labels"]["C001"] + " "}) == invalid
    other = RELATIONS if stage == "kind" else KINDS
    assert _labels(stage, output["labels"] | {"C001": other["labels"]["C001"]}) == invalid


@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("", "invalid_json"),
        (" \t\n ", "invalid_json"),
        ("[]", "scope_cue_fields_invalid"),
        ('{"labels":null}', "scope_cue_fields_invalid"),
        ('{"labels":[]}', "scope_cue_fields_invalid"),
        ('{"labels":{},"extra":true}', "scope_cue_fields_invalid"),
        ('{"labels":{"C001":"negation","C002":"negation","C002":"resolved"}}', "duplicate_key"),
        ('{"labels":{"C001":"negation","C002":1e400}}', "nonfinite_number"),
    ],
)
def test_label_parser_errors(raw, status):
    assert hierarchy.decode_labels("kind", raw, *ARGS, SELECTION) == {
        "status": status,
        "labels": {},
    }


@pytest.mark.parametrize(
    "selection",
    [
        {"status": "ok", "core_id": None, "cue_ids": []},
        {"status": "ok", "core_id": "E001", "cue_ids": []},
        {"status": "invalid_json", "core_id": None, "cue_ids": []},
    ],
)
def test_no_stage_request_for_empty_or_invalid_selection(selection):
    for stage in ("kind", "relation"):
        with pytest.raises(ValueError, match="valid nonempty"):
            hierarchy.build_labels(stage, *ARGS, selection)
        with pytest.raises(ValueError, match="valid nonempty"):
            hierarchy.decode_labels(stage, "{}", *ARGS, selection)


@pytest.mark.parametrize(
    "selection", [SELECTION | {"cue_ids": ["C002", "C001"]}, SELECTION | {"extra": 0}]
)
def test_noncanonical_or_extended_normalized_selection_is_caller_error(selection):
    with pytest.raises(ValueError, match="hierarchy selection"):
        hierarchy.build_labels("kind", *ARGS, selection)
    with pytest.raises(ValueError, match="hierarchy selection"):
        _combine(selection)


def test_bad_inventory_or_group_fails_before_decoding_raw():
    inv = replace(INVENTORY, source_sha256="a" * 64)
    with pytest.raises(ValueError, match="source or anchor identity"):
        hierarchy.decode_selection("{}", MESSAGE, COORDINATE, inv, GROUPS)
    wrong_groups = GROUPS | {"C004": "G001"}
    with pytest.raises(ValueError, match="scope cue group"):
        hierarchy.build_selection(MESSAGE, COORDINATE, INVENTORY, wrong_groups)
    with pytest.raises(ValueError, match="scope cue group"):
        hierarchy.decode_labels(
            "kind", "{}", MESSAGE, COORDINATE, INVENTORY, wrong_groups, SELECTION
        )


def test_no_candidates_does_not_force_generation_or_selection():
    inv = replace(INVENTORY, core=(), cues=())
    args = (MESSAGE, COORDINATE, inv, {})
    _, fmt = hierarchy.build_selection(*args)
    assert fmt["schema"]["properties"] == {
        "core_id": {"type": "null"},
        "cue_ids": {"type": "array", "minItems": 0, "maxItems": 0},
    }
    assert _select(None, [], args) == {"status": "ok", "core_id": None, "cue_ids": []}


def test_complete_combination_is_exact_prior_scope_contract_and_gate_compatible():
    expected = flat.decode(
        json.dumps(
            {
                "core_id": SELECTION["core_id"],
                "cues": [
                    {
                        "cue_id": cid,
                        "kind": KINDS["labels"][cid],
                        "relation": RELATIONS["labels"][cid],
                    }
                    for cid in SELECTION["cue_ids"]
                ],
            }
        ),
        *ARGS[:3],
    )
    actual = _combine()
    assert actual == expected
    assert actual["cues"][0]["quote"] == actual["cues"][1]["quote"]
    assert actual["cues"][0]["start"] != actual["cues"][1]["start"]
    assert gate({"status": "ok", "decision": "observed"}, actual)["decision"] == "nonoccurring"


@pytest.mark.parametrize("core_id", [None, "E002"])
def test_valid_empty_presence_is_not_a_failed_label_head(core_id):
    selected = _select(core_id, [])
    actual = _combine(selected, None, None)
    assert actual == flat.decode(json.dumps({"core_id": core_id, "cues": []}), *ARGS[:3])
    assert gate({"status": "ok", "decision": "observed"}, actual)["decision"] == "observed"
    with pytest.raises(ValueError, match="unexpected hierarchy label stage"):
        _combine(selected, KINDS, None)


@pytest.mark.parametrize(
    "stage,error_status", [("kind", "scope_cue_kind_invalid"), ("relation", "transport_error")]
)
def test_failed_label_head_never_gates_partial_evidence(stage, error_status):
    failed = {"status": error_status, "labels": {}}
    kind = failed if stage == "kind" else KINDS
    relation = failed if stage == "relation" else RELATIONS
    actual = _combine(SELECTION, kind, relation)
    assert actual == {"status": error_status, "core": None, "cues": []}
    assert gate({"status": "ok", "decision": "observed"}, actual)["decision"] == "observed"


def test_failed_presence_or_incomplete_chain_cannot_be_combined_into_evidence():
    failed = _select("E001", ["C001", "C003"])
    assert _combine(failed, None, None) == {
        "status": "scope_cue_duplicate",
        "core": None,
        "cues": [],
    }
    for kind, relation in ((None, RELATIONS), (KINDS, None), (None, None)):
        assert _combine(SELECTION, kind, relation) == {
            "status": "scope_cue_fields_invalid",
            "core": None,
            "cues": [],
        }
    with pytest.raises(ValueError, match="invalid hierarchy labels"):
        _combine(SELECTION, {"status": "invalid_json", "labels": KINDS["labels"]}, RELATIONS)


def test_unknown_or_whitespace_stage_is_not_aliased():
    for stage in ("kind ", " ", None, "presence"):
        with pytest.raises(ValueError, match="unknown hierarchy label stage"):
            hierarchy.build_labels(stage, *ARGS, SELECTION)
        with pytest.raises(ValueError, match="unknown hierarchy label stage"):
            hierarchy.decode_labels(stage, "{}", *ARGS, SELECTION)
