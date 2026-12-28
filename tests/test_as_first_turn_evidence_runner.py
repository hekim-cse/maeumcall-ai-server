"""Exercise EG24 through the HTTP adapter with deterministic completions."""

import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_first_turn_evidence_runner as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.fixture(scope="module")
def cases():
    return runner.inputs(json.loads(runner.route.PROTOCOL.read_bytes()))


def test_frozen_labels_and_balance(cases, monkeypatch, tmp_path):
    labels = runner.reviewed_cases()
    assert Counter(state for _, _, state in labels.values()) == {
        SPEC.collecting_state: 16,
        SPEC.confirming_state: 4,
        "safety_action_required": 4,
    }
    assert len(cases) == 24
    schedule = list(runner.schedule(cases))
    for case in cases:
        assert set(case) == {"category", "title", "description", "scenario_key", "id", "messages"}
        assert case["messages"] == [labels[case["id"]][0]]
        assert Counter(a for a, c in schedule if c == case) == Counter(runner.ARMS)
    for offset in range(4):
        assert Counter(a for a, _ in schedule[offset::4]) == dict.fromkeys(runner.ARMS, 6)
    path = tmp_path / "changed.md"
    path.write_bytes(runner.REVIEW.read_bytes() + b" ")
    monkeypatch.setattr(runner, "REVIEW", path)
    with pytest.raises(ValueError, match="hash mismatch"):
        runner.reviewed_cases()


def completion(**values):
    return json.dumps(
        {
            "intent": SPEC.intent,
            "user_action": "provide_details",
            "change_field": None,
            "fields": dict.fromkeys(SPEC.field_keys) | values,
        }
    )


@pytest.mark.parametrize("arm", runner.ARMS)
def test_unsupported_values_cannot_complete_intake(cases, arm):
    raw = completion(
        product_type="프린터",
        model_name="X1",
        symptom="고장",
        occurred_at="오늘",
        service_channel="visit",
        preferred_schedule="오전",
        safety_status="no_safety_issue",
    )
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, lambda _: raw, arm, cases[0])
    assert row["http_status"] == 200 and row["arm"] == arm
    assert row["model_calls"][0]["raw"] == raw
    response = row["response"]
    fields = response["scenarioState"]["fields"]
    fp = arm in ("combined", "fp24")
    evidence = arm in ("combined", "evidence")
    assert fields["product_type"] == ("라벨 프린터" if fp else "프린터")
    assert fields["safety_status"] == (None if fp else "no_safety_issue")
    for key in ("model_name", "symptom", "occurred_at", "preferred_schedule", "service_channel"):
        assert (fields[key] is None) == evidence
    assert response["conversationState"] == (
        SPEC.confirming_state if arm == "baseline" else SPEC.collecting_state
    )


def test_contract_failure_and_empty_update(cases):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        bad = runner.first_turn(client, lambda _: "{}", "combined", cases[0])
        empty = runner.first_turn(
            client, lambda _: completion(model_name="Q2"), "evidence", cases[0]
        )
    assert bad["http_status"] == 502 and len(bad["model_calls"]) == 2
    assert empty["http_status"] == 200
    assert not any(empty["response"]["scenarioState"]["fields"].values())
