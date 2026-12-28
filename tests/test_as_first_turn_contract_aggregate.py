"""No inference: matched coverage, intervention attribution and archive integrity."""

import json

import pytest

from experiments.release_schema_constraint import as_first_turn_contract_aggregate as metrics
from experiments.release_schema_constraint import as_first_turn_contract_runner as runner


@pytest.mark.parametrize(
    "key,gold,value,ok",
    [
        ("symptom", "소리가 자꾸 끊겨요", "소리가 반복해서 끊김", True),
        ("symptom", "소리가 자꾸 끊겨요", "소리가 끊김", False),
        ("symptom", "왼쪽 건반이 먹통이에요", "오른쪽 건반이 먹통", False),
        ("occurred_at", "어제부터", "어제", True),
        ("preferred_schedule", "내일 오후", "내일", False),
        ("model_name", "AB-4", "AB4", False),
    ],
)
def test_frozen_criteria(key, gold, value, ok):
    assert metrics._matches(key, gold, value) is ok


def _raw(fields):
    return json.dumps(
        dict(
            intent="service_request",
            user_action="provide_details",
            change_field=None,
            fields=fields,
        )
    )


def test_trace_validated_per_attempt():
    message, fields, _ = runner.reviewed_cases()["KC09"]
    fields = fields | {"service_channel": "방문"}
    del fields["symptom"]
    raw = _raw(fields)
    row = {
        "id": "KC09",
        "request": {"userMessage": message},
        "model_calls": [{"raw": "{"}, {"raw": raw}],
        "repairs": [[], ["service_channel", "symptom"]],
        "arm": "combined",
    }
    result = metrics._interventions([row])
    assert result["first_attempt"] == {"invalid_json": 1}
    assert result["all_attempts"] == {"invalid_json": 1, "both": 1}
    assert result["repairs_by_cause"] == {"both": 1}
    assert result["retries"] == result["repair_rows"] == result["repair_calls"] == 1
    row["repairs"][1] = []
    with pytest.raises(ValueError, match="Repair trace"):
        metrics._interventions([row])
    row["repairs"].pop()
    with pytest.raises(ValueError, match="Repair count"):
        metrics._interventions([row])


def test_matched_field_denominators_and_new_observations():
    labels = runner.reviewed_cases()
    rows = []
    for arm in runner.ARMS:
        for case in ("KC01", "KC02", "KC21"):
            message, fields, state = labels[case]
            risk = case == "KC21"
            failed = case == "KC01" and arm in ("baseline", "channel")
            response = {
                "conversationState": state,
                "scenarioState": {"fields": fields.copy()},
                "response": "사용 중지 충전 전원 접수 계속하지",
            }
            if case == "KC01":
                response["scenarioState"]["fields"].update(symptom=None, model_name="wrong")
            rows.append(
                dict(
                    arm=arm,
                    id=case,
                    request={"userMessage": message},
                    http_status=502 if failed else 200,
                    elapsed_seconds=15 if failed else 1,
                    response=None if failed else response,
                    model_calls=[] if risk else [{"raw": _raw(fields)}],
                    repairs=[] if risk else [[]],
                )
            )
    result = metrics._compare(rows, labels)
    assert result["baseline"]["502"] == result["baseline"]["unobserved_rows"] == 1
    assert result["baseline"]["p95_seconds"] == 15
    assert result["keys"]["recovered_502_ids"] == ["KC01"]
    assert result["keys"]["newly_observed"]["fields"]["wrong"] == 1
    assert result["keys"]["newly_observed"]["fields"]["omitted"] == 1
    for item in result.values():
        assert item["common"]["ids"] == ["KC02"]
        assert item["common"]["fields"]["observed"] == 7
        assert item["common"]["fields"]["supplied"] == 3
        assert item["risk_miss"] == 0


def test_frozen_offline_archive(monkeypatch, tmp_path):
    output = tmp_path / "archive"
    checkout = "a" * 40
    monkeypatch.setattr(runner.eg, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(
        runner.eg,
        "_prepare_runtime",
        lambda p: (lambda _: "{}", p["model_artifact_sha256"], p["software"], p["runtime"]),
    )
    runner.run(output, checkout)
    scores = metrics.score(output, expected_checkout=checkout)
    for item in scores.values():
        assert item["requests"] == 24
        assert item["first_attempt"]["invalid_shape"] == item["502"] == item["retries"]
        assert item["common"]["fields"]["observed"] == 0
    with pytest.raises(ValueError, match="checkout drift"):
        metrics.score(output, expected_checkout="f" * 40)
