import json

import pytest

from llm.errors import AIResponseValidationError
from llm.structured_output import complete_validated_json, require_exact_keys
from services.flow.delivery.contracts import ORDER_CHANGE_SPEC as spec
from services.flow.service_workflow import structured


def test_repair_does_not_replay_generated_keys_or_values():
    messages = [{"role": "user", "content": "original"}]
    attempts = []

    def complete(request):
        attempts.append(request)
        return '{"unexpected_private":"sensitive"}' if len(attempts) == 1 else '{"answer":null}'

    def check(value):
        require_exact_keys(value, {"answer"})
        return value

    assert complete_validated_json(
        messages, completion=complete, validator=check, operation="test_extraction"
    ) == {"answer": None}
    assert len(attempts) == 2 and attempts[0] == messages
    assert "original" in str(attempts[1]) and "answer" in str(attempts[1])
    assert "unexpected_private" not in str(attempts[1]) and "sensitive" not in str(attempts[1])


@pytest.mark.parametrize("new_value", ["menu_option", "invalid", None])
def test_retry_hides_stored_values_and_revalidates_delta(monkeypatch, new_value):
    requests = []
    current = dict.fromkeys(spec.field_keys) | {"order_number": "K-PRIVATE"}

    def generate(messages):
        requests.append(messages)
        fields = (
            current if len(requests) == 1 else dict.fromkeys(current) | {"change_type": new_value}
        )
        return json.dumps(
            {
                "intent": spec.intent,
                "user_action": "provide_details",
                "change_field": None,
                "fields": fields,
            }
        )

    monkeypatch.setattr(structured, "complete_hf_json", generate)

    def analyze():
        return structured.analyze_service_workflow_message(
            spec,
            conversation_state=spec.collecting_state,
            current_fields=current,
            user_message="메뉴 옵션을 바꾸고 싶어요.",
        )

    if new_value == "menu_option":
        assert analyze()["fields"] == dict.fromkeys(current) | {"change_type": new_value}
    else:
        with pytest.raises(AIResponseValidationError):
            analyze()
    assert len(requests) == 2
    assert "K-PRIVATE" in str(requests[0]) and "K-PRIVATE" not in str(requests[1])
    assert "order_number" in str(requests[1]) and "메뉴 옵션" in str(requests[1])
    assert current["order_number"] == "K-PRIVATE"


@pytest.mark.parametrize(
    "action", ["confirm", "change_time", "cancel_reservation", "ask_other_time"]
)
def test_invalid_turn_cannot_authorize_control_on_retry(action):
    attempts = iter(["{}", json.dumps({"user_action": action})])

    def validate(parsed):
        require_exact_keys(parsed, {"user_action"})
        return parsed

    with pytest.raises(AIResponseValidationError):
        complete_validated_json(
            [{"role": "user", "content": "original"}],
            completion=lambda _: next(attempts),
            validator=validate,
            operation="test_extraction",
        )


def test_missing_key_repair_cannot_rewrite_topic():
    attempts = iter(['{"topic":"first"}', '{"topic":"second","name":null}'])

    def validate(parsed):
        require_exact_keys(parsed, {"topic", "name"})
        return parsed

    with pytest.raises(AIResponseValidationError):
        complete_validated_json(
            [{"role": "user", "content": "original"}],
            completion=lambda _: next(attempts),
            validator=validate,
            operation="test_extraction",
        )


@pytest.mark.parametrize(
    "raw,reason",
    [
        ('{"user_action":"confirm","name":"A"}', "retry cannot authorize"),
        ('{"user_action":"unknown","name":"B"}', "schema repair changed"),
    ],
)
def test_private_probe_records_final_guard_failure(raw, reason):
    from scripts.probe_gn_contract import _trace_validation

    attempts = []
    outputs = iter(['{"name":"A"}', raw])

    def validate(parsed):
        require_exact_keys(parsed, {"user_action", "name"})
        return parsed

    with pytest.raises(AIResponseValidationError):
        _trace_validation(complete_validated_json, attempts)(
            [{"role": "user", "content": "original"}],
            completion=lambda _: next(outputs),
            validator=validate,
            operation="test_extraction",
        )
    assert reason in attempts[-1]["reason"]
