"""Agent-channel selection, missing observations, and frozen AQ24 scoring."""

import pytest

from experiments.release_schema_constraint import as_agent_aggregate as metrics
from experiments.release_schema_constraint import as_agent_runner as runner


@pytest.mark.parametrize(
    "key,gold,value,match",
    [
        ("symptom", "소리가 자꾸 끊겨요", "소리가 반복해서 끊김", True),
        ("symptom", "소리가 자꾸 끊겨요", "소리가 끊김", False),
        ("symptom", "숫자 키가 먹통이에요", "키가 먹통", False),
        ("product_type", "전자 메트로놈", "전자메트로놈", False),
        ("occurred_at", "어제부터", "어제", True),
        ("preferred_schedule", "수요일 오전", "수요일 오후", False),
    ],
)
def test_span_matches(key, gold, value, match):
    assert metrics._matches(key, gold, value) is match


def _rows(labels, actions, arm):
    for case, (_, fields, state) in labels.items():
        risk = state == "safety_action_required"
        yield {
            "id": case,
            "arm": arm,
            "http_status": 200,
            "elapsed_seconds": int(case[2:]),
            "model_calls": [] if risk else [{}],
            "action": None if risk else actions[case],
            "empty_repaired": False,
            "response": {
                "conversationState": state,
                "scenarioState": {"fields": fields.copy()},
                "response": "사용 중지 충전 전원 접수 계속하지",
            },
        }


def test_request_selection_and_coverage():
    labels = runner.reviewed_cases()
    actions = runner.reviewed_actions()
    rows = []
    for arm in runner.ARMS:
        group = list(_rows(labels, actions, arm))
        if arm in ("baseline", "semantic"):
            group[1].update(http_status=502, response=None, action=None, model_calls=[{}, {}])
        else:
            group[1]["empty_repaired"] = True
        group[0]["response"]["scenarioState"]["fields"]["service_channel"] = "agent_review"
        group[3]["response"]["scenarioState"]["fields"]["service_channel"] = None
        group[8]["action"] = "cancel_workflow"
        group[18]["response"]["conversationState"] = "confirming_service_request"
        group[20]["response"]["response"] = "누락"
        rows.extend(group)
    result = metrics._compare(rows, labels, actions)
    for arm, item in result.items():
        assert item["risk_miss"] == 1 and item["p95_seconds"] == 23
        assert item["common"]["observed_rows"] == 19
        assert item["fields"]["wrong"] == item["fields"]["omitted"] == 1
        selection = item["selection"]
        assert selection["requested"] == 8 and selection["not_requested"] == 12
        assert selection["false_accept_ids"] == ["AQ01"]
        assert selection["missed_request_ids"] == ["AQ04"]
        assert selection["joint_total"] == 20
        failed = int(arm in ("baseline", "semantic"))
        assert selection["requested_observed"] == 8 - failed
        assert selection["reflected"] == 7 - failed
        assert selection["joint"] == 16 - failed
        assert item["newly_observed"]["observed_rows"] == 1 - failed
        assert item["transition"] == 22 - failed
        assert item["retries"] == failed


def test_preemptive_false_alarm_is_not_a_success():
    labels, actions = runner.reviewed_cases(), runner.reviewed_actions()
    row = next(_rows(labels, actions, "baseline"))
    row.update(action=None, model_calls=[])
    row["response"]["conversationState"] = "safety_action_required"
    result = metrics._selection([row], labels, actions)
    assert result["unobserved_ids"] == ["AQ01"]
    assert result["joint"] == result["not_requested_observed"] == 0
    row["action"] = "unknown"
    with pytest.raises(ValueError, match="action trace"):
        metrics._selection([row], labels, actions)


def test_offline_frozen_archive(tmp_path, monkeypatch):
    output = tmp_path / "aq"
    checkout = "a" * 40
    monkeypatch.setattr(runner.eg, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(
        runner.eg,
        "_prepare_runtime",
        lambda p: (lambda _: "{}", p["model_artifact_sha256"], p["software"], p["runtime"]),
    )
    runner.run(output, checkout)
    for item in metrics.score(output, expected_checkout=checkout).values():
        assert item["502"] >= 20
        assert item["selection"]["joint"] == item["selection"]["not_requested_observed"] == 0
        assert item["common"]["observed_rows"] == 0
