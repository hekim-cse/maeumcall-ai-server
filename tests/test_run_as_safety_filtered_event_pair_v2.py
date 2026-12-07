import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as runner
from scripts import run_as_safety_inventory_selection as prior


def _runtime(start="start1", container_id="container"):
    return {"container_id": container_id, "started_at": start, "restart_count": 0}


def fake_records():
    return {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "raw_sha256": "mock",
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }


def _install_fake_run(tmp_path, monkeypatch, *, calls=10):
    monkeypatch.setattr(v1, "gate_records", lambda _: fake_records())
    items = list(v1.requests(None))[:calls]
    monkeypatch.setattr(v1, "requests", lambda _: iter(items))
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda _: {
            "request_sha256": {
                v1.call_id(c, arm): prior.request_digest(view["messages"], view["schema"])
                for c, arm, _, _, view in items
            }
        },
    )
    protocol = tmp_path / "protocol.json"
    protocol.write_text("{}")
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(runner, "wait_ready", Mock())
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    state = {"runtime": _runtime()}
    monkeypatch.setattr(runner, "attest", lambda *args: ("identity", state["runtime"]))
    monkeypatch.setattr(runner, "runtime_check", lambda *args: state["runtime"])

    def do_restart(*args):
        state["runtime"] = _runtime("start2")
        return state["runtime"]

    restart = Mock(side_effect=do_restart)
    monkeypatch.setattr(runner, "restart", restart)
    responses = [
        Completion(json.dumps(dict.fromkeys(item[-1]["group_ids"])), "stop") for item in items
    ]
    return items, responses, restart


def test_restart_schedule_and_replay(tmp_path, monkeypatch):
    _, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    raw = tmp_path / "raw"
    result = runner.run(raw, None, tmp_path / "model", "mock")
    assert completion.call_count == 10
    assert restart.call_count == 1
    assert [row["batch"] for row in result["rows"]] == [1] * 8 + [2] * 2
    assert len(result["runtime_checkpoints"]) == 4
    assert result == runner.replay(raw, None)
    (raw / "batch-02-start.json").write_text("{}")
    with pytest.raises(ValueError):
        runner.replay(raw, None)


@pytest.mark.parametrize("transport_failure", [False, True], ids=["invalid-contract", "transport"])
def test_failed_call_ends_batch_without_restart_or_retry(tmp_path, monkeypatch, transport_failure):
    _, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    responses[7] = TransportError("timeout") if transport_failure else Completion("{}", "stop")
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    result = runner.run(tmp_path / "raw", None, tmp_path / "model", "mock")
    assert completion.call_count == 8
    assert restart.call_count == 0
    assert result["summary"]["failed_contract_calls"] == 1
    assert result["summary"]["valid_paired_cases"] == 3
    if transport_failure:
        raw = json.loads((tmp_path / "raw" / "ES04-all.json").read_bytes())
        assert raw["raw"] is None
        assert raw["finish_reason"] == "transport_error"
        assert raw["transport_error"] == "timeout"
        assert result["rows"][-1]["error"] == "transport:timeout"
    assert result == runner.replay(tmp_path / "raw", None)


def test_post_call_runtime_failure_preserves_only_raw_attempt(tmp_path, monkeypatch):
    _, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)

    def fail_after_call(*args):
        if completion.call_count:
            raise ValueError("runtime stopped")
        return _runtime()

    monkeypatch.setattr(runner, "runtime_check", fail_after_call)
    raw = tmp_path / "raw"
    with pytest.raises(ValueError, match="runtime stopped"):
        runner.run(raw, None, tmp_path / "model", "mock")
    assert completion.call_count == 1
    assert restart.call_count == 0
    assert (raw / "ES01-all.json").exists()
    assert not (raw / "ES01-all.summary.json").exists()
    assert not (raw / "result.json").exists()


def test_restart_requires_same_id_changed_timestamp_and_zero_count(monkeypatch):
    old, fresh = _runtime(), _runtime("start2")
    docker = Mock()
    waiter = Mock()
    monkeypatch.setattr(runner, "wait_ready", waiter)
    monkeypatch.setattr(runner, "runtime_check", Mock(side_effect=[old, fresh, fresh]))
    assert runner.restart("mock", None, docker, old) == fresh
    docker.output.assert_called_once_with("restart", "--timeout", "10", "mock")
    waiter.assert_called_once()
    for invalid in (old, _runtime("start2", "different"), dict(fresh, restart_count=1)):
        monkeypatch.setattr(runner, "runtime_check", Mock(side_effect=[old, invalid]))
        with pytest.raises(ValueError, match="scheduled restart identity differs"):
            runner.restart("mock", None, docker, old)


def test_runtime_check_pins_10gib_and_disallows_oom(tmp_path):
    model = tmp_path / "model.gguf"
    inspected = {
        "Id": "container",
        "Image": prior.IMAGE,
        "Args": list(prior.SERVER_ARGS),
        "HostConfig": {
            "Memory": 10 * 1024**3,
            "NanoCpus": 2_000_000_000,
            "PortBindings": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18081"}]},
        },
        "State": {"Running": True, "OOMKilled": False, "StartedAt": "start1"},
        "RestartCount": 0,
        "Mounts": [
            {"Source": str(model.resolve()), "Destination": "/models/kanana.gguf", "RW": False}
        ],
    }
    docker = Mock()
    docker.output.side_effect = lambda *args: json.dumps([inspected])
    assert runner.runtime_check("mock", model, docker) == _runtime()
    inspected["HostConfig"]["Memory"] = 4 * 1024**3
    with pytest.raises(ValueError, match="runtime differs"):
        runner.runtime_check("mock", model, docker)
    inspected["HostConfig"]["Memory"] = 10 * 1024**3
    inspected["State"]["OOMKilled"] = True
    with pytest.raises(ValueError, match="OOM killed"):
        runner.runtime_check("mock", model, docker)
