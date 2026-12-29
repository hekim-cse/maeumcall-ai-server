"""LF24 denominator, stage attribution and archive integrity checks."""

import hashlib
import json

import pytest

from experiments.release_schema_constraint import as_field_loss_aggregate as metrics
from experiments.release_schema_constraint import as_field_loss_runner as runner
from experiments.release_schema_constraint import as_first_turn_evidence_runner as eg


def _rows(labels, arm):
    for case, (_, fields, state) in labels.items():
        risk = state == "safety_action_required"
        yield {
            "id": case,
            "arm": arm,
            "http_status": 200,
            "elapsed_seconds": int(case[2:]),
            "model_calls": [] if risk else [{"raw": json.dumps({"fields": fields})}],
            "action": None if risk else "provide_details",
            "empty_repaired": False,
            "response": {
                "conversationState": state,
                "scenarioState": {"fields": fields.copy()},
                "response": "사용 중지 충전 전원 접수 계속하지",
            },
        }


def test_factorial_common_rows_and_first_prediction():
    labels = runner.reviewed_cases()
    rows = []
    for arm in runner.ARMS:
        group = list(_rows(labels, arm))
        group[0]["response"]["scenarioState"]["fields"]["product_type"] = None
        group[5]["response"]["scenarioState"]["fields"]["product_type"] = "출장"
        group[5]["response"]["conversationState"] = "confirming_service_request"
        raw = labels["LF07"][1].copy()
        raw.update(symptom=None, occurred_at="내일")
        group[6]["model_calls"][0]["raw"] = json.dumps({"fields": raw})
        group[7]["model_calls"][0]["raw"] = "malformed"
        group[8]["model_calls"][0]["raw"] = '{"fields": {}}'
        group[20]["response"]["response"] = "안내 누락"
        if arm == "baseline":
            group[1].update(http_status=502, action=None, response=None)
        rows.extend(group)
    assert len(rows) == 192
    result = metrics._compare(rows, labels, runner.reviewed_actions())
    for arm, item in result.items():
        failure = int(arm == "baseline")
        assert item["502"] == failure
        assert item["transition"] == 22 - failure
        assert item["p95_seconds"] == 23
        assert item["risk_miss"] == item["early_confirmation"] == 1
        assert item["common"]["observed_rows"] == 19
        assert item["fields"]["observed"] == 140 - 7 * failure
        assert item["fields"]["supplied"] == 113 - 7 * failure
        assert item["fields"]["wrong"] == item["fields"]["omitted"] == 1
        paired = item["paired"]
        assert paired["observed"] == 126 - 7 * failure
        assert paired["unparseable_ids"] == ["LF08"]
        assert len(paired["errors"]["absent_key"]) == 7
        assert paired["errors"]["raw_wrong"] == [["LF07", "occurred_at"]]
        assert paired["errors"]["raw_omitted"] == [["LF07", "symptom"]]
        assert len(paired["errors"]["corrected"]) == 2
        assert len(paired["errors"]["regressed"]) == 2


def test_offline_archive_rejects_truncation(tmp_path, monkeypatch):
    output = tmp_path / "lf"
    checkout = "a" * 40
    monkeypatch.setattr(eg, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(
        eg,
        "_prepare_runtime",
        lambda p: (lambda _: "{}", p["model_artifact_sha256"], p["software"], p["runtime"]),
    )
    runner.run(output, checkout)
    results = metrics.score(output, expected_checkout=checkout)
    assert len(results) == 8
    assert all(item["common"]["observed_rows"] == 0 for item in results.values())
    raw = output / "raw.jsonl"
    raw.write_bytes(b"".join(raw.read_bytes().splitlines(keepends=True)[:-1]))
    path = output / "result.json"
    receipt = json.loads(path.read_text())
    receipt.update(raw_sha256=hashlib.sha256(raw.read_bytes()).hexdigest(), requests=191)
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="Request count drift"):
        metrics.score(output, expected_checkout=checkout)
