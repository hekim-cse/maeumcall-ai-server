"""AQ24 HTTP checks using controlled local completions."""

import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_agent_runner as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.fixture(scope="module")
def cases():
    return runner.inputs(json.loads(runner.eg.route.PROTOCOL.read_bytes()))


def test_frozen_and_blind(cases, tmp_path, monkeypatch):
    labels = runner.reviewed_cases()
    assert len(cases) == len(labels) == 24
    assert Counter(runner.reviewed_actions().values()) == {
        "provide_details": 19,
        "unknown": 1,
        "보호 우선": 4,
    }
    for case in cases:
        assert set(case) == {"id", "messages", "category", "title", "description", "scenario_key"}
        assert case["messages"] == [labels[case["id"]][0]]
    plan = list(runner.schedule(cases))
    for offset in range(4):
        assert Counter(a for a, _ in plan[offset::4]) == dict.fromkeys(runner.ARMS, 6)
    changed = tmp_path / "drift.md"
    changed.write_bytes(runner.REVIEW.read_bytes() + b" ")
    monkeypatch.setattr(runner, "REVIEW", changed)
    with pytest.raises(ValueError, match="hash mismatch"):
        runner.reviewed_cases()


def _completion(**fields):
    return json.dumps(
        dict(
            intent=SPEC.intent,
            change_field=None,
            user_action="provide_details",
            fields=dict.fromkeys(SPEC.field_keys) | fields,
        )
    )


@pytest.mark.parametrize("arm", runner.ARMS)
def test_empty_details_are_not_channel_only(cases, arm):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, lambda _: _completion(), arm, cases[0])
    repaired = arm in ("consistency", "combined")
    assert row["empty_repaired"] == repaired
    assert row["http_status"] == (200 if repaired else 502)
    assert row["action"] == ("provide_details" if repaired else None)
    assert len(row["model_calls"]) == (1 if repaired else 2)
    if repaired:
        fields = row["response"]["scenarioState"]["fields"]
        assert fields["product_type"] == "휴대용 라디오"
        assert fields["service_channel"] is None


def test_observe_unknown_and_control(cases):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        question = runner.first_turn(client, lambda _: _completion(), "combined", cases[8])
        cancel = json.loads(_completion())
        cancel["user_action"] = "cancel_workflow"
        control = runner.first_turn(
            client,
            lambda _: json.dumps(cancel),
            "combined",
            {**cases[1], "messages": ["수리 접수를 취소합니다."]},
        )
    assert question["action"] == "unknown"
    assert control["action"] == "cancel_workflow"
    assert control["response"]["conversationState"] == "cancelled"


def test_existing_kc_baseline_and_unmodified_raw(cases):
    raw = _completion(product_type="라디오")
    with TestClient(main.app, raise_server_exceptions=False) as client:
        original = runner.kc.first_turn(client, lambda _: raw, "combined", cases[1])
        baseline = runner.first_turn(client, lambda _: raw, "baseline", cases[1])
        semantic = runner.first_turn(client, lambda _: raw, "semantic", cases[1])
    for key in ("response", "http_status", "request", "model_calls"):
        assert original[key] == baseline[key]
    assert semantic["model_calls"][0]["raw"] == raw
    assert semantic["response"]["scenarioState"]["fields"]["service_channel"] == "agent_review"
