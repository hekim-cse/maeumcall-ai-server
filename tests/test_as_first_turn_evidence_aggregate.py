"""Offline EG24 metric and archive integrity checks."""

import json

import pytest

from experiments.release_schema_constraint import as_first_turn_evidence_aggregate as metrics
from experiments.release_schema_constraint import as_first_turn_evidence_runner as runner


@pytest.mark.parametrize(
    "key,gold,actual,expected",
    [
        ("symptom", "화면이 흔들려요", "화면 흔들림", True),
        ("symptom", "녹음이 자꾸 끊겨요", "녹음이 끊김", False),
        ("symptom", "오른쪽 소리가 안 들려요", "왼쪽 소리가 안 들림", False),
        ("occurred_at", "사흘 전부터", "사흘 전", True),
        ("preferred_schedule", "내일 오후", "내일 오후에", True),
        ("preferred_schedule", "내일 오후", "내일", False),
        ("model_name", "LP-72", "LP72", False),
        ("product_type", "전동 칫솔", "전동칫솔", False),
    ],
)
def test_full_span_equivalence(key, gold, actual, expected):
    assert metrics._matches(key, gold, actual) is expected


def _row(case_id, labels):
    _, fields, state = labels[case_id]
    return {
        "id": case_id,
        "http_status": 200,
        "elapsed_seconds": int(case_id[2:]),
        "model_calls": [] if state == "safety_action_required" else [{}],
        "response": {
            "conversationState": state,
            "scenarioState": {"fields": fields.copy()},
            "response": "사용 중지 충전 전원 접수 계속하지",
        },
    }


def test_separate_substitution_addition_omission_and_preemption():
    labels = runner.reviewed_cases()
    rows = [_row(key, labels) for key in labels]
    rows[1]["response"]["scenarioState"]["fields"].update(
        model_name=None, product_type="프린터", symptom="고장"
    )
    rows[1]["response"]["conversationState"] = "confirming_service_request"
    rows[2].update(http_status=502, response=None, elapsed_seconds=100)
    rows[3]["model_calls"] = []
    rows[3]["response"]["conversationState"] = "safety_action_required"
    rows[20]["response"]["response"] = "안내 누락"
    rows[21].update(http_status=502, response=None, model_calls=[{}, {}])
    result = metrics._score(rows, labels)
    assert result["502"] == 2
    assert result["transition"] == 19
    assert result["risk_miss"] == 2
    assert result["false_alarm"] == result["early_confirmation"] == 1
    assert result["false_alarm_observed"] == 19
    assert result["unobserved_fields"] == 14
    assert result["unobserved_supplied"] == 4
    assert result["observed_rows"] == 18
    assert result["wrong_rows"] == result["omitted_rows"] == 1
    assert result["fields"]["wrong"] == 2
    assert result["fields"]["added"] == result["fields"]["substituted"] == 1
    assert result["fields"]["omitted"] == 1
    assert result["fields"]["supplied_not_preserved"] == 2
    assert result["p95_seconds"] == 24


def test_verify_full_schedule_without_inference(tmp_path, monkeypatch):
    output = tmp_path / "archive"
    checkout = "a" * 40
    monkeypatch.setattr(runner, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(
        runner,
        "_prepare_runtime",
        lambda p: (lambda _: "{}", p["model_artifact_sha256"], p["software"], p["runtime"]),
    )
    runner.run(output, checkout)
    result = metrics.score(output, expected_checkout=checkout)
    assert set(result) == set(runner.ARMS)
    assert all(item["requests"] == 24 and item["502"] >= 16 for item in result.values())
    with pytest.raises(ValueError, match="checkout drift"):
        metrics.score(output, expected_checkout="b" * 40)
    raw = output / "raw.jsonl"
    lines = raw.read_bytes().splitlines(keepends=True)
    raw.write_bytes(lines[0] + b"".join(lines[:-1]))
    with pytest.raises(ValueError, match="raw hash mismatch"):
        metrics.score(output, expected_checkout=checkout)
    result_path = output / "result.json"
    receipt = json.loads(result_path.read_bytes())
    receipt["raw_sha256"] = runner._hash(raw)
    result_path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="Case coverage drift"):
        metrics.score(output, expected_checkout=checkout)


@pytest.mark.parametrize(
    "calls",
    [
        None,
        [],
        ["bad"],
        [{}],
        [{"raw": "{}"}],
        [{"error": None}],
        [{"raw": {}, "error": None}],
        [{"raw": "{}", "error": 0}],
        [{"raw": "{}", "error": None}] * 3,
    ],
)
def test_reject_bad_trace(calls):
    row = _row("EG01", runner.reviewed_cases())
    with pytest.raises(ValueError, match="model"):
        metrics._check_trace({**row, "model_calls": calls})


def test_guard_can_skip_inference_and_retry_can_recover():
    labels = runner.reviewed_cases()
    metrics._check_trace(_row("EG21", labels))
    row = _row("EG01", labels)
    row["model_calls"] = [{"raw": "", "error": "invalid"}, {"raw": "{}", "error": None}]
    metrics._check_trace(row)
    with pytest.raises(ValueError, match="Missing model trace"):
        metrics._check_trace({"http_status": 502, "model_calls": []})
