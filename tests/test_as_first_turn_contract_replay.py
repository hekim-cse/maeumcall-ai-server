"""Replay integrity checks using fixtures only."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_first_turn_contract_replay as replay


def test_pinned_receipt_and_raw(tmp_path, monkeypatch):
    receipt = tmp_path / "result.json"
    receipt.write_bytes(b"{}")
    with pytest.raises(ValueError, match="receipt"):
        replay._read(tmp_path)
    raw = tmp_path / "raw.jsonl"
    raw.write_bytes(b"")
    receipt.write_text(json.dumps({"raw_sha256": "wrong"}))
    monkeypatch.setattr(replay, "RECEIPT", hashlib.sha256(receipt.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="raw drift"):
        replay._read(tmp_path)


def test_replay_isolates_repairs():
    eg = replay.eg
    case = next(
        c for c in eg.inputs(json.loads(eg.route.PROTOCOL.read_bytes())) if c["id"] == "EG04"
    )
    raw = json.dumps(
        {
            "intent": "service_request",
            "user_action": "provide_details",
            "change_field": None,
            "fields": {"model_name": "BT-9"},
        }
    )
    with TestClient(main.app) as client:
        archived = eg.first_turn(client, lambda _: raw, "combined", case)
        rows = replay._replay_case(client, case, archived)
    assert [r["status"] for r in rows.values()] == [502, 200, 502, 200]
    assert [r["attempts"] for r in rows.values()] == [2, 1, 2, 1]
    assert rows["combined"]["transition"] and not rows["combined"]["mismatches"]


def test_changed_retry_cannot_consume_archive(monkeypatch):
    archived = {
        "http_status": 502,
        "request": {},
        "model_calls": [{"raw": "{}", "error": "missing"}] * 2,
    }

    def run(client, provider, arm, case):
        provider([{"content": "input"}])
        provider([{"content": "missing" if arm == "baseline" else "different"}])
        return archived

    monkeypatch.setattr(replay.kc, "first_turn", run)
    with pytest.raises(ValueError, match="Changed prompt"):
        replay._replay_case(None, {"id": "EG04"}, archived)
