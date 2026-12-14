"""Mock stage execution: no model or new reviewed evaluation is called here."""

import json
from pathlib import Path

import pytest

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.runner import run_semantic_stages
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.semantic_gate_metrics import summarize_gates
from llm.errors import AIResponseValidationError

ROOT = Path(__file__).resolve().parents[1]


def _fixture(case_id):
    reviewed = json.loads(
        (ROOT / "evals/release_dialogue/reservation_candidate_id_reviewed.v1.json").read_text()
    )
    seed = json.loads(
        (ROOT / "evals/release_dialogue/reservation_candidate_id_seed.v1.json").read_text()
    )
    case = next(c for c in reviewed["cases"] if c["id"] == case_id)
    request = next(c["request"] for c in seed["requests"] if c["case_id"] == case_id)
    operation = case["scenario"] + "_extraction"
    prior = request["scenarioState"]
    state = request["conversationState"]
    plan = build_candidate_id_plan(
        build_schema(operation, state, prior, conditioned=True), case["user_message"], prior
    )
    row = {
        "case_id": case_id,
        "arm": "hangul_candidate_ids_combined",
        "scenario_state": prior,
        "user_message": case["user_message"],
        "candidate_rows": plan.prompt_rows(),
        "attempts": [],
    }
    return case, operation, state, plan, row


def test_gate_combination_records_independent_decisions_and_preserves_final_attempt_list():
    case, operation, state, plan, row = _fixture("RG04")
    schemas = []

    def completion(messages, schema, record):
        schemas.append(schema)
        record.update(input_tokens=20, output_tokens=5)
        if record["stage"] == "scope":
            return json.dumps({"user_action": "unknown"})
        return json.dumps({key: "R" for key in schema["required"]})

    narrowed = run_semantic_stages(row, operation, state, plan, completion)
    assert len(schemas) == 2  # independent field gate even when scope says unknown
    assert row["scope_gate_action"] == "unknown"
    assert row["field_gate_decisions"]
    assert row["attempts"] == []
    assert [a["validator_status"] for a in row["gate_attempts"]] == ["valid", "valid"]
    assert all(c.selection_id is None for c in narrowed.candidates)
    assert row["candidate_rows"] == plan.prompt_rows()
    summary = summarize_gates([row], {case["id"]: case})
    assert summary["scope_correct"] == 1
    assert summary["field_negative_rejected"] == 2
    assert summary["field_negative_accepted"] == 0
    assert summary["gate_calls"] == 2
    assert summary["total_input_tokens"] == 40


def test_gate_failure_does_not_synthesize_a_native_result_or_lose_source_denominator():
    case, operation, state, plan, row = _fixture("RG01")
    with pytest.raises(AIResponseValidationError):
        run_semantic_stages(row, operation, state, plan, lambda *_: '{"extra":true}')
    assert row["attempts"] == []
    assert row["gate_attempts"][0]["validator_status"] == "ValueError"
    assert "scope_gate_action" not in row
    summary = summarize_gates([row], {case["id"]: case})
    assert summary["post_gate_positive_planned"] == 1
    assert summary["post_gate_positive_retained"] == 0
    assert summary["gate_errors"] == 1


def test_field_gate_reports_false_accept_and_reject_even_if_downstream_holds():
    case, operation, state, plan, row = _fixture("RG02")
    row["arm"] = "hangul_candidate_ids_field"

    def completion(messages, schema, record):
        return json.dumps({key: "H" for key in schema["required"]})

    run_semantic_stages(row, operation, state, plan, completion)
    summary = summarize_gates([row], {case["id"]: case})
    assert summary["scope_observed"] == 0
    assert summary["field_positive_candidates"] == 2
    assert summary["field_positive_held"] == 2
    assert summary["post_gate_positive_planned"] == 2
    assert summary["post_gate_positive_retained"] == 0


@pytest.mark.graph_flow
@pytest.mark.parametrize(
    "failure",
    [
        None,
        "scope_invalid",
        "field_invalid",
        "scope_duplicate",
        "scope_unavailable",
        "field_unavailable",
        "final_rejected",
        "final_held",
        "final_accepted",
    ],
)
def test_gate_then_native_chat_validator_never_invents_a_success(monkeypatch, failure):
    from copy import deepcopy
    from unittest.mock import Mock

    from fastapi.testclient import TestClient

    from experiments.release_schema_constraint.runner import (
        candidate_context,
        candidate_decoder_validator,
        recorded_validator,
    )
    from llm.errors import AIProviderUnavailableError
    from llm.structured_output import complete_validated_json
    from main import app
    from services.flow.reservation.hospital import llm_structured

    _, operation, state, plan, row = _fixture("RG04")
    seed = json.loads(
        (ROOT / "evals/release_dialogue/reservation_candidate_id_seed.v1.json").read_text()
    )
    request = next(c["request"] for c in seed["requests"] if c["case_id"] == "RG04")
    snapshot = deepcopy(request)
    native = {
        **llm_structured.DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "intent": "reservation",
        "user_action": "unknown",
    }
    field = {f"{c.field}__{c.selection_id}": "R" for c in plan.candidates if c.selection_id}
    outputs = [json.dumps({"user_action": "unknown"}), json.dumps(field), json.dumps(native)]
    final_decision = {
        "final_rejected": "R",
        "final_held": "H",
        "final_accepted": "A",
    }.get(failure)
    if final_decision is not None:
        # Use an actually selectable DATE candidate that the successful field
        # gate may remove. Both extraction attempts deliberately emit it.
        candidate = next(c for c in plan.candidates if c.field == "date" and c.selection_id)
        field[f"{candidate.field}__{candidate.selection_id}"] = final_decision
        final_output = {
            **native,
            "user_action": "continue_collecting",
            "date": candidate.selection_id,
            "time": "K",
        }
        outputs = [
            json.dumps({"user_action": "continue_collecting"}),
            json.dumps(field),
            json.dumps(final_output),
        ]
        if final_decision != "A":
            outputs.append(json.dumps(final_output))
    elif failure:
        index = 1 if failure.startswith("field") else 0
        outputs[index] = (
            AIProviderUnavailableError("mock provider unavailable")
            if failure.endswith("unavailable")
            else '{"user_action":"unknown","user_action":"continue_collecting"}'
            if failure == "scope_duplicate"
            else json.dumps({"invalid": 1})
        )
    mock = Mock(side_effect=outputs)

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        def gate_completion(stage_messages, stage_schema, record):
            return completion(stage_messages)

        narrowed = run_semantic_stages(row, operation, state, plan, gate_completion)

        def final_completion(messages):
            raw = completion(messages)
            row["attempts"].append({"raw": raw})
            return raw

        return complete_validated_json(
            candidate_context(messages, operation, row["scenario_state"], narrowed),
            completion=final_completion,
            validator=recorded_validator(
                candidate_decoder_validator(validator, row, narrowed),
                row,
                reservation_grounding=False,
                record_native_delta=True,
            ),
            operation=operation,
            max_attempts=max_attempts,
        )

    monkeypatch.setattr(llm_structured, "complete_hf_json", mock)
    monkeypatch.setattr(llm_structured, "complete_validated_json", instrumented)
    result = TestClient(app).post("/chat", json=request)
    assert request == snapshot
    assert row["scenario_state"] == snapshot["scenarioState"]
    if final_decision is not None:
        assert [a["validator_status"] for a in row["gate_attempts"]] == ["valid", "valid"]
        assert row["scope_gate_action"] == "continue_collecting"
        date_row = next(c for c in row["post_gate_rows"] if c["field"] == "date")
        if final_decision == "A":
            assert date_row["selection_id"] == candidate.selection_id
            assert result.status_code == 200
            assert mock.call_count == 3
            assert len(row["attempts"]) == 1
            assert row["attempts"][0]["validator_status"] == "valid"
            assert result.json()["scenarioState"]["date"] == candidate.surface
            assert result.json()["scenarioState"]["time"] is None
        else:
            assert date_row["selection_id"] is None
            assert result.status_code == 502
            assert "scenarioState" not in result.json()
            assert mock.call_count == 4
            assert len(row["attempts"]) == 2
            for attempt in row["attempts"]:
                assert attempt["candidate_selection"] == final_output
                assert attempt["validator_status"] == "ValueError"
                assert "Candidate label not permitted" in attempt["validator_error"]
                assert "decoded_delta" not in attempt
                assert "native_delta" not in attempt
    elif failure:
        assert result.status_code == (503 if failure.endswith("unavailable") else 502)
        assert "scenarioState" not in result.json()
        assert mock.call_count == (2 if failure.startswith("field") else 1)
        assert row["attempts"] == []
    else:
        assert result.status_code == 200
        assert mock.call_count == 3
        assert result.json()["scenarioState"]["date"] == request["scenarioState"]["date"]
        assert result.json()["scenarioState"]["time"] is None
        assert result.json()["scenarioState"]["user_action"] == "unknown"
        assert row["attempts"][0]["validator_status"] == "valid"


def test_gate_distinguishes_reviewed_reject_and_hold_from_binary_update_truth():
    case, operation, state, plan, row = _fixture("RG04")
    row["arm"] = "hangul_candidate_ids_field"
    # Synthetic scoring fixture only: never changes reviewed RG files.
    case["distractors"] = [
        {
            "field": c.field,
            "source": {"start": c.start, "end": c.end, "text": c.surface},
            "gate_decision": "R" if c.field == "date" else "H",
        }
        for c in plan.candidates
        if c.selection_id is not None
    ]

    def completion(messages, schema, record):
        return json.dumps(
            {key: "A" if key.startswith("date__") else "H" for key in schema["required"]}
        )

    run_semantic_stages(row, operation, state, plan, completion)
    summary = summarize_gates([row], {case["id"]: case})
    assert summary["field_labeled_candidates"] == 2
    assert summary["field_label_correct"] == 1
    assert summary["field_reject_false_accept"] == 1
    assert summary["field_hold_false_accept"] == 0
