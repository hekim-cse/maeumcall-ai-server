"""Strict source-only binary occurrence gate checks; no model requests."""

import json

import pytest

from experiments.as_safety_v2 import nonoccurrence_gate as gate
from experiments.as_safety_v2 import semantic_occurrence_diagnostic as baseline

MESSAGE = "연기가 났는지 모르겠어요. 회사에서 불이 난 적은 없어요."
COORDINATE = [1, 0, 13]


def test_source_and_schema_reuse_without_earlier_decision():
    messages, response_format = gate.build_request(MESSAGE, COORDINATE)
    old, old_schema = baseline.build_request("occurrence", MESSAGE, COORDINATE)
    assert messages[0] == old[0]
    assert messages[1]["content"].split("\n\n", 2)[:2] == old[1]["content"].split("\n\n", 2)[:2]
    assert "고정 원문 후보 [문장 1, 시작 0, 끝 13]" in messages[1]["content"]
    expected_schema = old_schema
    expected_schema["properties"]["decision"]["enum"] = ["yes", "no", "abstain"]
    assert response_format == {"type": "json_object", "schema": expected_schema}
    assert gate.build_request(MESSAGE, {"clause_index": 1, "start": 0, "end": 13}) == (
        messages,
        response_format,
    )


def test_gate_distinguishes_explicit_nonoccurrence_from_uncertainty_and_other_event():
    messages, _ = gate.build_request(MESSAGE, COORDINATE)
    prompt = messages[1]["content"]
    assert "명시적 미발생·미발생 가정·해결된 과거 위험" in prompt
    assert "미래·가정의 가능성" in prompt
    assert "이미 해결되었다고 명시" in prompt
    assert "불확실하다고 한 진술에는 no" in prompt
    assert "다른 사건에 대한 부정·가정·해결" in prompt
    assert "과거에 일어났다는 진술만으로 해결되었다고 판단" in prompt
    assert "후보 경계를 수정하지" in prompt


@pytest.mark.parametrize(
    "coordinate",
    [
        (0, 0, 1),
        (1, 0, 10000),
        (1, 2, 1),
        (True, 0, 1),
        {"clause_index": 1, "start": 0, "end": 2, "occurrence_expected": "observed"},
        {"clause_index": 1, "start": 0, "end": 2, "decision": "no"},
    ],
)
def test_invalid_and_label_bearing_coordinates_rejected(coordinate):
    with pytest.raises(ValueError, match="coordinate"):
        gate.build_request(MESSAGE, coordinate)


@pytest.mark.parametrize("decision", ("yes", "no", "abstain"))
def test_strict_gate_decodes_only_declared_decisions(decision):
    assert gate.decode(json.dumps({"decision": decision})) == {
        "status": "ok",
        "decision": decision,
    }


@pytest.mark.parametrize(
    "raw,status",
    [
        ("", "invalid_json"),
        (None, "response_type_invalid"),
        ("[]", "decision_fields_invalid"),
        ('{"decision":"yes","extra":true}', "decision_fields_invalid"),
        ('{"decision":"observed"}', "decision_value_invalid"),
        ('{"decision":" yes"}', "decision_value_invalid"),
        ('{"decision":true}', "decision_value_invalid"),
        ('{"decision":null}', "decision_value_invalid"),
        ('{"decision":"yes","decision":"no"}', "duplicate_key"),
        ('{"decision":NaN}', "nonfinite_number"),
        ('{"decision":1e400}', "nonfinite_number"),
    ],
)
def test_malformed_gate_is_neither_negative_evidence_nor_abstention(raw, status):
    assert gate.decode(raw) == {"status": status, "decision": None}


def ok(decision):
    return {"status": "ok", "decision": decision}


def failure(status):
    return {"status": status, "decision": None}


@pytest.mark.parametrize("before", baseline.OCCURRENCE_DECISIONS)
@pytest.mark.parametrize("answer", ["yes", "no", "abstain"])
def test_valid_gate_can_only_override_on_yes(before, answer):
    b, g = ok(before), ok(answer)
    effective = gate.combine(b, g)
    applied = answer == "yes" and before != "nonoccurring"
    assert effective == {
        "status": "ok",
        "decision": "nonoccurring" if applied else before,
        "gate_applied": applied,
    }
    assert b == ok(before)
    assert g == ok(answer)


@pytest.mark.parametrize("status", ("invalid_json", "duplicate_key", "transport_failure"))
def test_failure_preserves_baseline_does_not_make_a_decision(status):
    error = failure(status)
    for answer in [ok("yes"), ok("no"), ok("abstain"), error]:
        assert gate.combine(error, answer) == {**error, "gate_applied": False}
    for before in baseline.OCCURRENCE_DECISIONS:
        b = ok(before)
        assert gate.combine(b, error) == {**b, "gate_applied": False}


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"status": "ok", "decision": None},
        {"status": "ok", "decision": "invalid"},
        {"status": "invalid_json", "decision": "yes"},
        {"status": None, "decision": None},
    ],
)
def test_malformed_normalized_outcomes_rejected(bad):
    with pytest.raises(ValueError, match="normalized"):
        gate.combine(bad, ok("yes"))
    with pytest.raises(ValueError, match="normalized"):
        gate.combine(ok("observed"), bad)
