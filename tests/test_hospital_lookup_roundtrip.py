import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from llm.errors import AIProviderUnavailableError
from main import app
from services.flow.reservation.common.availability_provider import (
    AvailabilityProviderConfigurationError,
)
from services.flow.reservation.hospital import llm_structured, nodes

pytestmark = pytest.mark.graph_flow


def _model_result(action, **fields):
    return json.dumps(
        {
            **llm_structured.DEFAULT_HOSPITAL_STRUCTURED_RESULT,
            "user_action": action,
            **fields,
        },
        ensure_ascii=False,
    )


@pytest.fixture
def harness(monkeypatch):
    outputs = []
    model_calls = []
    lookup_calls = []
    resolve = nodes.resolve_hospital_availability

    def complete(messages):
        model_calls.append(messages)
        output = outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output

    def lookup(state):
        lookup_calls.append(dict(state))
        return resolve(state)

    monkeypatch.setattr(llm_structured, "complete_hf_json", complete)
    monkeypatch.setattr(nodes, "resolve_hospital_availability", lookup)
    return TestClient(app), outputs, model_calls, lookup_calls


def _request(message, *, prior=None):
    payload = {
        "category": "예약",
        "title": "병원 예약",
        "description": "병원 예약 통화 훈련",
        "userMessage": message,
    }
    if prior is not None:
        payload.update(
            conversationState=prior["conversationState"],
            scenarioState=deepcopy(prior["scenarioState"]),
        )
    return payload


def _start(harness, time="오후"):
    client, outputs, _, lookup_calls = harness
    outputs.append(
        _model_result(
            "continue_collecting",
            intent="reservation",
            department="내과",
            date="내일",
            time=time,
            user_name="김개굴",
        )
    )
    response = client.post(
        "/chat", json=_request(f"내일 {time} 내과 진료 예약하고 싶습니다. 김개굴입니다.")
    )
    assert response.status_code == 200
    body = response.json()
    assert body["conversationState"] == "confirming_info"
    assert lookup_calls == []
    return body


def _assert_fields_preserved(prior, current):
    for field in ("service_name", "department", "date", "time", "user_name"):
        assert current["scenarioState"][field] == prior["scenarioState"][field]


@pytest.mark.parametrize(
    ("time", "expected", "next_action", "selected"),
    [
        ("오후", "reservation_available", "confirm_available_time", "오후 3시"),
        ("오후 4시", "reservation_unavailable", "select_alternative_time", "오후 3시"),
    ],
)
def test_confirmation_lookup_roundtrip_requires_second_action(
    harness, time, expected, next_action, selected
):
    client, outputs, model_calls, lookup_calls = harness
    prior = _start(harness, time)
    outputs.append(_model_result("confirm_reservation_info"))

    response = client.post("/chat", json=_request("네, 맞습니다.", prior=prior))

    assert response.status_code == 200
    result = response.json()
    assert result["conversationState"] == expected
    state = result["scenarioState"]
    assert state["conversation_state"] == expected
    assert state["reservation_confirmed"] is not True
    assert state["selected_time"] is None
    assert state["user_action"] == "confirm_reservation_info"
    assert result["simulation"] == {"mode": "simulation", "externalEffect": False}
    assert result["shouldEndCall"] is False
    assert result["recommendedReplies"]
    assert selected in result["response"]
    _assert_fields_preserved(prior, result)
    assert len(model_calls) == 2
    assert len(lookup_calls) == 1

    outputs.append(
        _model_result(
            next_action,
            **({"selected_time": selected} if next_action == "select_alternative_time" else {}),
        )
    )
    response = client.post("/chat", json=_request(f"{selected}로 예약해 주세요.", prior=result))
    assert response.status_code == 200
    confirmed = response.json()
    assert confirmed["conversationState"] == "reservation_confirmed"
    assert confirmed["scenarioState"]["selected_time"] == selected
    assert confirmed["scenarioState"]["reservation_confirmed"] is True
    assert confirmed["simulation"] == {"mode": "simulation", "externalEffect": False}
    _assert_fields_preserved(result, confirmed)
    assert len(lookup_calls) == 1


@pytest.mark.parametrize(
    ("action", "changed_field", "expected"),
    [
        ("unknown", None, "confirming_info"),
        ("change_department", "department", "asking_department"),
        ("change_date", "date", "asking_date"),
        ("change_time", "time", "asking_time"),
        ("change_user_name", "user_name", "asking_user_name"),
    ],
)
def test_unconfirmed_or_corrected_info_does_not_lookup(harness, action, changed_field, expected):
    client, outputs, _, lookup_calls = harness
    prior = _start(harness)
    outputs.append(_model_result(action))

    response = client.post("/chat", json=_request("다시 확인할게요.", prior=prior))
    assert response.status_code == 200
    current = response.json()
    assert current["conversationState"] == expected
    for field in ("service_name", "department", "date", "time", "user_name"):
        if field == changed_field:
            assert current["scenarioState"][field] is None
        elif action == "change_date" and field == "time":
            assert current["scenarioState"][field] is None
        else:
            assert current["scenarioState"][field] == prior["scenarioState"][field]
    assert current["scenarioState"]["reservation_confirmed"] is not True
    assert lookup_calls == []


def test_malformed_model_response_can_retry_from_same_snapshot(harness):
    client, outputs, model_calls, lookup_calls = harness
    prior = _start(harness)
    payload = _request("네, 맞습니다.", prior=prior)
    snapshot = deepcopy(payload)
    outputs.extend(["JSON이 아닙니다", '{"user_action":"confirm_reservation_info"}'])

    response = client.post("/chat", json=payload)
    assert response.status_code == 502
    assert response.json() == {
        "error": {
            "code": "AI_RESPONSE_VALIDATION_FAILED",
            "message": "AI 응답을 검증하지 못했습니다. 요청을 다시 시도해 주세요.",
        }
    }
    assert payload == snapshot
    assert len(model_calls) == 3
    assert lookup_calls == []

    outputs.append(_model_result("confirm_reservation_info"))
    response = client.post("/chat", json=snapshot)
    assert response.status_code == 200
    result = response.json()
    assert result["conversationState"] == "reservation_available"
    assert result["scenarioState"]["reservation_confirmed"] is not True
    _assert_fields_preserved(prior, result)
    assert len(model_calls) == 4
    assert len(lookup_calls) == 1


def test_model_provider_failure_cannot_lookup(harness):
    client, outputs, _, lookup_calls = harness
    prior = _start(harness)
    outputs.append(AIProviderUnavailableError("test provider unavailable"))

    response = client.post("/chat", json=_request("네, 맞습니다.", prior=prior))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AI_PROVIDER_UNAVAILABLE"
    assert "scenarioState" not in response.json()
    assert lookup_calls == []


def test_availability_provider_failure_returns_no_new_state(harness, monkeypatch):
    client, outputs, _, lookup_calls = harness
    prior = _start(harness)
    outputs.append(_model_result("confirm_reservation_info"))

    def failed_lookup(state):
        lookup_calls.append(dict(state))
        raise AvailabilityProviderConfigurationError("test catalog unavailable")

    monkeypatch.setattr(nodes, "resolve_hospital_availability", failed_lookup)
    response = client.post("/chat", json=_request("네, 맞습니다.", prior=prior))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "AVAILABILITY_PROVIDER_CONFIGURATION_ERROR"
    assert "scenarioState" not in response.json()
    assert len(lookup_calls) == 1


def test_legacy_waiting_state_is_resumable_but_unknown_never_looks_up(harness):
    client, outputs, _, lookup_calls = harness
    legacy = _start(harness)
    legacy["conversationState"] = "checking_availability"
    legacy["scenarioState"].update(
        conversation_state="checking_availability", user_action="confirm_reservation_info"
    )
    outputs.append(_model_result("unknown"))

    response = client.post("/chat", json=_request("잠시만요.", prior=legacy))
    assert response.status_code == 200
    waiting = response.json()
    assert waiting["conversationState"] == "checking_availability"
    _assert_fields_preserved(legacy, waiting)
    assert lookup_calls == []

    outputs.append(_model_result("lookup_availability"))
    response = client.post("/chat", json=_request("네, 기다리겠습니다.", prior=waiting))
    assert response.status_code == 200
    available = response.json()
    assert available["conversationState"] == "reservation_available"
    assert available["scenarioState"]["reservation_confirmed"] is not True
    _assert_fields_preserved(legacy, available)
    assert len(lookup_calls) == 1


@pytest.mark.parametrize("embedded", [True, False])
def test_client_cannot_invoke_internal_reservation_lookup(harness, embedded):
    client, _, model_calls, lookup_calls = harness
    prior = _start(harness)
    payload = _request("예약 가능 시간을 알려주세요.", prior=prior)
    if embedded:
        payload["scenarioState"]["conversation_state"] = "reservation_lookup"
    else:
        payload["conversationState"] = "reservation_lookup"

    response = client.post("/chat", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONVERSATION_STATE_INVALID"
    assert len(model_calls) == 1
    assert lookup_calls == []


@pytest.mark.parametrize(
    ("current", "action"),
    [
        ("confirming_info", "confirm_reservation_info"),
        ("checking_availability", "lookup_availability"),
    ],
)
def test_incomplete_resumed_state_cannot_lookup(harness, current, action):
    client, outputs, _, lookup_calls = harness
    payload = _request("네, 진행해주세요.")
    payload["conversationState"] = current
    outputs.append(_model_result(action))

    response = client.post("/chat", json=payload)
    assert response.status_code == 200
    assert response.json()["conversationState"] == "asking_department"
    assert lookup_calls == []


@pytest.mark.parametrize("legacy_state", ["confirming_info", "checking_availability"])
def test_incomplete_versioned_snapshot_is_rejected_before_model_or_lookup(harness, legacy_state):
    client, _, model_calls, lookup_calls = harness
    prior = _start(harness)
    payload = _request("네, 맞습니다.", prior=prior)
    payload["conversationState"] = legacy_state
    payload["scenarioState"]["conversation_state"] = legacy_state
    payload["scenarioState"]["user_name"] = None
    calls_before = len(model_calls)

    response = client.post("/chat", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SCENARIO_STATE_INVALID"
    assert len(model_calls) == calls_before
    assert lookup_calls == []
