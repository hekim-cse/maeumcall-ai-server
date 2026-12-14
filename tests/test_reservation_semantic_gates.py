"""Offline contracts for independent reservation scope and field gates."""

from copy import deepcopy
from dataclasses import replace

import pytest

from experiments.release_schema_constraint.candidate_ids import (
    build_candidate_id_plan,
    decode_candidate_analysis,
)
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.semantic_gates import (
    apply_gates,
    field_gate_keys,
    field_gate_messages,
    field_gate_schema,
    parse_field_gate,
    parse_scope_gate,
    scope_gate_messages,
    scope_gate_schema,
)

OPERATION = "study_room_extraction"
STATE = "collecting_reservation_info"
PRIOR = {
    "date": "2028-12-04",
    "start_time": "오후 2시",
    "duration": None,
    "party_size": None,
    "user_name": None,
}
TEXT = "오후 2시는 말고 오후 5시에, 세 명이 한 시간 30분 이용하겠습니다."


def _plan(text=TEXT):
    return build_candidate_id_plan(build_schema(OPERATION, STATE, conditioned=True), text, PRIOR)


def _response(**changes):
    return {
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "start_time": "K",
        "duration": "U",
        "party_size": "U",
        "user_name": None,
        "selected_time": None,
        **changes,
    }


def _branch(plan, action):
    branches = plan.schema.get("anyOf", [plan.schema])
    return next(b for b in branches if b["properties"]["user_action"]["enum"] == [action])


def test_scope_gate_schema_and_prompt_are_action_only():
    schema = scope_gate_schema()
    assert schema["required"] == ["user_action"]
    assert schema["additionalProperties"] is False
    assert schema["properties"] == {
        "user_action": {"type": "string", "enum": ["continue_collecting", "unknown"]}
    }
    assert parse_scope_gate({"user_action": "continue_collecting"}) == "continue_collecting"
    assert parse_scope_gate({"user_action": "unknown"}) == "unknown"
    # Caller can pass the full prior scenario snapshot; only contract fields
    # belong in the gate request, never history, arbitrary future or label keys.
    messages = scope_gate_messages(
        OPERATION, STATE, {**PRIOR, "unrelated_metadata": "must-not-appear"}, TEXT
    )
    assert [message["role"] for message in messages] == ["system", "user"]
    assert "스터디룸 이용 시간" in messages[0]["content"]
    assert TEXT in messages[1]["content"]
    assert PRIOR["date"] in messages[1]["content"]
    assert "must-not-appear" not in messages[1]["content"]


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"user_action": True},
        {"user_action": []},
        {"user_action": " "},
        {"user_action": "continue_collecting", "date": None},
        {"user_action": "confirm"},
    ],
)
def test_scope_output_rejects_missing_extra_bad_type_or_enum(payload):
    with pytest.raises(ValueError):
        parse_scope_gate(payload)


def test_field_schema_uses_only_selectable_field_bound_ids():
    plan = _plan()
    expected = ("duration__N01", "party_size__N01", "start_time__C02")
    assert field_gate_keys(plan) == expected
    schema = field_gate_schema(plan)
    assert schema["additionalProperties"] is False
    assert schema["required"] == list(expected)
    assert schema["properties"] == {
        key: {"type": "string", "enum": ["A", "R", "H"]} for key in expected
    }
    decisions = dict(zip(expected, ("A", "R", "H"), strict=True))
    assert parse_field_gate(plan, decisions) == decisions
    messages = field_gate_messages(OPERATION, STATE, PRIOR, plan)
    assert TEXT in messages[1]["content"]
    assert all(key in messages[1]["content"] for key in expected)
    assert "start_time__C01" not in messages[1]["content"]
    assert "선택 미결정" in messages[1]["content"]
    with pytest.raises(ValueError, match="differs from candidate plan"):
        field_gate_messages(OPERATION, STATE, {**PRIOR, "start_time": "오후 3시"}, plan)


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        {},
        {"party_size__N02": "A"},
        {"duration__N01": None},
        {"duration__N01": ["A"]},
        {"duration__N01": True},
        {"duration__N01": "accept"},
    ],
)
def test_field_output_rejects_missing_extra_bad_type_or_enum(invalid):
    plan = _plan()
    good = {key: "A" for key in field_gate_keys(plan)}
    payload = {**good, **invalid} if isinstance(invalid, dict) and invalid else invalid
    with pytest.raises(ValueError):
        parse_field_gate(plan, payload)
    with pytest.raises(ValueError):
        parse_field_gate(plan, {key: "A" for key in field_gate_keys(plan)[:-1]})


def test_empty_field_plan_requires_no_invented_decision_and_duplicate_key_rejected():
    plan = _plan("예약자 이름은 강나루입니다.")
    assert field_gate_keys(plan) == ()
    assert field_gate_schema(plan)["properties"] == {}
    assert parse_field_gate(plan, {}) == {}
    with pytest.raises(ValueError):
        parse_field_gate(plan, {"party_size__N01": "A"})
    nonempty = _plan()
    duplicate = replace(nonempty, candidates=nonempty.candidates + (nonempty.candidates[0],))
    with pytest.raises(ValueError, match="Duplicate field-bound gate key"):
        field_gate_keys(duplicate)


def test_field_only_restricts_ids_preserves_native_shape_and_provenance():
    original = _plan()
    frozen_schema = deepcopy(original.schema)
    frozen_rows = original.prompt_rows()
    gated = apply_gates(
        original,
        decisions={"duration__N01": "A", "party_size__N01": "R", "start_time__C02": "H"},
    )
    assert original.schema == frozen_schema and original.prompt_rows() == frozen_rows
    assert _branch(gated, "unknown") == _branch(original, "unknown")
    source = _branch(original, "continue_collecting")["properties"]
    shapes = _branch(gated, "continue_collecting")["properties"]
    assert shapes["duration"]["enum"] == ["K", "N01", "U"]
    assert shapes["party_size"]["enum"] == ["K", "U"]
    assert shapes["start_time"]["enum"] == ["K", "U"]
    for key in ("intent", "user_action", "user_name", "selected_time", "date"):
        assert shapes[key] == source[key]  # native metadata, free text and unrelated fields
    assert len(gated.candidates) == len(original.candidates)
    for before, after in zip(original.prompt_rows(), gated.prompt_rows(), strict=True):
        assert {k: v for k, v in before.items() if k != "selection_id"} == {
            k: v for k, v in after.items() if k != "selection_id"
        }
        assert TEXT[after["start"] : after["end"]] == after["surface"]
        assert after["selection_id"] == (
            before["selection_id"] if before["field"] == "duration" else None
        )
    decoded = decode_candidate_analysis(gated, _response(duration="N01", user_name="강나루"), TEXT)
    assert decoded["duration"] == "한 시간 30분"
    assert decoded["party_size"] is None and decoded["start_time"] is None
    assert (
        decoded["user_name"] == "강나루"
    )  # same native free-text contract; not a policy validator
    with pytest.raises(ValueError, match="Candidate label not permitted"):
        decode_candidate_analysis(gated, _response(party_size="N01"), TEXT)
    with pytest.raises(ValueError, match="Candidate label not permitted"):
        decode_candidate_analysis(gated, _response(start_time="C02"), TEXT)
    assert decode_candidate_analysis(gated, _response(), TEXT)["date"] is None


def test_scope_actions_narrow_only_native_branch():
    original = _plan()
    proceed = apply_gates(original, action="continue_collecting")
    assert proceed.schema == _branch(original, "continue_collecting")
    assert proceed.prompt_rows() == original.prompt_rows()
    unknown = _response(
        user_action="unknown", date=None, start_time=None, duration=None, party_size=None
    )
    with pytest.raises(ValueError, match="Action not permitted"):
        decode_candidate_analysis(proceed, unknown, TEXT)
    # The field decisions are evaluated independently, against the original
    # selectable IDs even when the scope classifier returns unknown.
    decisions = parse_field_gate(original, {key: "A" for key in field_gate_keys(original)})
    blocked = apply_gates(original, action="unknown", decisions=decisions)
    assert blocked.schema == _branch(original, "unknown")
    assert all(row["selection_id"] is None for row in blocked.prompt_rows())
    assert decode_candidate_analysis(blocked, unknown, TEXT) == unknown
    with pytest.raises(ValueError, match="Action not permitted"):
        decode_candidate_analysis(blocked, _response(), TEXT)
    with pytest.raises(ValueError, match="Candidate selection not permitted"):
        decode_candidate_analysis(blocked, {**unknown, "party_size": "N01"}, TEXT)
    assert _branch(original, "continue_collecting")["properties"]["party_size"]["enum"] == [
        "K",
        "N01",
        "U",
    ]
    with pytest.raises(ValueError):
        apply_gates(original, action="typo")
    with pytest.raises(ValueError):
        apply_gates(original, action="unknown", decisions={})


def test_combined_continue_keeps_only_accepted_candidate_with_same_id():
    original = _plan()
    gated = apply_gates(
        original,
        action="continue_collecting",
        decisions={"duration__N01": "H", "party_size__N01": "R", "start_time__C02": "A"},
    )
    assert field_gate_keys(gated) == ("start_time__C02",)
    assert gated.schema["properties"]["start_time"]["enum"] == ["C02", "K", "U"]
    assert (
        decode_candidate_analysis(gated, _response(start_time="C02"), TEXT)["start_time"]
        == "오후 5시"
    )
    # A scoped plan cannot be silently widened by a later action selection.
    with pytest.raises(ValueError, match="not uniquely allowed"):
        apply_gates(gated, action="unknown")


def test_reviewed_gate_prompt_prioritizes_confirmed_updates_and_holds_inquiries():
    # Test the written contract only, not a predicted model behavior.
    scope = scope_gate_messages(OPERATION, STATE, PRIOR, TEXT)
    scope_text = "\n".join(message["content"] for message in scope)
    assert "확정된 신규 정보나 명시적 정정이 하나라도 있으면 continue_collecting" in scope_text
    assert "명백한 신규 정보나 정정이 우선" in scope_text
    assert "확정된 신규 정보나 정정 없이 가능 여부만 묻는 경우" in scope_text
    assert "가능한 예약 시간을 묻는 요청이면 continue_collecting" not in scope_text
    field = field_gate_messages(OPERATION, STATE, PRIOR, _plan())
    field_text = "\n".join(message["content"] for message in field)
    assert "A: 이번 예약의 실제로 확정한 신규 값 또는 이전값의 명시적 정정" in field_text
    assert "H: 가정·미확정·선택 미결정 또는 확정 없이 가능 여부만 묻는 값" in field_text
    assert "각 후보의 의미를 독립 판단" in field_text
