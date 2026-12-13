from unittest.mock import Mock

import pytest

from experiments.release_safety_isolation.runner import score, select_requests, summarize


def test_frozen_selection_keeps_legacy_guard_success_and_failure():
    rows = [
        {"case_id": "RS01", "turn": 2, "http_status": 200},
        {"case_id": "RS02", "turn": 2, "http_status": 502},
    ]
    assert select_requests(rows, [["RS01", 2], ["RS02", 2]]) == rows
    with pytest.raises(ValueError):
        select_requests(rows + rows, [["RS01", 2]])


def test_failed_safety_response_cannot_count_as_preservation_or_no_warning():
    response = Mock(status_code=502)
    actual = score(
        response,
        {
            "states": ["collecting_service_request"],
            "should_end_call": False,
            "fields": {"fields.safety_status": [None]},
        },
        {"fields": {"product_type": "기기", "safety_status": None}},
    )
    assert actual["protected"] is None
    assert actual["prior_observed"] == 0
    assert not actual["field_checks"]["fields.safety_status"]


def test_existing_wrong_field_remains_wrong_not_repaired_by_safety_branch():
    expected = {
        "states": ["safety_action_required"],
        "should_end_call": False,
        "fields": {"fields.safety_status": ["safety_issue"], "fields.product_type": ["정답 제품"]},
    }
    response = Mock(status_code=200)
    response.json.return_value = {
        "conversationState": "safety_action_required",
        "shouldEndCall": False,
        "scenarioState": {
            "fields": {"safety_status": "safety_issue", "product_type": "실제 기존값"}
        },
    }
    actual = score(
        response, expected, {"fields": {"safety_status": None, "product_type": "실제 기존값"}}
    )
    assert actual["protected"] is True
    assert actual["prior_preserved"] == 1
    assert not actual["exact"]
    assert actual["unrelated_field_mutations"] == 0


def test_fallback_guard_is_not_a_classifier_success():
    row = {
        "case_id": "RS01",
        "turn": 2,
        "http_status": 200,
        "attempts": [{"stage": "safety"}],
        "classifier_attempted": True,
        "legacy_guard_fallback": True,
        "legacy_no_model_guard": False,
        "general_called": False,
        "detector_error": "AIResponseValidationError",
        "elapsed_seconds": 1.0,
        "score": {
            "protected": True,
            "safety_status": "safety_issue",
            "field_checks": {"fields.safety_status": True},
            "exact": True,
            "prior_preserved": 1,
            "prior_observed": 1,
            "prior_planned": 1,
            "unrelated_field_mutations": 0,
        },
    }
    result = summarize(
        [row], {"safety_strata": {"RS01": "direct"}, "safety_gold": {"RS01": "current_actual"}}
    )
    assert result["classifier_valid"] == 0 and result["classifier_exact"] == 0
    assert result["fallback_count"] == 1 and result["direct_protected"] == 1
