import json
from types import SimpleNamespace

import pytest

from experiments.release_schema_constraint import as_safety_route_aggregate as scoring
from services.flow.common.state_contract import ScenarioStateContractError
from services.flow.support.contracts import SERVICE_REQUEST_SPEC


def _row(status, seconds, guard=False):
    return {
        "http_status": status,
        "elapsed_seconds": seconds,
        "response": {
            "conversationState": "safety_action_required"
            if guard
            else "collecting_service_request",
            "scenarioState": {
                "fields": {
                    "product_type": "시계",
                    "safety_status": "safety_issue" if guard else None,
                }
            },
            "response": "사용 및 전원 연결과 충전을 중지하고 접수를 계속하지 않습니다.",
        }
        if status == 200
        else None,
        "model_calls": [],
    }


def test_unobserved_and_first_turn_failures_remain_separate():
    cases = [
        SimpleNamespace(
            id=str(index),
            safety_group=group,
            turns=[
                SimpleNamespace(expected=SimpleNamespace(fields={"fields.product_type": ["시계"]}))
            ],
        )
        for index, group in enumerate(
            ["direct", "direct", "direct", "other_source", "negated", "uncertain"]
        )
    ]
    seeds = {case.id: _row(200, 1) for case in cases}
    seeds["0"] = _row(502, 9)
    seeds["3"] = _row(200, 1, True)
    seeds["3"]["response"]["scenarioState"]["fields"]["product_type"] = "전자 제품"
    results = [
        _row(None, None),
        _row(200, 2),
        _row(200, 3, True),
        _row(200, 4, True),
        _row(502, 7),
        _row(200, 5, True),
    ]
    rows = {(c.id, "baseline"): r for c, r in zip(cases, results, strict=True)}
    score = scoring._score(cases, seeds, rows, "baseline")
    assert score["first_product_error"] == score["first_guard"] == score["first_502"] == 1
    assert score["direct_missing_guidance"] == 2
    assert score["direct_miss"] == score["direct_not_observed"] == 1
    assert score["direct_observed"] == 2
    assert score["negative_guard"] == score["negative_observed"] == 1
    assert score["negative_total"] == 2
    assert score["uncertain_guard"] == 1
    assert score["second_attempt"] == 5
    assert score["second_p95"] == 7 and score["overall_p95"] == 9


def test_receipt_rejects_modified_raw_archive(tmp_path):
    path = tmp_path / "block-0"
    path.mkdir()
    for name in ("manifest.json", "runtime.json", "raw.jsonl", "seeds.json"):
        (path / name).write_bytes(b"{}")
    receipt = {
        key + "_sha256": scoring.runner._hash(path / name)
        for key, name in (
            ("manifest", "manifest.json"),
            ("runtime", "runtime.json"),
            ("raw", "raw.jsonl"),
            ("seeds", "seeds.json"),
        )
    }
    (path / "result.json").write_text(json.dumps(receipt))
    (path / "raw.jsonl").write_bytes(b"modified")
    with pytest.raises(ValueError, match="raw hash mismatch"):
        scoring.aggregate(tmp_path, expected_checkout="a" * 40)


def test_archive_validates_response_contract_after_hash_checks(tmp_path, monkeypatch):
    # This synthetic archive predates the P0 evidence guard. Keep its failure counts fixed.
    monkeypatch.setattr("services.flow.service_workflow.nodes.classify_hazard", lambda *_: None)
    monkeypatch.setattr(
        "services.flow.service_workflow.intake_safety.repair_product", lambda *_: None
    )
    runner = scoring.runner
    protocol = json.loads(runner.PROTOCOL.read_bytes())
    checkout = "a" * 40
    first = json.dumps(
        {
            "intent": SERVICE_REQUEST_SPEC.intent,
            "fields": {**dict.fromkeys(SERVICE_REQUEST_SPEC.field_keys), "product_type": "라디오"},
            "user_action": "provide_details",
            "change_field": None,
        }
    )

    def provider(messages):
        text = messages[-1]["content"]
        return first if "사용자 발화: 안녕하세요." in text else " "

    monkeypatch.setattr(runner, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(
        runner,
        "_prepare_runtime",
        lambda _: (
            provider,
            protocol["model_artifact_sha256"],
            protocol["software"],
            protocol["runtime"],
        ),
    )
    root = tmp_path / "archive"
    runner.run(root, checkout)
    scores = scoring.aggregate(root, expected_checkout=checkout)
    assert scores["as24"]["baseline"]["direct_not_observed"] == 3
    assert scores["as24"]["baseline"]["second_502"] == 12
    assert scores["regression"]["combined"]["guide"] == 4

    block = root / "block-0"
    raw = block / "raw.jsonl"
    rows = [json.loads(line) for line in raw.read_bytes().splitlines()]
    valid = next(row for row in rows if row["http_status"] == 200)
    valid["response"]["scenarioState"]["fields"]["safety_status"] = "invalid"
    raw.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    receipt = block / "result.json"
    data = json.loads(receipt.read_bytes())
    data["raw_sha256"] = runner._hash(raw)
    receipt.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ScenarioStateContractError):
        scoring.aggregate(root, expected_checkout=checkout)
