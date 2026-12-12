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
