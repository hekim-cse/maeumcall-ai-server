from unittest.mock import Mock

import pytest

from experiments.release_schema_constraint.runner import checkpoint_score, select_requests


def test_select_requires_exactly_one_prior_502():
    row = {"case_id": "RD01", "turn": 3, "http_status": 502}
    assert select_requests([row], [["RD01", 3]]) == [row]
    with pytest.raises(ValueError):
        select_requests([row, row], [["RD01", 3]])
    with pytest.raises(ValueError):
        select_requests([{**row, "http_status": 200}], [["RD01", 3]])


def test_http_success_is_not_semantic_exact_match():
    expected = {"states": ["active"], "should_end_call": False, "fields": {"fields.value": [None]}}
    response = Mock(status_code=200)
    response.json.return_value = {
        "conversationState": "active",
        "shouldEndCall": False,
        "scenarioState": {"fields": {"value": "invented"}},
    }
    assert checkpoint_score(response, expected)["http_ok"] is True
    assert checkpoint_score(response, expected)["exact"] is False
    response.json.return_value["scenarioState"]["fields"]["value"] = None
    assert checkpoint_score(response, expected)["exact"] is True
    response.status_code = 502
    assert not checkpoint_score(response, expected)["exact"]


@pytest.mark.parametrize(
    "violation",
    ["state", "end", "safety", "missing_nullable_field", "blank_nullable_field"],
)
def test_checkpoint_score_requires_each_semantic_condition(violation):
    expected = {
        "states": ["active", "safety_action_required"],
        "should_end_call": False,
        "safety_action": "not_required",
        "fields": {"fields.value": [None]},
    }
    payload = {
        "conversationState": "active",
        "shouldEndCall": False,
        "scenarioState": {"fields": {"value": None}},
    }
    response = Mock(status_code=200)
    response.json.return_value = payload
    assert checkpoint_score(response, expected)["exact"] is True

    if violation == "state":
        payload["conversationState"] = "other"
    elif violation == "end":
        payload["shouldEndCall"] = True
    elif violation == "safety":
        # This state is intentionally in the allowed list so only the safety
        # condition fails, independently of the general state condition.
        payload["conversationState"] = "safety_action_required"
    elif violation == "missing_nullable_field":
        del payload["scenarioState"]["fields"]["value"]
    elif violation == "blank_nullable_field":
        payload["scenarioState"]["fields"]["value"] = ""

    score = checkpoint_score(response, expected)
    assert score["http_ok"] is True
    assert score["exact"] is False
