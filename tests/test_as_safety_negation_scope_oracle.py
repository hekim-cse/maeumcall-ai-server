"""Fixed-span oracle classification: source-only inputs and strict head contracts."""

import json
import re
from copy import deepcopy

import pytest

from experiments.as_safety_v2 import negation_scope_oracle as oracle
from experiments.as_safety_v2 import negation_scope_oracle_v2 as oracle_v2
from experiments.as_safety_v2.negation_scope import CUE_KINDS, CUE_RELATIONS
from experiments.as_safety_v2.quotes import split_clauses

MESSAGE = "접점에서 불꽃이 나지 않았고 냄새도 나지 않았어요. 흔적은 사라졌습니다."
CLAUSES = split_clauses(MESSAGE)
COORDINATE = (1, 0, len("접점에서 불꽃이 나지 않았고"))


def _span(clause, quote, sid=None, start=None):
    if start is None:
        start = CLAUSES[clause - 1].index(quote)
    obj = {"clause_index": clause, "start": start, "end": start + len(quote), "quote": quote}
    if sid is not None:
        obj["id"] = sid
    return obj


CORE = _span(1, "접점에서 불꽃")
# Explicit nonlexical ID order proves decode preserves the *shown* order.
CANDIDATES = (
    _span(1, "접점에서", "C003"),
    _span(1, "나지 않았고", "C001"),
    _span(1, "나지 않았어요", "C002"),
)
ARGS = MESSAGE, COORDINATE, CORE, CANDIDATES
LABELS = {
    "presence": {"C003": "not_cue", "C001": "cue", "C002": "cue"},
    "kind": {"C003": "not_cue", "C001": "negation", "C002": "negation"},
    "relation": {"C003": "not_cue", "C001": "applies_to_event", "C002": "other_event"},
    "joint": {
        "C003": {"presence": "not_cue", "kind": None, "relation": None},
        "C001": {"presence": "cue", "kind": "negation", "relation": "applies_to_event"},
        "C002": {"presence": "cue", "kind": "negation", "relation": "other_event"},
    },
}


def _labels(arm, labels, args=ARGS):
    return oracle.decode(arm, json.dumps({"labels": labels}), *args)


def _candidate_line(span):
    return f"{span['id']} [{span['clause_index']}:{span['start']}-{span['end']}] " + json.dumps(
        span["quote"], ensure_ascii=False
    )


def _assert_exact_map_schema(schema, ids):
    assert schema["type"] == "json_object"
    root = schema["schema"]
    assert root["type"] == "object"
    assert root["required"] == ["labels"]
    assert set(root["properties"]) == {"labels"}
    assert root["additionalProperties"] is False
    labels = root["properties"]["labels"]
    assert labels["type"] == "object"
    assert labels["required"] == ids
    assert list(labels["properties"]) == ids
    assert labels["additionalProperties"] is False
    return labels["properties"]


def test_four_arms_share_identical_source_context_and_candidate_order():
    prefixes = []
    previous = deepcopy(ARGS)
    for arm in oracle.ARMS:
        messages, fmt = oracle.build_request(arm, *ARGS)
        content = messages[1]["content"]
        prefixes.append((messages[0], content.split("후보 구절마다 독립적으로")[0]))
        ids = [c["id"] for c in CANDIDATES]
        _assert_exact_map_schema(fmt, ids)
        positions = [content.index(_candidate_line(c)) for c in CANDIDATES]
        assert positions == sorted(positions)
        for c in CANDIDATES:
            assert content.count(_candidate_line(c)) == 1
        assert f"[{CORE['clause_index']}:{CORE['start']}-{CORE['end']}] " in content
        assert "정답" not in content
        assert "검수" not in content
        assert "provenance" not in content
        assert "expected" not in content
    assert all(p == prefixes[0] for p in prefixes)
    assert ARGS == previous  # no request construction mutates reviewed evidence


@pytest.mark.parametrize(
    "arm,options,excluded",
    [
        ("presence", ("cue", "not_cue"), (*CUE_KINDS, *CUE_RELATIONS)),
        ("kind", (*CUE_KINDS, "not_cue"), CUE_RELATIONS),
        ("relation", (*CUE_RELATIONS, "not_cue"), CUE_KINDS),
    ],
)
def test_independent_heads_only_expose_their_label_options(arm, options, excluded):
    messages, fmt = oracle.build_request(arm, *ARGS)
    schemas = _assert_exact_map_schema(fmt, [c["id"] for c in CANDIDATES])
    for schema in schemas.values():
        assert schema == {"enum": list(options)}
    assert all(option in messages[1]["content"] for option in options)
    assert all(
        not re.search(rf"(?<![a-z_]){option}(?![a-z_])", messages[1]["content"])
        for option in excluded
    )


def test_joint_schema_allows_only_consistent_cue_or_noncue_maps():
    _, fmt = oracle.build_request("joint", *ARGS)
    schemas = _assert_exact_map_schema(fmt, [c["id"] for c in CANDIDATES])
    for schema in schemas.values():
        assert list(schema) == ["anyOf"]
        pos, neg = schema["anyOf"]
        for branch in (pos, neg):
            assert branch["type"] == "object"
            assert branch["required"] == ["presence", "kind", "relation"]
            assert branch["additionalProperties"] is False
        assert pos["properties"] == {
            "presence": {"enum": ["cue"]},
            "kind": {"enum": list(CUE_KINDS)},
            "relation": {"enum": list(CUE_RELATIONS)},
        }
        assert neg["properties"] == {
            "presence": {"enum": ["not_cue"]},
            "kind": {"type": "null"},
            "relation": {"type": "null"},
        }


@pytest.mark.parametrize("arm", oracle.ARMS)
def test_exact_candidate_set_decodes_in_display_order(arm):
    expected = LABELS[arm]
    labels = dict(reversed(list(deepcopy(expected).items())))
    if arm == "joint":
        labels["C001"] = dict(reversed(list(labels["C001"].items())))
    actual = _labels(arm, labels)
    assert actual == {"status": "ok", "labels": expected}
    assert list(actual["labels"]) == [c["id"] for c in CANDIDATES]
    if arm == "joint":
        assert list(actual["labels"]["C001"]) == ["presence", "kind", "relation"]


@pytest.mark.parametrize("arm", oracle.ARMS)
@pytest.mark.parametrize("wrong_id", ["C003 ", " ", "C004", "C000", "E003"])
def test_all_heads_reject_extra_missing_substituted_ids(arm, wrong_id):
    labels = deepcopy(LABELS[arm])
    sample = labels["C003"]
    invalid = {"status": "oracle_labels_fields_invalid", "labels": {}}
    assert _labels(arm, labels | {wrong_id: sample}) == invalid
    labels.pop("C003")
    assert _labels(arm, labels) == invalid
    assert _labels(arm, labels | {wrong_id: sample}) == invalid


@pytest.mark.parametrize("arm", ("presence", "kind", "relation"))
@pytest.mark.parametrize("value", ["", " ", "invalid", "not_cue ", None, True, 0, [], {}])
def test_simple_enum_rejects_bad_labels_no_partial_output(arm, value):
    assert _labels(arm, LABELS[arm] | {"C003": value}) == {
        "status": "oracle_label_value_invalid",
        "labels": {},
    }


@pytest.mark.parametrize(
    "value,status",
    [
        (None, "oracle_joint_fields_invalid"),
        ([], "oracle_joint_fields_invalid"),
        ({}, "oracle_joint_fields_invalid"),
        ({"presence": "cue", "kind": "negation"}, "oracle_joint_fields_invalid"),
        (
            {"presence": "cue", "kind": "negation", "relation": "applies_to_event", "x": True},
            "oracle_joint_fields_invalid",
        ),
        (
            {"presence": " cue", "kind": "negation", "relation": "applies_to_event"},
            "oracle_label_value_invalid",
        ),
        (
            {"presence": "not_cue", "kind": None, "relation": "other_event"},
            "oracle_joint_inconsistent",
        ),
        (
            {"presence": "not_cue", "kind": "negation", "relation": None},
            "oracle_joint_inconsistent",
        ),
        ({"presence": "not_cue", "kind": 0, "relation": None}, "oracle_joint_inconsistent"),
        (
            {"presence": "cue", "kind": None, "relation": "applies_to_event"},
            "oracle_joint_inconsistent",
        ),
        (
            {"presence": "cue", "kind": "not_cue", "relation": "applies_to_event"},
            "oracle_joint_inconsistent",
        ),
        ({"presence": "cue", "kind": "negation", "relation": None}, "oracle_joint_inconsistent"),
        (
            {"presence": "cue", "kind": "negation", "relation": "not_cue"},
            "oracle_joint_inconsistent",
        ),
        (
            {"presence": "cue", "kind": "negation ", "relation": "applies_to_event"},
            "oracle_label_value_invalid",
        ),
        (
            {"presence": "cue", "kind": " ", "relation": "applies_to_event"},
            "oracle_label_value_invalid",
        ),
        (
            {"presence": "cue", "kind": True, "relation": "applies_to_event"},
            "oracle_label_value_invalid",
        ),
        ({"presence": "cue", "kind": "negation", "relation": []}, "oracle_label_value_invalid"),
    ],
)
def test_joint_fail_closed_shapes_enum_consistency(value, status):
    labels = LABELS["joint"] | {"C001": value}
    assert _labels("joint", labels) == {"status": status, "labels": {}}


@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("\t ", "invalid_json"),
        ("[]", "oracle_labels_fields_invalid"),
        ('{"labels":{},"unexpected":true}', "oracle_labels_fields_invalid"),
        ('{"labels":[]}', "oracle_labels_fields_invalid"),
        ('{"labels":{"C003":"cue","C001":"cue","C002":"not_cue","C002":"cue"}}', "duplicate_key"),
        ('{"labels":{"C003":"cue","C001":"cue","C002":NaN}}', "nonfinite_number"),
        ('{"labels":{"C003":"cue","C001":"cue","C002":1e400}}', "nonfinite_number"),
    ],
)
def test_finite_parser_failure_is_explicit_not_noncue(raw, status):
    assert status in oracle.DECODE_FAILURES
    assert oracle.decode("presence", raw, *ARGS) == {"status": status, "labels": {}}


def test_joint_nested_duplicate_key_is_rejected():
    raw = (
        '{"labels":{"C003":{"presence":"not_cue","kind":null,"relation":null},'
        '"C001":{"presence":"cue","kind":"negation","kind":"resolved","relation":"applies_to_event"},'
        '"C002":{"presence":"cue","kind":"negation","relation":"other_event"}}}'
    )
    assert oracle.decode("joint", raw, *ARGS) == {"status": "duplicate_key", "labels": {}}


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "C001 "),
        ("id", "positive"),
        ("id", "C000"),
        ("id", "C0001"),
        ("id", 1),
        ("clause_index", True),
        ("clause_index", 3),
        ("start", False),
        ("start", -1),
        ("end", 10000),
        ("end", 4.0),
        ("quote", ""),
        ("quote", "접점"),
        ("quote", " 접점에서"),
        ("quote", True),
    ],
)
def test_source_candidate_strict_shape_offset_provenance(field, value):
    first = CANDIDATES[0] | {field: value}
    args = MESSAGE, COORDINATE, CORE, (first, *CANDIDATES[1:])
    with pytest.raises(ValueError):
        oracle.build_request("kind", *args)
    with pytest.raises(ValueError):
        oracle.decode("kind", "{}", *args)


@pytest.mark.parametrize(
    "extra",
    [
        {"expected": "not_cue"},
        {"presence": "cue"},
        {"kind": "negation"},
        {"relation": "other_event"},
        {"quote_sha256": "0" * 64},
        {"previous_prediction": "uncertainty"},
        {"provenance": "gold"},
    ],
)
def test_source_inputs_reject_truth_score_and_provenance_fields(extra):
    candidate_args = MESSAGE, COORDINATE, CORE, (CANDIDATES[0] | extra, *CANDIDATES[1:])
    core_args = MESSAGE, COORDINATE, CORE | extra, CANDIDATES
    for args in (candidate_args, core_args):
        with pytest.raises(ValueError, match="span fields differ"):
            oracle.build_request("presence", *args)
        with pytest.raises(ValueError, match="span fields differ"):
            oracle.decode("presence", "{}", *args)


@pytest.mark.parametrize(
    "args",
    [
        (MESSAGE, (1, True, 14), CORE, CANDIDATES),
        (MESSAGE, {"clause_index": 1, "start": 0, "end": 14, "expected": "cue"}, CORE, CANDIDATES),
        (MESSAGE, COORDINATE, _span(2, "흔적은"), CANDIDATES),
        (MESSAGE, COORDINATE, _span(1, "냄새도"), CANDIDATES),
        (MESSAGE, COORDINATE, CORE, ()),
        (MESSAGE, COORDINATE, CORE, {"C001": CANDIDATES[0]}),
        (MESSAGE, COORDINATE, CORE, (CANDIDATES[0], CANDIDATES[1] | {"id": "C003"})),
        (MESSAGE, COORDINATE, CORE, (CANDIDATES[0], CANDIDATES[0] | {"id": "C001"})),
    ],
)
def test_bad_anchor_core_or_duplicate_inventory_rejected(args):
    with pytest.raises(ValueError):
        oracle.build_request("presence", *args)
    with pytest.raises(ValueError):
        oracle.decode("presence", "{}", *args)


def test_repeated_text_and_overlapping_spans_are_distinct_source_coordinates():
    first = _span(1, "나지 않", "C001")
    second = _span(1, "나지 않", "C002", CLAUSES[0].rindex("나지 않"))
    overlap = _span(1, "나지 않았고", "C003")
    candidates = (first, second, overlap)
    args = MESSAGE, COORDINATE, CORE, candidates
    messages, _ = oracle.build_request("presence", *args)
    assert first["quote"] == second["quote"] and first["start"] != second["start"]
    assert first["start"] == overlap["start"]
    for candidate in candidates:
        assert _candidate_line(candidate) in messages[1]["content"]
    expected = {"C001": "cue", "C002": "cue", "C003": "cue"}
    assert _labels("presence", expected, args) == {"status": "ok", "labels": expected}


@pytest.mark.parametrize("arm", [None, True, [], "presence ", "oracle"])
def test_unknown_arms_rejected(arm):
    with pytest.raises(ValueError, match="unknown oracle"):
        oracle.build_request(arm, *ARGS)
    with pytest.raises(ValueError, match="unknown oracle"):
        oracle.decode(arm, "{}", *ARGS)


@pytest.mark.parametrize("arm", oracle.ARMS)
def test_all_heads_reject_unexpected_top_level_field_with_complete_valid_labels(arm):
    # The label set is complete and correctly typed; the unexpected outer key
    # alone must cause the failure, not a missing or invalid candidate label.
    valid = {"labels": deepcopy(LABELS[arm])}
    assert oracle.decode(arm, json.dumps(valid), *ARGS) == {
        "status": "ok",
        "labels": LABELS[arm],
    }
    raw = json.dumps(valid | {"unexpected": True})
    assert oracle.decode(arm, raw, *ARGS) == {
        "status": "oracle_labels_fields_invalid",
        "labels": {},
    }


@pytest.mark.parametrize("arm", oracle.ARMS)
def test_v2_request_changes_only_system_message_and_preserves_decoder(arm):
    old_messages, old_schema = oracle.build_request(arm, *ARGS)
    snapshot_messages, snapshot_schema = deepcopy((old_messages, old_schema))
    messages, schema = oracle_v2.build_request(arm, *ARGS)
    expected_system = {
        "role": "system",
        "content": (
            "A/S 원문과 고정된 사건 후보를 읽고 "
            "제시된 모든 단서 후보 각각에 대해 지정된 진단만 수행하세요."
        ),
    }
    assert old_messages[0] == {
        "role": "system",
        "content": "A/S 원문과 고정 후보 하나를 읽고 지정된 진단만 수행하세요.",
    }
    assert messages == [expected_system, old_messages[1]]
    assert schema == old_schema
    assert (old_messages, old_schema) == (snapshot_messages, snapshot_schema)
    assert oracle.build_request(arm, *ARGS) == (snapshot_messages, snapshot_schema)
    assert oracle_v2.decode is oracle.decode
    assert oracle_v2.decode(arm, json.dumps({"labels": LABELS[arm]}), *ARGS) == {
        "status": "ok",
        "labels": LABELS[arm],
    }


def test_v2_rejects_changed_v1_system_message(monkeypatch):
    original = oracle.build_request

    def changed(*args):
        messages, fmt = original(*args)
        messages[0]["content"] = "다른 시스템 메시지"
        return messages, fmt

    monkeypatch.setattr(oracle, "build_request", changed)
    with pytest.raises(ValueError, match="oracle v1 system message differs"):
        oracle_v2.build_request("presence", *ARGS)
