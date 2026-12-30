"""Test LF24 replay using synthetic responses only."""

import hashlib
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_field_loss_replay as replay
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def test_reject_archive_drift(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="prompt source drift"):
        replay._read(tmp_path)
    # Isolate archive checks from the frozen pre-integration source check.
    monkeypatch.setattr(replay, "_SOURCES", ())
    monkeypatch.setattr(replay, "_SOURCE_HASH", hashlib.sha256(b"").hexdigest())
    receipt = tmp_path / "result.json"
    receipt.write_text(json.dumps({"raw_sha256": "wrong"}))
    with pytest.raises(ValueError, match="receipt"):
        replay._read(tmp_path)
    monkeypatch.setattr(replay, "RECEIPT", hashlib.sha256(receipt.read_bytes()).hexdigest())
    (tmp_path / "raw.jsonl").write_text("{}")
    with pytest.raises(ValueError, match="raw drift"):
        replay._read(tmp_path)
    monkeypatch.setattr(replay, "_SOURCE_HASH", "changed")
    with pytest.raises(ValueError, match="prompt source drift"):
        replay._read(tmp_path)


@pytest.mark.parametrize(
    "case_id,missing,fix",
    [
        ("AQ17", ["product_type"], "A"),
        ("AQ18", ["symptom", "occurred_at"], "B"),
        ("AQ19", ["safety_status"], "C"),
    ],
)
def test_replay_single_interventions(case_id, missing, fix):
    aq = replay.aq
    case = next(
        c for c in aq.inputs(json.loads(aq.eg.route.PROTOCOL.read_bytes())) if c["id"] == case_id
    )
    _, fields, _ = aq.reviewed_cases()[case_id]
    raw = json.dumps(
        {
            "intent": SPEC.intent,
            "fields": {**fields, "product_type": None, **dict.fromkeys(missing)},
            "user_action": "provide_details",
            "change_field": None,
        }
    )
    with closing(TestClient(main.app)) as client:
        archived = aq.first_turn(client, lambda _: raw, "combined", case)
        result = replay._replay_case(client, case, archived)
        with pytest.raises(ValueError, match="response drift"):
            replay._replay_case(client, case, {**archived, "response": {}})
    assert set(result) == set(replay.lf.ARMS)
    assert result["baseline"]["mismatches"] == missing
    for arm in (fix, "ABC"):
        assert result[arm] == {
            "status": 200,
            "transition": True,
            "action_match": True,
            "mismatches": [],
        }


def test_forbid_reuse_for_different_prompt(monkeypatch):
    archived = {"http_status": 200, "model_calls": [{"raw": "{}"}]}

    def reference(client, provider, arm, case):
        provider([{"content": "input"}])
        return archived

    def changed(client, provider, arm, case):
        provider([{"content": "different"}])
        return archived

    monkeypatch.setattr(replay.aq, "first_turn", reference)
    monkeypatch.setattr(replay.lf, "first_turn", changed)
    with pytest.raises(ValueError, match="Changed prompt"):
        replay._replay_case(None, {"id": "AQ17"}, archived)
