"""Unit checks for a source-only, fixed-candidate negation scope diagnostic."""

import json
from copy import deepcopy

import pytest

from experiments.as_safety_v2 import negation_scope as scope
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline
from experiments.as_safety_v2.quotes import split_clauses

MESSAGE = "절연재가 녹지 않았고 커넥터에서 연기가 났습니다. 그 연기가 멈췄는지 모르겠어요."
CLAUSES = split_clauses(MESSAGE)
CANDIDATE = "커넥터에서 연기가 났습니다"
START = CLAUSES[0].index(CANDIDATE)
COORDINATE = [1, START, START + len(CANDIDATE)]
CORE = {"clause_index": 1, "quote": "커넥터에서 연기"}
NEGATION = {
    "clause_index": 1,
    "quote": "녹지 않았고",
    "kind": "negation",
    "relation": "other_event",
}
UNCERTAINTY = {
    "clause_index": 2,
    "quote": "멈췄는지 모르겠어요",
    "kind": "uncertainty",
    "relation": "applies_to_event",
}


def anchor(span):
    clause = span["clause_index"]
    start = CLAUSES[clause - 1].index(span["quote"])
    return {**span, "start": start, "end": start + len(span["quote"])}


def decoded(core=CORE, cues=()):
    return scope.decode(json.dumps({"core": core, "cues": list(cues)}), MESSAGE, COORDINATE)


def scope_ok(cues=(), core=CORE):
    return {
        "status": "ok",
        "core": None if core is None else anchor(core),
        "cues": [anchor(cue) for cue in cues],
    }


def occurrence_ok(decision):
    return {"status": "ok", "decision": decision}


def test_request_preserves_source_candidate_and_declares_shape():
    messages, fmt = scope.build_request(MESSAGE, COORDINATE)
    old, _ = baseline.build_request("occurrence", MESSAGE, COORDINATE)
    assert messages[0] == old[0]
    assert messages[1]["content"].split("\n\n", 2)[:2] == old[1]["content"].split("\n\n", 2)[:2]
    assert "위험의 발생·부정·가정 판단 부분을 빼되" in messages[1]["content"]
    assert "core를 식별할 수 없으면 null과 빈 cues" in messages[1]["content"]
    assert "다른 사건의 부정을 대상 사건에 연결하지 마세요" in messages[1]["content"]
    assert "불확실은 미발생 부정이 아니고" in messages[1]["content"]
    assert fmt["type"] == "json_object"
    schema = fmt["schema"]
    assert schema["required"] == ["core", "cues"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["core"]["anyOf"][1] == {"type": "null"}
    assert schema["properties"]["core"]["anyOf"][0]["properties"]["clause_index"] == {"enum": [1]}
    cue = schema["properties"]["cues"]["items"]
    assert cue["required"] == ["clause_index", "quote", "kind", "relation"]
    assert cue["properties"]["clause_index"] == {"enum": [1, 2]}
    assert cue["properties"]["kind"] == {"enum": list(scope.CUE_KINDS)}
    assert cue["properties"]["relation"] == {"enum": list(scope.CUE_RELATIONS)}
    assert scope.build_request(
        MESSAGE, {"clause_index": 1, "start": START, "end": START + len(CANDIDATE)}
    ) == (messages, fmt)


@pytest.mark.parametrize(
    "coordinate",
    [
        [0, 0, 1],
        [True, 0, 1],
        [1, 0, 10000],
        [1, 1, 0],
        {"clause_index": 1, "start": 0, "end": 1, "core": CORE},
        {"clause_index": 1, "start": 0, "end": 1, "decision": "observed"},
    ],
)
def test_invalid_or_label_bearing_input_coordinates_are_not_accepted(coordinate):
    with pytest.raises(ValueError, match="coordinate"):
        scope.build_request(MESSAGE, coordinate)
    with pytest.raises(ValueError, match="coordinate"):
        scope.decode("{}", MESSAGE, coordinate)


@pytest.mark.parametrize("cues", [(), (NEGATION,), (UNCERTAINTY,), (NEGATION, UNCERTAINTY)])
def test_valid_scopes_retain_source_quotes_and_unicode_offsets(cues):
    assert decoded(cues=cues) == scope_ok(cues=cues)


def test_null_and_empty_is_valid_abstention_only():
    assert decoded(core=None) == {"status": "ok", "core": None, "cues": []}
    assert decoded(core=None, cues=[NEGATION]) == {
        "status": "scope_abstain_inconsistent",
        "core": None,
        "cues": [],
    }


def test_core_must_stay_in_candidate_even_if_exact_source_quote():
    for core in (
        {"clause_index": 1, "quote": "절연재"},
        {"clause_index": 2, "quote": "그 연기"},
        {"clause_index": 1, "quote": "녹지 않았고 커넥터에서 연기"},
    ):
        assert decoded(core=core)["status"] == "scope_core_outside_candidate"


def test_repeated_exact_quotes_are_ambiguous_unless_disambiguated():
    message = "기구에서 연기가 나고 주변에서 연기가 나지는 않았어요."
    candidate = "기구에서 연기가 나고"
    coord = [1, 0, len(candidate)]
    raw = json.dumps({"core": {"clause_index": 1, "quote": "연기"}, "cues": []})
    assert scope.decode(raw, message, coord)["status"] == "quote_nonunique"
    raw = json.dumps({"core": {"clause_index": 1, "quote": "기구에서 연기"}, "cues": []})
    assert scope.decode(raw, message, coord)["status"] == "ok"


@pytest.mark.parametrize(
    "raw,status",
    [
        (None, "response_type_invalid"),
        ("", "invalid_json"),
        ("[]", "scope_fields_invalid"),
        ('{"core":null,"core":null,"cues":[]}', "duplicate_key"),
        ('{"core":null,"cues":[],"decision":"observed"}', "scope_fields_invalid"),
        ('{"core":1e400,"cues":[]}', "nonfinite_number"),
        ('{"core":NaN,"cues":[]}', "nonfinite_number"),
        ('{"core":null,"cues":null}', "scope_cues_invalid"),
        ('{"core":{},"cues":[]}', "quote_fields_invalid"),
        ('{"core":{"clause_index":true,"quote":"연기"},"cues":[]}', "quote_index_invalid"),
        ('{"core":{"clause_index":1,"quote":" 연기"},"cues":[]}', "quote_blank"),
        ('{"core":{"clause_index":1,"quote":"위험"},"cues":[]}', "quote_unanchored"),
        ('{"core":{"clause_index":1,"quote":null},"cues":[]}', "quote_type_invalid"),
    ],
)
def test_malformed_scope_preserves_no_partial_evidence(raw, status):
    assert scope.decode(raw, MESSAGE, COORDINATE) == {"status": status, "core": None, "cues": []}


@pytest.mark.parametrize(
    "cues,status",
    [
        ([None], "scope_cue_fields_invalid"),
        ([{**NEGATION, "kind": "negative"}], "scope_cue_kind_invalid"),
        ([{**NEGATION, "relation": "self"}], "scope_cue_relation_invalid"),
        ([{**NEGATION, "clause_index": False}], "quote_index_invalid"),
        ([{**NEGATION, "quote": "잘못된 인용"}], "quote_unanchored"),
        ([{**NEGATION, "extra": True}], "scope_cue_fields_invalid"),
        ([NEGATION, {**NEGATION, "relation": "applies_to_event"}], "scope_cue_duplicate"),
        ([NEGATION] * (scope.MAX_CUES + 1), "scope_cues_invalid"),
    ],
)
def test_cue_contract_errors_are_not_partial_evidence(cues, status):
    assert decoded(cues=cues) == {"status": status, "core": None, "cues": []}


@pytest.mark.parametrize("before", baseline.OCCURRENCE_DECISIONS)
@pytest.mark.parametrize("kind", scope.NONOCCURRENCE_KINDS)
def test_linked_grounded_nonoccurrence_can_correct_only_valid_baseline(before, kind):
    # The scope decoder attests source alignment, not semantic truth. These
    # synthetic labels exercise only the composition policy.
    linked = {**NEGATION, "kind": kind, "relation": "applies_to_event"}
    first = occurrence_ok(before)
    second = scope_ok([linked])
    unchanged = deepcopy(second)
    assert scope.combine(first, second) == {
        "status": "ok",
        "decision": "nonoccurring",
        "gate_applied": before != "nonoccurring",
    }
    assert first == occurrence_ok(before)
    assert second == unchanged


@pytest.mark.parametrize("before", baseline.OCCURRENCE_DECISIONS)
def test_irrelevant_unresolved_uncertain_or_absent_cues_preserve_baseline(before):
    linked = {**NEGATION, "relation": "applies_to_event"}
    for evidence in (
        scope_ok(),
        scope_ok([NEGATION]),
        scope_ok([UNCERTAINTY]),
        scope_ok([{**NEGATION, "relation": "unresolved"}]),
        scope_ok([linked, UNCERTAINTY]),
        scope_ok([linked, {**UNCERTAINTY, "relation": "unresolved"}]),
        scope_ok(core=None),
        {"status": "invalid_json", "core": None, "cues": []},
        {"status": "transport:timeout", "core": None, "cues": []},
    ):
        assert scope.combine(occurrence_ok(before), evidence) == {
            "status": "ok",
            "decision": before,
            "gate_applied": False,
        }
    # A cue about a different event does not block positive evidence about
    # this event (unlike unresolved or applies-to-event uncertainty).
    result = scope.combine(
        occurrence_ok(before), scope_ok([linked, {**UNCERTAINTY, "relation": "other_event"}])
    )
    assert result["decision"] == "nonoccurring"


def test_failed_baseline_is_never_repaired_even_with_linked_evidence():
    failed = {"status": "transport:timeout", "decision": None}
    linked = {**NEGATION, "relation": "applies_to_event"}
    assert scope.combine(failed, scope_ok([linked])) == {**failed, "gate_applied": False}


@pytest.mark.parametrize(
    "outcome",
    [
        {},
        {"status": "ok", "core": None, "cues": [{}]},
        {"status": "ok", "core": None, "cues": None},
        {"status": "invalid_json", "core": anchor(CORE), "cues": []},
        {"status": "ok", "core": {**anchor(CORE), "start": True}, "cues": []},
        {"status": "ok", "core": {**anchor(CORE), "end": 1000}, "cues": []},
        scope_ok([NEGATION, NEGATION]),
        scope_ok([{**NEGATION, "relation": "nope"}]),
    ],
)
def test_forged_normalized_scope_outcomes_raise(outcome):
    with pytest.raises(ValueError, match="normalized scope"):
        scope.combine(occurrence_ok("observed"), outcome)
