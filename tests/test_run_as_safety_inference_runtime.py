import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import run_as_safety_inference_runtime as runner

SCHEMA = {
    "type": "object",
    "properties": {"label": {"enum": ["exact", "not_exact"]}},
    "required": ["label"],
    "additionalProperties": False,
}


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


def _view(probe):
    return {
        "schema": SCHEMA,
        "messages": [
            {"role": "system", "content": "판별하세요."},
            {"role": "user", "content": probe.case["id"] + probe.candidate_ids[0]},
        ],
    }


def _protocol(probes):
    return {
        "template_requests_sha256": {
            runner._template_ident(p): runner._digest({"messages": _view(p)["messages"]})
            for p in probes
        },
        "requests_sha256": {
            runner._ident(p, arm): runner._digest(runner._payload(p, arm))
            for p, arm in runner._calls(probes, "kanana")
        },
        "order": {
            name: [runner._ident(p, arm) for p, arm in runner._calls(probes, name)]
            for name in runner.MODEL_SHA
        },
    }


def _install(monkeypatch):
    probes = _probes()
    monkeypatch.setattr(runner, "items_for", lambda *_: probes)
    monkeypatch.setattr(runner.collapse, "_view", _view)
    monkeypatch.setattr(runner, "committed_protocol", lambda *_: (_protocol(probes), "proto"))
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(runner.v2, "wait_ready", Mock())
    monkeypatch.setattr(runner.prior, "model_identity", lambda _: "identity")
    state = {"container_id": "id", "started_at": "1", "restart_count": 0}
    monkeypatch.setattr(runner, "_attest", lambda *_: ("identity", state.copy()))
    monkeypatch.setattr(runner.v2, "runtime_check", lambda *_: state.copy())

    def restart(*_):
        state["started_at"] = str(int(state["started_at"]) + 1)
        return state.copy()

    restart_mock = Mock(side_effect=restart)
    monkeypatch.setattr(runner.v2, "restart", restart_mock)
    return probes, restart_mock


def _response(body, status=200, error=None):
    return {
        "status": status,
        "body": json.dumps(body, ensure_ascii=False) if error is None else None,
        "transport_error": error,
        "latency_ms": 2.0,
    }


def _http(route, payload):
    if route == "/props":
        return _response({"model_path": runner.MODEL_ALIAS, "chat_template": "template"})
    if route == "/apply-template":
        prompt = "".join(f"{m['role']}\n{m['content']}\n" for m in payload["messages"])
        return _response({"prompt": prompt})
    user = payload["messages"][1]["content"]
    label = "exact" if user.endswith("P1") else "not_exact"
    return _response(
        {
            "choices": [
                {"message": {"content": json.dumps({"label": label})}, "finish_reason": "stop"}
            ]
        }
    )


@pytest.mark.parametrize("model_name", ["kanana", "qwen"])
def test_run_replay_and_template_metadata(tmp_path, monkeypatch, model_name):
    _, restart = _install(monkeypatch)
    call = Mock(side_effect=_http)
    monkeypatch.setattr(runner, "_http", call)
    directory = tmp_path / f"{model_name}-evidence"
    result = runner.run(directory, None, None, None, model_name, tmp_path / "model", "container")
    assert call.call_count == 49
    assert restart.call_count == 7
    assert result["summary"]["complete"]
    assert result["summary"]["complete_cases"] == 8
    for metrics in result["summary"]["arms"].values():
        assert metrics["balanced_candidate_accuracy"] == 1
        assert metrics["complete_control_correct"] == 8
    assert len(result["template_audits"]) == 16
    assert all(r["audit"]["messages_exactly_once"] for r in result["template_audits"])
    assert result == runner.replay(directory, None, None, None, model_name)
    assert "content" not in result["template_audits"][0]["audit"]


def test_http_and_invalid_outputs_are_counted_wrong_not_retried(tmp_path, monkeypatch):
    _install(monkeypatch)

    def altered(route, payload):
        if route == "/v1/chat/completions":
            if "response_format" in payload:
                return _response({"message": "rejected"}, status=400)
            return _response(
                {"choices": [{"message": {"content": "not JSON"}, "finish_reason": "stop"}]}
            )
        return _http(route, payload)

    call = Mock(side_effect=altered)
    monkeypatch.setattr(runner, "_http", call)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, None, "kanana", tmp_path / "model", "container")
    assert call.call_count == 49
    assert result["summary"]["complete"]
    for metrics in result["summary"]["arms"].values():
        assert metrics["balanced_candidate_accuracy"] == 0
        assert metrics["attempted"] == 16
        assert metrics["contract_valid"] == 0
    assert result == runner.replay(d, None, None, None, "kanana")


def test_transport_failure_stops_and_excludes_incomplete_pair(tmp_path, monkeypatch):
    _install(monkeypatch)

    def altered(route, payload):
        if route == "/v1/chat/completions":
            return _response(None, status=None, error="network_failure")
        return _http(route, payload)

    monkeypatch.setattr(runner, "_http", Mock(side_effect=altered))
    d = tmp_path / "raw"
    result = runner.run(d, None, None, None, "kanana", tmp_path / "model", "container")
    assert not result["summary"]["complete"]
    assert result["summary"]["attempted_generation_calls"] == 1
    assert result["summary"]["complete_cases"] == 0
    assert result == runner.replay(d, None, None, None, "kanana")


def test_model_scope_order_and_payload_invariance(monkeypatch):
    probes, _ = _install(monkeypatch)
    for probe in probes:
        a = runner._payload(probe, "constrained")
        b = runner._payload(probe, "unconstrained")
        assert a.pop("response_format")
        assert a == b
    kana = list(runner._calls(probes, "kanana"))
    qwen = list(runner._calls(probes, "qwen"))
    assert len(kana) == len(qwen) == 32
    assert all(a[0] == b[0] and a[1] != b[1] for a, b in zip(kana, qwen, strict=True))


def test_replay_detects_tampered_request(tmp_path, monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(runner, "_http", _http)
    directory = tmp_path / "raw"
    runner.run(directory, None, None, None, "kanana", tmp_path / "model", "container")
    evidence = next(directory.glob("*constrained.json"))
    record = json.loads(evidence.read_bytes())
    record["request_sha256"] = "wrong"
    evidence.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="evidence metadata differs"):
        runner.replay(directory, None, None, None, "kanana")


def test_aggregate_requires_both_independent_model_directories(tmp_path, monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(runner, "_http", _http)
    for name in runner.MODEL_SHA:
        runner.run(tmp_path / name, None, None, None, name, tmp_path / "model", "container")
    result = runner.aggregate(tmp_path / "kanana", tmp_path / "qwen", None, None, None)
    assert result["complete"]
    assert result["matched_complete_cases"] == 8
    assert result["attempted_generation_calls"] == 64
    with pytest.raises(ValueError, match="directories must differ"):
        runner.aggregate(tmp_path / "kanana", tmp_path / "kanana", None, None, None)


def test_properties_reject_model_path_mismatch():
    with pytest.raises(ValueError, match="different mounted model"):
        runner._properties_summary(_response({"model_path": "/wrong.gguf", "chat_template": "t"}))
