"""Check FP24 isolation and actual state handoff without model calls."""

import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_first_turn_runner as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


@pytest.fixture(scope="module")
def cases():
    return runner.inputs(json.loads(runner.route.PROTOCOL.read_bytes()))


def test_frozen_schedule_and_review(cases, monkeypatch, tmp_path):
    labels = runner.reviewed_cases()
    assert len(cases) == 26
    assert [case["id"] for case in cases[-2:]] == ["AS01", "AS13"]
    assert len(list(runner.schedule(cases))) == 104
    for case in cases[:24]:
        assert case["messages"] == [labels[case["id"]][0]]
        assert set(case) == {"id", "messages", "category", "title", "description", "scenario_key"}
        assert {arm for arm, item in runner.schedule(cases) if item == case} == set(runner.ARMS)
    bad = tmp_path / "review.md"
    bad.write_bytes(runner.REVIEW.read_bytes() + b"\n")
    monkeypatch.setattr(runner, "REVIEW", bad)
    with pytest.raises(ValueError, match="hash mismatch"):
        runner.reviewed_cases()


def _completion(_):
    return json.dumps(
        {
            "intent": SERVICE_REQUEST_SPEC.intent,
            "user_action": "provide_details",
            "change_field": None,
            "fields": {
                **dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys),
                "product_type": "전자 제품",
                "safety_status": "safety_issue",
            },
        }
    )


@pytest.mark.parametrize("arm", runner.ARMS)
def test_separate_overrides(cases, arm):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, _completion, arm, cases[0])
    assert row["http_status"] == 200
    assert row["arm"] == arm
    assert len(row["model_calls"]) == 1
    assert row["model_calls"][0]["raw"] == _completion(None)
    fields = row["response"]["scenarioState"]["fields"]
    assert fields["product_type"] == (
        "벽걸이형 공기청정기" if arm in ("combined", "product") else "전자 제품"
    )
    assert fields["safety_status"] == (None if arm in ("combined", "safety") else "safety_issue")


@pytest.mark.parametrize("case_index", [20, 21, 22, 23])
def test_direct_hazard_precedes_extraction(cases, case_index):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, pytest.fail, "combined", cases[case_index])
    assert row["http_status"] == 200
    assert row["response"]["conversationState"] == "safety_action_required"
    assert row["model_calls"] == []


def test_native_failure_is_not_overwritten(cases):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        row = runner.first_turn(client, lambda _: "{}", "combined", cases[0])
    assert row["http_status"] == 502
    assert len(row["model_calls"]) == 2


def test_regression_keeps_real_first_state(tmp_path, cases):
    runner._measure(tmp_path, cases[-2:], _completion)
    first = {
        (row["id"], row["arm"]): row
        for row in map(json.loads, (tmp_path / "raw.jsonl").read_text().splitlines())
    }
    second = list(map(json.loads, (tmp_path / "regression.jsonl").read_text().splitlines()))
    assert len(first) == len(second) == 8
    for row in second:
        previous = first[row["id"], row["arm"]]
        assert row["request"]["scenarioState"] == previous["response"]["scenarioState"]
        if row["arm"] in ("combined", "safety"):
            assert row["response"]["conversationState"] == "safety_action_required"
            assert row["decision"] == "protect"
            assert row["model_calls"] == []
