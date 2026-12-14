"""Exercise new free-text controls with actual native route and mocked outputs."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.free_text_grounding import build_free_text_plan
from experiments.release_schema_constraint.free_text_metrics import summarize_free_text
from experiments.release_schema_constraint.runner import (
    FREE_TEXT_ARMS,
    candidate_context,
    candidate_decoder_validator,
    free_text_decoder_validator,
    free_text_quote_validator,
    recorded_validator,
    scheduled_requests,
)
from experiments.release_schema_constraint.schema import build_schema
from experiments.release_schema_constraint.semantic_gates import apply_gates
from llm.structured_output import complete_validated_json
from main import app
from services.flow.reservation.hospital import llm_structured

ROOT = Path(__file__).resolve().parents[1]


def _fixture():
    review = json.loads(
        (ROOT / "evals/release_dialogue/reservation_semantic_gate_reviewed.v1.json").read_text()
    )
    seeds = json.loads(
        (ROOT / "evals/release_dialogue/reservation_semantic_gate_seed.v1.json").read_text()
    )
    case = deepcopy(next(c for c in review["cases"] if c["id"] == "SG01"))
    req = deepcopy(next(r["request"] for r in seeds["requests"] if r["case_id"] == "SG01"))
    # Add explicit operation labels to the existing reviewed SG fixture for mock scoring only.
    exp = case["expected"]
    exp["free_text_fields"] = {
        field: {
            "operation": "K"
            if exp["free_text_delta"][field] is None
            else "N"
            if req["scenarioState"][field] is None
            else "C",
            "prior_value": req["scenarioState"][field],
            "value": value,
            "current_delta": exp["free_text_delta"][field],
            "source": exp["free_text_sources"][field],
        }
        for field, value in exp["free_text_after"].items()
    }
    native = build_schema(
        "hospital_extraction", req["conversationState"], req["scenarioState"], conditioned=True
    )
    typed = apply_gates(
        build_candidate_id_plan(native, req["userMessage"], req["scenarioState"]),
        action="continue_collecting",
    )
    row = {
        "case_id": case["id"],
        "user_message": req["userMessage"],
        "scenario_state": req["scenarioState"],
        "attempts": [],
    }
    return case, req, typed, row


def test_free_text_schedule_balanced_and_baseline_prompt_unchanged():
    case, req, typed, _ = _fixture()
    old = candidate_context(
        [{"role": "user", "content": "native"}], "hospital_extraction", req["scenarioState"], typed
    )
    new = candidate_context(
        [{"role": "user", "content": "native"}],
        "hospital_extraction",
        req["scenarioState"],
        typed,
        additional_id_fields=("department", "user_name"),
    )
    assert "번호형 이외의 필드는 기존 추출 계약을 따른다." in old[-1]["content"]
    assert "번호형 이외의 필드는 기존 추출 계약을 따른다." not in new[-1]["content"]
    assert "자유 텍스트 ID 필드" in new[-1]["content"]
    schedule = scheduled_requests(FREE_TEXT_ARMS, list(range(20)), counterbalanced=True)
    assert len(schedule) == 80
    for index in range(20):
        assert schedule[index * 4 : index * 4 + 4] == [
            (FREE_TEXT_ARMS[(index + pos) % 4], index) for pos in range(4)
        ]


@pytest.mark.graph_flow
@pytest.mark.parametrize("mode", ["quote_guard", "ids"])
@pytest.mark.parametrize("fail", [False, True])
def test_free_text_guard_and_id_fail_closed_inside_native_retry(monkeypatch, mode, fail):
    case, req, typed, row = _fixture()
    snapshot = deepcopy(req)
    row["arm"] = (
        "hangul_candidate_ids_scope_free_guard"
        if mode == "quote_guard"
        else "hangul_candidate_ids_scope_free_ids"
    )
    free = build_free_text_plan(typed, req["scenarioState"])
    name = case["expected"]["free_text_delta"]["user_name"]
    source = case["expected"]["free_text_sources"]["user_name"]
    name_span = next(
        c
        for c in free.candidates
        if (c.start, c.end, c.surface) == (source["start"], source["end"], name)
    )
    from dataclasses import asdict

    if mode == "ids":
        row["free_source_generated"] = [asdict(s) for s in free.generated]
        row["free_source_rows"] = free.prompt_rows()
        row["free_field_choices"] = free.field_choices
    time_choice = next(
        c.selection_id
        for c in typed.candidates
        if c.field == "time" and c.surface == "오후 1시 40분"
    )
    good = {
        **llm_structured.DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "intent": "reservation",
        "user_action": "continue_collecting",
        "date": "K",
        "time": time_choice,
        "department": "K" if mode == "ids" else None,
        "user_name": "N" + name_span.candidate_id if mode == "ids" else name,
    }
    bad = {**good, "user_name": "NF999" if mode == "ids" else "원문에없는이름"}
    outputs = [json.dumps(bad if fail else good, ensure_ascii=False)] * (2 if fail else 1)
    mock = Mock(side_effect=outputs)

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        if mode == "quote_guard":
            validator = free_text_quote_validator(validator, row, free.fields)
        validator = candidate_decoder_validator(validator, row, typed)
        if mode == "ids":
            validator = free_text_decoder_validator(validator, row, free)

        def logged(messages):
            raw = completion(messages)
            row["attempts"].append({"raw": raw})
            return raw

        return complete_validated_json(
            messages,
            completion=logged,
            validator=recorded_validator(
                validator, row, reservation_grounding=False, record_native_delta=True
            ),
            operation=operation,
            max_attempts=max_attempts,
        )

    monkeypatch.setattr(llm_structured, "complete_hf_json", mock)
    monkeypatch.setattr(llm_structured, "complete_validated_json", instrumented)
    result = TestClient(app).post("/chat", json=req)
    row["http_status"] = result.status_code
    row["response"] = result.json()
    assert req == snapshot
    summary = summarize_free_text([row], {case["id"]: case})
    assert summary["free_fields_planned"] == 2
    if fail:
        assert result.status_code == 502
        assert "scenarioState" not in result.json()
        assert mock.call_count == 2
        assert summary["free_state_correct"] == 0
        assert summary["accepted_delta_observed"] == 0
        if mode == "quote_guard":
            assert summary["quote_guard_rejected"] == 2
            assert summary["rejected_attempt_delta_unsupported_source"] == 2
        else:
            assert summary["source_invalid_first"] == 1
            assert summary["source_exact_delivered"] == 0
    else:
        assert result.status_code == 200
        assert result.json()["scenarioState"]["user_name"] == name
        assert mock.call_count == 1
        assert summary["free_state_correct"] == 2
        assert summary["accepted_delta_correct"] == 2
        if mode == "ids":
            assert (
                summary["source_generated"]
                == summary["source_retained"]
                == summary["source_selectable"]
                == summary["source_exact_delivered"]
                == 1
            )


def test_unobserved_candidate_pool_is_not_classified_as_a_model_choice():
    case, _, _, row = _fixture()
    row.update(
        arm=FREE_TEXT_ARMS[-1],
        http_status=502,
        response={"error": {}},
        gate_attempts=[{"validator_status": "ValueError"}],
    )
    summary = summarize_free_text([row], {case["id"]: case})
    assert summary["candidate_rows_planned"] == 1
    assert summary["candidate_rows_observed"] == 0
    assert summary["source_planned"] == summary["source_generation_unobserved"] == 1
    assert summary["source_unobserved_first"] == summary["source_unobserved_accepted"] == 1
    assert summary["source_not_selected_first"] == summary["source_not_selected_accepted"] == 0
    assert summary["source_generated"] == 0


def test_isolated_blocks_preserve_global_schedule():
    from experiments.release_schema_constraint.runner import isolate_free_text_schedule

    protocol = json.loads(
        (
            ROOT / "experiments/release_schema_constraint/protocol_reservation_free_text_v2.json"
        ).read_text()
    )
    cases = [{"case_id": case_id, "turn": turn} for case_id, turn in protocol["checkpoints"]]
    schedule = scheduled_requests(protocol["arms"], cases, counterbalanced=True)
    combined = []
    for block in range(4):
        checkpoints, rows = isolate_free_text_schedule(schedule, protocol, block)
        assert checkpoints == protocol["checkpoints"][block * 5 : (block + 1) * 5]
        assert len(rows) == 20
        combined.extend(rows)
    assert combined == schedule
    for invalid in (-1, 4, None, True):
        with pytest.raises(ValueError):
            isolate_free_text_schedule(schedule, protocol, invalid)
    with pytest.raises(ValueError):
        isolate_free_text_schedule(schedule[:-1], protocol, 3)


def test_provider_error_diagnostic_does_not_record_message():
    from experiments.release_schema_constraint.runner import provider_error_metadata

    try:
        try:
            raise RuntimeError("MPS backend out of memory: private content")
        except RuntimeError as cause:
            raise ValueError("provider failed: private content") from cause
    except ValueError as error:
        assert provider_error_metadata(error) == {
            "provider_error_type": "ValueError",
            "provider_cause_type": "RuntimeError",
            "provider_error_kind": "mps_oom",
        }
