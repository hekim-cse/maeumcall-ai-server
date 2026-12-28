"""KC24 HTTP boundary and retry isolation, without inference."""

import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_first_turn_contract_runner as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


@pytest.fixture(scope="module")
def cases():
    return runner.inputs(json.loads(runner.eg.route.PROTOCOL.read_bytes()))


def test_balance_and_freeze(cases, monkeypatch, tmp_path):
    labels = runner.reviewed_cases()
    assert len(labels) == len(cases) == 24
    plan = list(runner.schedule(cases))
    for offset in range(4):
        assert Counter(a for a, _ in plan[offset::4]) == dict.fromkeys(runner.ARMS, 6)
    for case in cases:
        assert set(case) == {"category", "title", "description", "scenario_key", "id", "messages"}
        assert case["messages"] == [labels[case["id"]][0]]
    path = tmp_path / "changed.md"
    path.write_bytes(runner.REVIEW.read_bytes() + b" ")
    monkeypatch.setattr(runner, "REVIEW", path)
    with pytest.raises(ValueError, match="hash mismatch"):
        runner.reviewed_cases()


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize(
    "missing,local", [(True, False), (False, True), (True, True), (False, False)]
)
def test_native_retry_and_repair_trace(cases, arm, missing, local):
    fields = dict.fromkeys(SPEC.field_keys) | {
        "product_type": "냉장고",
        "service_channel": "방문" if local else None,
    }
    if missing:
        del fields["occurred_at"]
    raw = json.dumps(
        {
            "fields": fields,
            "intent": SPEC.intent,
            "user_action": "provide_details",
            "change_field": None,
        }
    )
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, lambda _: raw, arm, cases[8])
    enabled = arm in ("keys", "combined")
    check = arm in ("channel", "combined")
    success = (not missing or enabled) and (not local or check)
    assert row["http_status"] == (200 if success else 502)
    changed = (["occurred_at"] if missing and enabled else []) + (
        ["service_channel"] if local and check else []
    )
    assert row["repairs"] == [changed] * (1 if success else 2)
    assert all(call["raw"] == raw for call in row["model_calls"])
    if success:
        result = row["response"]["scenarioState"]["fields"]
        assert result["service_channel"] is result["preferred_schedule"] is None


def test_invalid_json_is_not_repaired(cases):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, lambda _: "{", "combined", cases[0])
    assert row["http_status"] == 502
    assert row["repairs"] == [[], []]
