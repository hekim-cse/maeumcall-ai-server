"""Synthetic responses only. Never depend on the private LF archive."""

import hashlib
import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import as_recovery_replay as replay
from services.flow.support.contracts import SERVICE_REQUEST_SPEC as SPEC


def test_archive_and_prompt_source_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "_SOURCE_HASH", "changed")
    with pytest.raises(ValueError, match="prompt source drift"):
        replay._read(tmp_path)
    monkeypatch.setattr(replay, "_SOURCES", ())
    monkeypatch.setattr(replay, "_SOURCE_HASH", hashlib.sha256(b"").hexdigest())
    (tmp_path / "result.json").write_text("{}")
    with pytest.raises(ValueError, match="receipt"):
        replay._read(tmp_path)


@pytest.mark.parametrize("key", replay.IDS)
def test_replay_preserves_reference_and_allows_shorter_retry(key):
    lf = replay.lf
    case = next(
        c for c in lf.inputs(json.loads(lf.eg.route.PROTOCOL.read_bytes())) if c["id"] == key
    )
    _, fields, _ = lf.reviewed_cases()[key]
    if key == "LF05":
        fields["safety_status"] = "safety_issue"
    if key == "LF06":
        fields = dict.fromkeys(SPEC.field_keys)
    raw = json.dumps(
        dict(intent=SPEC.intent, fields=fields, user_action="provide_details", change_field=None)
    )
    with closing(TestClient(main.app)) as client:
        archived = lf.first_turn(client, lambda _: raw, "ABC", case)
        result = replay._replay_case(client, case, archived)
        with pytest.raises(ValueError, match="response drift"):
            replay._replay_case(client, case, {**archived, "response": {}})
    assert set(result) == set(replay.lr.ARMS)
    fix = {"LF05": "A", "LF06": "B"}.get(key, "C")
    for arm, row in result.items():
        if fix in arm:
            assert row == dict(
                status=200, attempts=1, transition=True, action_match=True, mismatches=[]
            )
        elif key == "LF06":
            assert row["status"] == 502 and row["attempts"] == 2
            assert row["mismatches"] is None
        else:
            assert row["mismatches"] == ["safety_status" if key == "LF05" else "service_channel"]


def test_reject_retry_prompt_drift(monkeypatch):
    archived = {"http_status": 502, "model_calls": [{"raw": "{}"}, {"raw": "{}"}]}

    def reference(client, provider, arm, case):
        provider([{"content": "input"}])
        provider([{"content": "retry"}])
        return archived

    def changed(client, provider, arm, case):
        provider([{"content": "input"}])
        provider([{"content": "different retry"}])
        return archived

    monkeypatch.setattr(replay.lf, "first_turn", reference)
    monkeypatch.setattr(replay.lr, "first_turn", changed)
    with pytest.raises(ValueError, match="prompt drift"):
        replay._replay_case(None, {"id": "LF06"}, archived)
