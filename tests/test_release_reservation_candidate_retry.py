"""Actual service /chat retry using the experimental source-ID adapter, no model."""

import json
from copy import deepcopy
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from experiments.release_schema_constraint.candidate_ids import build_candidate_id_plan
from experiments.release_schema_constraint.runner import (
    candidate_context,
    candidate_decoder_validator,
    recorded_validator,
    reservation_context,
)
from experiments.release_schema_constraint.schema import build_schema
from llm.structured_output import complete_validated_json
from main import app
from services.flow.reservation.restaurant import llm_structured

MESSAGE = "저녁 7시로 예약하고 싶습니다. 이름은 유가람입니다."


def _response(**fields):
    return {
        **llm_structured.DEFAULT_RESTAURANT_STRUCTURED_RESULT,
        "user_action": "continue_collecting",
        **fields,
    }


def _plan(prior):
    return build_candidate_id_plan(
        build_schema(
            "restaurant_extraction", "collecting_reservation_info", prior, conditioned=True
        ),
        MESSAGE,
        prior,
    )


def test_candidate_prompt_preserves_prior_but_separates_id_and_native_contracts():
    prior = {"date": "2029-10-06", "party_size": "2명", "time": None, "user_name": None}
    plan = _plan(prior)
    messages = [{"role": "user", "content": "native prompt"}]
    baseline = reservation_context(messages, "restaurant_extraction", prior)[-1]["content"]
    candidate = candidate_context(messages, "restaurant_extraction", prior, plan)[-1]["content"]
    assert "이전 값이 그대로라면 복사하지 말고 null로 두며" in baseline
    assert "continue_collecting에서 유지 K, 보류 U" in candidate
    assert "그 외 업무 필드는 이전 값이 그대로라면 복사하지 말고 null로" in candidate
    assert 'user_action은 "unknown", intent는 기존 시나리오 계약대로' in candidate
    assert "이번 턴 업무 필드만 null" in candidate
    assert "unknown이면 모든 필드는 null" not in candidate
    assert messages == [{"role": "user", "content": "native prompt"}]


@pytest.mark.graph_flow
@pytest.mark.parametrize("bad_kind", ["extra", "blank_id", "blank_output"])
def test_candidate_native_retry_exhaustion_then_success(monkeypatch, bad_kind):
    client = TestClient(app)
    payload = {
        "category": "예약",
        "title": "식당 예약",
        "description": "식당 예약 통화 훈련",
        "userMessage": "2029년 10월 6일에 2명 예약하고 싶습니다.",
    }
    monkeypatch.setattr(
        llm_structured,
        "complete_hf_json",
        Mock(return_value=json.dumps(_response(date="2029년 10월 6일", party_size="2명"))),
    )
    seed = client.post("/chat", json=payload)
    assert seed.status_code == 200
    prior = seed.json()
    payload.update(
        userMessage=MESSAGE,
        conversationState=prior["conversationState"],
        scenarioState=deepcopy(prior["scenarioState"]),
    )
    snapshot = deepcopy(payload)
    plan = _plan(payload["scenarioState"])
    good = _response(date="K", time="N01", party_size="K", user_name="유가람")
    bad = {**good, "unexpected": None} if bad_kind == "extra" else {**good, "time": " "}
    bad_raw = " " if bad_kind == "blank_output" else json.dumps(bad)
    completion = Mock(side_effect=[bad_raw, bad_raw, json.dumps(good)])
    current = {"arm": "hangul_candidate_ids", "user_message": MESSAGE, "attempts": []}

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        def recorded_completion(messages):
            raw = completion(messages)
            current["attempts"].append({"raw": raw})
            return raw

        return complete_validated_json(
            candidate_context(messages, operation, payload["scenarioState"], plan),
            completion=recorded_completion,
            validator=recorded_validator(
                candidate_decoder_validator(validator, current, plan),
                current,
                reservation_grounding=False,
                record_native_delta=True,
            ),
            operation=operation,
            max_attempts=max_attempts,
        )

    monkeypatch.setattr(llm_structured, "complete_hf_json", completion)
    monkeypatch.setattr(llm_structured, "complete_validated_json", instrumented)
    failed = client.post("/chat", json=payload)
    assert failed.status_code == 502
    assert "scenarioState" not in failed.json()
    assert payload == snapshot
    assert completion.call_count == 2
    assert [item["raw"] for item in current["attempts"]] == [bad_raw, bad_raw]
    assert all(item.get("validator_status") != "valid" for item in current["attempts"])
    retried = client.post("/chat", json=payload)
    assert retried.status_code == 200
    assert completion.call_count == 3
    state = retried.json()["scenarioState"]
    assert state["party_size"] == "2명"
    assert state["date"] == "2029년 10월 6일"
    assert state["time"] == "저녁 7시"
    assert state["user_name"] == "유가람"
    assert current["attempts"][-1]["validator_status"] == "valid"
