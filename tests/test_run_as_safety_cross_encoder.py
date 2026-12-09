import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import run_as_safety_cross_encoder as runner


def _probes():
    return [
        SimpleNamespace(
            case={"id": f"ES{index + 1:02}"},
            candidate_ids=(pid,),
            positive="P1",
            negative="P2",
            negative_kind="truncated",
        )
        for index in range(8)
        for pid in ("P1", "P2")
    ]


def _pair(probe):
    return {"query": probe.case["id"], "document": probe.candidate_ids[0]}


def _install(monkeypatch, infer):
    probes = _probes()
    monkeypatch.setattr(runner, "items_for", lambda *_: probes)
    monkeypatch.setattr(runner, "_history", lambda *_: {"historical": "comparison"})
    monkeypatch.setattr(runner, "_pair", _pair)
    monkeypatch.setattr(runner, "_verify_model", lambda *_: {})
    protocol = {
        "order": [runner._ident(p) for p in probes],
        "inputs_sha256": {runner._ident(p): runner._digest(_pair(p)) for p in probes},
    }
    monkeypatch.setattr(runner, "committed_protocol", lambda *_: (protocol, "proto"))
    monkeypatch.setattr(runner, "_load", lambda *_: infer)
    return probes


def test_replay_all_16_without_model(tmp_path, monkeypatch):
    infer = Mock(side_effect=lambda pair: (0.1 if pair["document"] == "P1" else -1.0, 32))
    _install(monkeypatch, infer)
    evidence = tmp_path / "evidence"
    result = runner.run(evidence, None, None, None, tmp_path / "model")
    assert infer.call_count == 16
    assert result["complete"]
    assert result["cross_encoder"]["accuracy"] == 1
    assert result["cross_encoder"]["ranking"]["correct"] == 8
    assert result["cross_encoder"]["latency"]["measurement"] == "local_CPU_tokenization_and_forward"
    assert len(list(evidence.iterdir())) == 17
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in evidence.iterdir())
    monkeypatch.setattr(runner, "_load", Mock(side_effect=AssertionError("model called in replay")))
    assert runner.replay(evidence, None, None, None) == result


@pytest.mark.parametrize("failure", [(float("nan"), 1), (1.0, 8193), (1.0, 0), (True, 1)])
def test_record_invalid_then_stop(tmp_path, monkeypatch, failure):
    infer = Mock(side_effect=[(1.0, 3), failure])
    _install(monkeypatch, infer)
    evidence = tmp_path / "evidence"
    result = runner.run(evidence, None, None, None, tmp_path / "model")
    assert infer.call_count == 2
    assert not result["complete"]
    assert result["cross_encoder"] is None
    assert result["historical_comparators"] is None
    assert result["rows"][-1]["error"] == "inference_failure"
    assert runner.replay(evidence, None, None, None) == result


def test_tampered_evidence_fails_replay(tmp_path, monkeypatch):
    _install(monkeypatch, lambda _: (1.0, 1))
    evidence = tmp_path / "evidence"
    runner.run(evidence, None, None, None, tmp_path / "model")
    target = evidence / "ES01-P1.json"
    target.write_text("{}")
    with pytest.raises(ValueError, match="pinned evidence differs"):
        runner.replay(evidence, None, None, None)


def test_changed_result_fails_replay(tmp_path, monkeypatch):
    _install(monkeypatch, lambda _: (1.0, 1))
    evidence = tmp_path / "evidence"
    runner.run(evidence, None, None, None, tmp_path / "model")
    target = evidence / "result.json"
    data = json.loads(target.read_text())
    data["cross_encoder"]["accuracy"] = 1.0
    target.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="replay differs"):
        runner.replay(evidence, None, None, None)


def test_model_assets_exact_and_no_unexpected_files(tmp_path, monkeypatch):
    asset = tmp_path / "weights.safetensors"
    asset.write_bytes(b"weights")
    digest = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(runner, "MODEL_FILES", {asset.name: digest})
    assert set(runner._verify_model(tmp_path)) == {asset.name}
    extra = tmp_path / "remote_code.py"
    extra.write_text("x")
    with pytest.raises(ValueError, match="inventory"):
        runner._verify_model(tmp_path)
    extra.unlink()
    asset.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="asset"):
        runner._verify_model(tmp_path)


def test_history_checks_identity_while_recomputing_metrics(monkeypatch):
    probes = _probes()
    monkeypatch.setattr(runner, "_pair", _pair)
    monkeypatch.setattr(runner.prior, "sha", lambda _: runner.REFERENCE_PROTOCOL_SHA)
    monkeypatch.setattr(runner.historic, "_payload", lambda p, arm: {**_pair(p), "arm": arm})
    rows = [
        {
            "id": p.case["id"],
            "candidate_id": p.candidate_ids[0],
            "arm": arm,
            "is_positive": runner._is_positive(p),
            "request_sha256": runner._digest(runner.historic._payload(p, arm)),
            "contract_valid": p.candidate_ids[0] == "P1",
            "label": "exact" if p.candidate_ids[0] == "P1" else None,
            "latency_ms": 1.0,
        }
        for p in probes
        for arm in runner.historic.ARMS
    ]
    history = {
        "protocol_sha256": runner.REFERENCE_PROTOCOL_SHA,
        "complete": True,
        "matched_complete_cases": 8,
        "attempted_generation_calls": 64,
        "models": {
            model: {
                "model_sha256": digest,
                "protocol_sha256": runner.REFERENCE_PROTOCOL_SHA,
                "summary": {"complete": True},
                "rows": rows,
            }
            for model, digest in runner.historic.MODEL_SHA.items()
        },
    }
    monkeypatch.setattr(runner.v1, "_pinned_json", lambda *_: history)
    result = runner._history(probes)
    assert result["kanana"]["constrained"]["accuracy"] == 0.5
    assert result["kanana"]["constrained"]["invalid_negative"] == 8
    rows[0]["request_sha256"] = "not_same_input"
    with pytest.raises(ValueError, match="candidate or request differs"):
        runner._history(probes)
