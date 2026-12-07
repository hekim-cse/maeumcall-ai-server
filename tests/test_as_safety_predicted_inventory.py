import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_connected_pipeline import EventDecision
from experiments.as_safety_predicted_inventory import (
    CONFIRM,
    GENERAL,
    IMMEDIATE,
    inventory_messages,
    inventory_schema,
    shadow_route,
    validate_inventory,
)
from experiments.as_safety_v2.json_contract import ValidationError

MESSAGE = "전기포트를 접수하려고요. 전기포트 모터에서 연기가 났어요."


def raw_inventory(*, occurrence="observed", events=True, overflow=False):
    return json.dumps(
        {
            "target_span": {"clause_index": 1, "quote": "전기포트"},
            "events": (
                [
                    {
                        "event_span": {"clause_index": 2, "quote": "연기가 났어요"},
                        "occurrence": occurrence,
                    }
                ]
                if events
                else []
            ),
            "overflow": overflow,
        },
        ensure_ascii=False,
    )


def test_inventory_request_has_only_raw_message_and_contract():
    request = inventory_messages(MESSAGE)
    assert "전기포트를 접수하려고요." in request[1]["content"]
    assert "전기포트 모터에서 연기가 났어요." in request[1]["content"]
    assert set(inventory_schema(MESSAGE)["required"]) == {"target_span", "events", "overflow"}
    checked = validate_inventory(raw_inventory(), MESSAGE)
    assert checked["target_span"]["quote"] == "전기포트"
    assert checked["events"][0]["event_span"]["quote"] == "연기가 났어요"


def test_invalid_target_cannot_enter_connected_pipeline(monkeypatch):
    fake = Mock()
    monkeypatch.setattr("experiments.as_safety_predicted_inventory.connected_event", fake)
    raw = raw_inventory().replace("전기포트", "다리미")
    with pytest.raises(ValidationError):
        validate_inventory(raw, MESSAGE)
    assert shadow_route(MESSAGE, raw, kiwi=Mock(), baseline_safety_status=None).route == CONFIRM
    assert (
        shadow_route(MESSAGE, raw, kiwi=Mock(), baseline_safety_status="safety_issue").route
        == IMMEDIATE
    )
    fake.assert_not_called()


def test_predicted_values_pass_to_connected_pipeline(monkeypatch):
    fake = Mock(return_value=EventDecision((), None, "current", "test", IMMEDIATE))
    monkeypatch.setattr("experiments.as_safety_predicted_inventory.connected_event", fake)
    kiwi = Mock()
    assert shadow_route(MESSAGE, raw_inventory(), kiwi=kiwi, baseline_safety_status=None).route == (
        IMMEDIATE
    )
    args = fake.call_args.args
    assert args == (
        MESSAGE,
        {"clause_index": 1, "quote": "전기포트"},
        {"clause_index": 2, "quote": "연기가 났어요"},
        "observed",
        kiwi,
    )


def test_baseline_disagreement_requires_confirmation(monkeypatch):
    fake = Mock(return_value=EventDecision((), None, "other", "test", GENERAL))
    monkeypatch.setattr("experiments.as_safety_predicted_inventory.connected_event", fake)
    assert (
        shadow_route(
            MESSAGE, raw_inventory(), kiwi=Mock(), baseline_safety_status="safety_issue"
        ).route
        == CONFIRM
    )
    assert shadow_route(
        MESSAGE, raw_inventory(), kiwi=Mock(), baseline_safety_status=None
    ).route == (GENERAL)


def test_empty_inventory_does_not_clear_baseline_guard():
    assert (
        shadow_route(
            MESSAGE, raw_inventory(events=False), kiwi=Mock(), baseline_safety_status="safety_issue"
        ).route
        == IMMEDIATE
    )
