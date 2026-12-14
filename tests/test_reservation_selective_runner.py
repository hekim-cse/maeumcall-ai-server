"""Exercise frozen selective execution boundaries through native /chat with mocks."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.free_text_grounding import free_text_fields
from experiments.release_schema_constraint.runner import (
    SELECTIVE_ARMS,
    candidate_decoder_validator,
    free_text_quote_validator,
    isolate_free_text_schedule,
    recorded_validator,
    scheduled_requests,
    selective_field_validator,
)
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.semantic_gates import apply_gates
from llm.structured_output import complete_validated_json
from main import app
from services.flow.reservation.hair_salon import llm_structured

ROOT = Path(__file__).resolve().parents[1]


def test_ps_global_schedule_24_cases_and_balanced_blocks():
    protocol = json.loads(
        (
            ROOT / "experiments/release_schema_constraint/protocol_reservation_selective_v1.json"
        ).read_text()
    )
    cases = [{"case_id": case_id, "turn": turn} for case_id, turn in protocol["checkpoints"]]
    schedule = scheduled_requests(SELECTIVE_ARMS, cases, counterbalanced=True)
    combined = []
    for block in range(4):
        checkpoints, rows = isolate_free_text_schedule(schedule, protocol, block)
        assert checkpoints == protocol["checkpoints"][block * 6 : (block + 1) * 6]
        assert len(rows) == 24
        combined.extend(rows)
    assert combined == schedule
    for position in range(4):
        assert [arm for arm, _ in schedule[position::4]].count(SELECTIVE_ARMS[0]) == 6


def _request():
    seed = json.loads(
        (ROOT / "evals/release_dialogue/reservation_selective_seed.v1.json").read_text()
    )
    return deepcopy(next(r["request"] for r in seed["requests"] if r["case_id"] == "PS13"))


@pytest.mark.graph_flow
@pytest.mark.parametrize("arm_index", range(4))
@pytest.mark.parametrize("invalid_gate", [False, True])
def test_selective_pipeline_partial_and_provider_boundary(monkeypatch, arm_index, invalid_gate):
    req = _request()
    original = deepcopy(req)
    operation = "hair_salon_extraction"
    state = req["conversationState"]
    prior = req["scenarioState"]
    message = req["userMessage"]
    plan = apply_gates(
        build_candidate_id_plan(
            build_schema(operation, state, prior, conditioned=True), message, prior
        ),
        action="continue_collecting",
    )
    time_choice = next(
        c.selection_id
        for c in plan.candidates
        if c.field == "time" and c.surface == "오후 5시 20분"
    )
    raw = {
        **llm_structured.DEFAULT_HAIR_SALON_STRUCTURED_RESULT,
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "time": time_choice,
        "designer": "유리",
        "user_name": "원문없는이름",
    }
    arm = SELECTIVE_ARMS[arm_index]
    row = {
        "arm": arm,
        "user_message": message,
        "scenario_state": prior,
        "attempts": [],
        "gate_attempts": [],
    }

    def gate(_messages, _schema, record):
        text = '{"time":"A","designer":"H"}' if not invalid_gate else '{"time":"A"}'
        record["raw"] = text
        return text

    verification = Mock(side_effect=gate)
    extractor = Mock(return_value=json.dumps(raw, ensure_ascii=False))

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        del completion
        fields = free_text_fields(plan.schema)
        if arm_index == 1:
            validator = free_text_quote_validator(validator, row, fields)
        elif arm_index >= 2:
            validator = selective_field_validator(
                validator,
                row,
                plan,
                operation,
                state,
                fields,
                verification,
                semantic=arm_index == 3,
            )
        validator = candidate_decoder_validator(validator, row, plan)

        def logged(messages):
            raw_text = extractor(messages)
            row["attempts"].append({"raw": raw_text})
            return raw_text

        return complete_validated_json(
            messages,
            completion=logged,
            validator=recorded_validator(
                validator, row, reservation_grounding=False, record_native_delta=True
            ),
            operation=operation,
            max_attempts=max_attempts,
        )

    monkeypatch.setattr(llm_structured, "complete_validated_json", instrumented)
    result = TestClient(app).post("/chat", json=req)
    assert req == original
    if arm_index == 1 or (arm_index == 3 and invalid_gate):
        assert result.status_code == 502
        assert "scenarioState" not in result.json()
        assert extractor.call_count == (2 if arm_index == 1 else 1)
        if arm_index == 3:
            assert verification.call_count == 1
            assert row["gate_attempts"][-1]["validator_status"] != "valid"
        return
    assert result.status_code == 200
    delivered = result.json()["scenarioState"]
    assert delivered["time"] == "오후 5시 20분"
    assert delivered["user_name"] == ("원문없는이름" if arm_index == 0 else None)
    assert delivered["designer"] == (None if arm_index == 3 else "유리")
    assert verification.call_count == (1 if arm_index == 3 else 0)
    if arm_index >= 2:
        attempt = row["attempts"][-1]
        assert attempt["selective_quote_rejects"] == ["user_name"]
        assert attempt["selective_masked"] == (
            ["designer", "user_name"] if arm_index == 3 else ["user_name"]
        )
        assert attempt["native_delta"]["time"] == "오후 5시 20분"
        assert attempt["selective_action_downgraded"] is False
