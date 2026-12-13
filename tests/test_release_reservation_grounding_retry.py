import json
from copy import deepcopy
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from experiments.release_schema_constraint import reservation_grounding
from experiments.release_schema_constraint.runner import recorded_validator
from llm.errors import AIResponseValidationError
from llm.structured_output import complete_validated_json
from main import app
from services.flow.reservation.restaurant import llm_structured

MESSAGE = "저녁 7시로 예약하고 싶습니다. 이름은 유가람입니다."
ERROR = "Unsupported or ambiguous current-turn typed fields: party_size"
GUARDED_ARMS = ["hangul_context_guarded", "hangul_context_masked"]


def _output(**fields):
    return json.dumps(
        {
            **llm_structured.DEFAULT_RESTAURANT_STRUCTURED_RESULT,
            "user_action": "continue_collecting",
            **fields,
        },
        ensure_ascii=False,
    )


def _install_adapter(monkeypatch, arm, message, outputs):
    """Use the restaurant's native validation and retry, replacing only model I/O."""
    current = {"arm": arm, "user_message": message, "attempts": []}
    completion = Mock(side_effect=outputs)
    guard = Mock(wraps=reservation_grounding.validate_grounded_delta)

    def instrumented(messages, *, completion, validator, operation, max_attempts=2):
        def recorded_completion(messages):
            raw = completion(messages)
            current["attempts"].append({"raw": raw})
            return raw

        return complete_validated_json(
            messages,
            completion=recorded_completion,
            validator=recorded_validator(validator, current, reservation_grounding=True),
            operation=operation,
            max_attempts=max_attempts,
        )

    monkeypatch.setattr(llm_structured, "complete_hf_json", completion)
    monkeypatch.setattr(llm_structured, "complete_validated_json", instrumented)
    monkeypatch.setattr(reservation_grounding, "validate_grounded_delta", guard)
    return current, completion, guard


def _assert_grounding_failure(record):
    assert record["grounding_checks"] == {
        "time": "supported",
        "party_size": "unsupported",
        "user_name": "unverified",
    }
    assert record["validator_status"] == "ValueError"
    assert record["validator_error"] == ERROR


@pytest.mark.parametrize("arm", GUARDED_ARMS)
def test_guarded_native_retry_exhaustion_records_both_rejections(monkeypatch, arm):
    bad_outputs = [
        _output(time="저녁 7시", party_size=count, user_name="유가람") for count in ("4명", "3명")
    ]
    current, completion, guard = _install_adapter(monkeypatch, arm, MESSAGE, bad_outputs)

    with pytest.raises(AIResponseValidationError) as exc:
        llm_structured.analyze_restaurant_reservation_user_message(
            "collecting_reservation_info", MESSAGE
        )

    assert isinstance(exc.value.__cause__, ValueError)
    assert str(exc.value.__cause__) == ERROR
    assert completion.call_count == guard.call_count == 2
    assert len(current["attempts"]) == 2
    assert [record["raw"] for record in current["attempts"]] == bad_outputs
    for record in current["attempts"]:
        _assert_grounding_failure(record)


@pytest.mark.parametrize("arm", GUARDED_ARMS)
def test_guarded_native_retry_accepts_corrected_delta(monkeypatch, arm):
    bad = _output(time="저녁 7시", party_size="4명", user_name="유가람")
    good = _output(time="저녁 7시", user_name="유가람")
    current, completion, guard = _install_adapter(monkeypatch, arm, MESSAGE, [bad, good])

    result = llm_structured.analyze_restaurant_reservation_user_message(
        "collecting_reservation_info", MESSAGE
    )

    assert result == json.loads(good)
    assert completion.call_count == guard.call_count == 2
    _assert_grounding_failure(current["attempts"][0])
    assert current["attempts"][1] == {
        "raw": good,
        "grounding_checks": {"time": "supported", "user_name": "unverified"},
        "validator_status": "valid",
    }


def test_unguarded_arm_records_grounding_without_rejecting_native_result(monkeypatch):
    bad = _output(time="저녁 7시", party_size="4명", user_name="유가람")
    current, completion, guard = _install_adapter(monkeypatch, "hangul_context", MESSAGE, [bad])

    result = llm_structured.analyze_restaurant_reservation_user_message(
        "collecting_reservation_info", MESSAGE
    )

    assert result == json.loads(bad)
    assert completion.call_count == 1
    guard.assert_not_called()
    assert current["attempts"] == [
        {
            "raw": bad,
            "grounding_checks": {
                "time": "supported",
                "party_size": "unsupported",
                "user_name": "unverified",
            },
            "validator_status": "valid",
        }
    ]


@pytest.mark.graph_flow
@pytest.mark.parametrize("arm", GUARDED_ARMS)
def test_guarded_chat_failure_returns_no_state_and_retry_keeps_prior_count(monkeypatch, arm):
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
        Mock(return_value=_output(date="2029년 10월 6일", party_size="2명")),
    )
    start = client.post("/chat", json=payload)
    assert start.status_code == 200
    prior = start.json()
    assert prior["conversationState"] == "collecting_reservation_info"
    assert prior["scenarioState"]["party_size"] == "2명"
    payload.update(
        userMessage=MESSAGE,
        conversationState=prior["conversationState"],
        scenarioState=deepcopy(prior["scenarioState"]),
    )
    snapshot = deepcopy(payload)
    bad = _output(time="저녁 7시", party_size="4명", user_name="유가람")
    good = _output(time="저녁 7시", user_name="유가람")
    current, completion, guard = _install_adapter(monkeypatch, arm, MESSAGE, [bad, bad, good])

    response = client.post("/chat", json=payload)

    assert response.status_code == 502
    assert response.json() == {
        "error": {
            "code": "AI_RESPONSE_VALIDATION_FAILED",
            "message": "AI 응답을 검증하지 못했습니다. 요청을 다시 시도해 주세요.",
        }
    }
    assert payload == snapshot
    assert completion.call_count == guard.call_count == 2
    assert len(current["attempts"]) == 2
    for record in current["attempts"]:
        _assert_grounding_failure(record)

    retried = client.post("/chat", json=payload)

    assert retried.status_code == 200
    result = retried.json()
    assert result["conversationState"] == "confirming_info"
    assert result["scenarioState"]["party_size"] == "2명"
    assert result["scenarioState"]["date"] == "2029년 10월 6일"
    assert result["scenarioState"]["time"] == "저녁 7시"
    assert result["scenarioState"]["user_name"] == "유가람"
    assert completion.call_count == guard.call_count == 3
    assert current["attempts"][-1]["validator_status"] == "valid"
