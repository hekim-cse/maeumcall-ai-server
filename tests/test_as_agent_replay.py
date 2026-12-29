"""KC24 archive regression tests using only synthetic responses."""

import hashlib
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_agent_replay as replay
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def test_archive_pins(tmp_path, monkeypatch):
    receipt = tmp_path / "result.json"
    receipt.write_text(json.dumps({"raw_sha256": "wrong"}))
    with pytest.raises(ValueError, match="receipt"):
        replay._read(tmp_path)
    monkeypatch.setattr(replay, "RECEIPT", hashlib.sha256(receipt.read_bytes()).hexdigest())
    (tmp_path / "raw.jsonl").write_text("{}")
    with pytest.raises(ValueError, match="raw drift"):
        replay._read(tmp_path)


@pytest.mark.parametrize("case_id,channel", [("KC15", None), ("KC16", "agent_review")])
@pytest.mark.parametrize("blank", [None, "   "])
def test_kc_empty_delta_replay(case_id, channel, blank):
    kc = replay.kc
    case = next(
        c for c in kc.inputs(json.loads(kc.eg.route.PROTOCOL.read_bytes())) if c["id"] == case_id
    )
    raw = json.dumps(
        {
            "intent": SPEC.intent,
            "fields": dict.fromkeys(SPEC.field_keys, blank),
            "user_action": "provide_details",
            "change_field": None,
        }
    )
    with closing(TestClient(main.app)) as client:
        archived = kc.first_turn(client, lambda _: raw, "combined", case)
        result = replay._replay_case(client, case, archived)
    assert result["baseline"]["status"] == 502
    assert result["baseline"]["attempts"] == 2
    assert result["baseline"]["mismatches"] is None
    combined = result["combined"]
    assert combined["transition"] and combined["action_match"]
    assert combined["attempts"] == 1 and combined["channel"] == channel
    assert combined["mismatches"] == []


def test_forbid_reuse_for_different_prompt(monkeypatch):
    archived = {
        "http_status": 502,
        "request": {},
        "model_calls": [{"raw": "{}", "error": "missing"}] * 2,
    }

    def reference(client, provider, arm, case):
        provider([{"content": "input"}])
        provider([{"content": "missing"}])
        return archived

    def changed(client, provider, arm, case):
        provider([{"content": "input"}])
        provider([{"content": "different"}])
        return archived

    monkeypatch.setattr(replay.kc, "first_turn", reference)
    monkeypatch.setattr(replay.aq, "first_turn", changed)
    with pytest.raises(ValueError, match="Changed prompt"):
        replay._replay_case(None, {"id": "KC15"}, archived)


def test_reject_shared_prompt_drift(tmp_path, monkeypatch):
    # Real post-integration sources must not impersonate the KC24 checkout.
    with pytest.raises(ValueError, match="source drift"):
        replay._verify_sources(replay.kc.eg.ROOT)
    (tmp_path / "prompt").write_bytes(b"original")
    monkeypatch.setattr(replay, "_SOURCES", ("prompt",))
    monkeypatch.setattr(replay, "_SOURCE_HASH", hashlib.sha256(b"original").hexdigest())
    replay._verify_sources(tmp_path)
    (tmp_path / "prompt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="source drift"):
        replay._verify_sources(tmp_path)
