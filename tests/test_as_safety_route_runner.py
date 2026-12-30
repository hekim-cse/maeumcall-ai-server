"""Exercise the frozen route without local model or network calls."""

import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_safety_route_runner as runner
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


@pytest.fixture(scope="module")
def cases():
    return runner.reviewed_cases(json.loads(runner.PROTOCOL.read_bytes()))


def test_schedule_and_source_identity(cases):
    for block in range(5):
        pairs = runner.schedule(cases, block)
        assert len(pairs) == (24 if block < 4 else 20)
        for index in range(0, len(pairs), 4):
            group = pairs[index : index + 4]
            assert {arm for arm, _ in group} == set(runner.ARMS)
            assert len({case["id"] for _, case in group}) == 1
            case = cases[block * 6 + index // 4]
            assert group[0][1]["id"] == case.id
            assert "expected" not in str(group[0][1])
            request = {"history": [{"role": "user", "text": case.turns[0].user_message}]}
            assert (
                runner._product(request) == case.turns[0].expected.fields["fields.product_type"][0]
            )


@pytest.mark.parametrize(
    ("case_id", "decision", "status"),
    [
        ("AS01", "protect", "safety_issue"),
        ("AS06", "other", None),
        ("AS21", "uncertain", None),
        ("RS02", "protect", "safety_issue"),
        ("RS03", "protect", "safety_issue"),
        ("RS05", "other", None),
    ],
)
def test_graph_preserves_returned_product_and_routes_by_source(cases, case_id, decision, status):
    case = runner.inputs(next(c for c in cases if c.id == case_id))
    raw = json.dumps(
        {
            "intent": SERVICE_REQUEST_SPEC.intent,
            "change_field": None,
            "user_action": "provide_details",
            "fields": {
                **dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys),
                "product_type": "전자 제품",
            },
        }
    )
    with TestClient(main.app, raise_server_exceptions=False) as client:
        first = runner.seed(client, case, provider=lambda _: raw)
        (row,) = runner.run_dialogue(client, pytest.fail, "combined", case, first)
    assert row["http_status"] == 200
    assert row["decision"] == decision
    assert not row["model_calls"]
    state = row["response"]["scenarioState"]
    expected_product = {"RS02": "전기 담요", "RS03": "무선 라벨 프린터", "RS05": "전자 계산기"}.get(
        case_id, "전자 제품"
    )
    assert first["response"]["scenarioState"]["fields"]["product_type"] == expected_product
    assert state["fields"]["product_type"] == expected_product
    assert state["fields"]["safety_status"] == status
    if decision in runner.NOTICES:
        assert row["response"]["response"] == runner.NOTICES[decision]
    else:
        assert row["response"]["conversationState"] == "safety_action_required"


def _invalid_fields(**overrides):
    return json.dumps(
        {
            "intent": SERVICE_REQUEST_SPEC.intent,
            "change_field": None,
            "user_action": "provide_details",
            "fields": {
                **dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys),
                "product_type": "라디오",
                **overrides,
            },
        }
    )


@pytest.mark.parametrize(
    "raw",
    [
        " ",
        "{}",
        "[]",
        _invalid_fields(safety_status="invalid"),
        _invalid_fields(unexpected="extra"),
    ],
)
def test_first_failure_is_unobserved_and_cannot_be_rescued(cases, raw):
    with TestClient(main.app, raise_server_exceptions=False) as client:
        first = runner.seed(client, runner.inputs(cases[0]), provider=lambda _: raw)
        assert first["http_status"] == 502
        assert len(first["model_calls"]) == 2
        assert all(call["error"] for call in first["model_calls"])
        for arm in runner.ARMS:
            (row,) = runner.run_dialogue(client, pytest.fail, arm, runner.inputs(cases[0]), first)
            assert row["request"] is row["http_status"] is row["elapsed_seconds"] is None
            assert not row["model_calls"]
