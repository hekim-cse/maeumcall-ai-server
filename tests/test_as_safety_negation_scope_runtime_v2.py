"""Offline boundary checks for future versions of the negation experiment."""

from pathlib import Path

import pytest

from scripts import as_safety_negation_scope_runtime_v2 as runtime

MESSAGES = [{"role": "user", "content": "정해진 입력"}]
FORMAT = {"type": "json_object"}
CONTAINER = "test-local-container"
MODEL = Path("model.gguf")
DOCKER = object()
IDENTITY = ("attested", 10, 11)
STATE = {"container_id": "fixed", "started_at": "fixed", "restart_count": 0}
RESTARTED = {"container_id": "fixed", "started_at": "changed", "restart_count": 1}


@pytest.fixture
def rig(monkeypatch):
    calls = []
    parameters = {
        "container": CONTAINER,
        "model_path": MODEL,
        "docker": DOCKER,
        "identity": IDENTITY,
        "state": STATE,
    }
    current = {"state": STATE, "identity": IDENTITY, "preflight": None, "attempt": None}
    evidence = {
        "raw": '{"decision":"observed"}',
        "transport_error": None,
        "finish_reason": "stop",
        "elapsed_seconds": 0.5,
    }

    def runtime_check(container, model, docker):
        assert (container, model, docker) == (CONTAINER, MODEL, DOCKER)
        calls.append("runtime")
        return current["state"]

    def model_identity(path):
        assert path == MODEL
        calls.append("identity")
        return current["identity"]

    def preflight(messages):
        assert messages is MESSAGES
        calls.append("preflight")
        if current["preflight"] is not None:
            current["preflight"]()
        return 172

    def attempt(messages, fmt):
        assert messages is MESSAGES and fmt is FORMAT
        calls.append("attempt")
        if current["attempt"] is not None:
            current["attempt"]()
        return evidence

    monkeypatch.setattr(runtime.base.runtime, "runtime_check", runtime_check)
    monkeypatch.setattr(runtime.base.prior, "model_identity", model_identity)
    monkeypatch.setattr(runtime.sparse, "preflight", preflight)
    monkeypatch.setattr(runtime.previous, "attempt", attempt)
    return calls, parameters, current, evidence


def test_one_attempt_and_checks_before_between_after(rig):
    calls, parameters, _, evidence = rig
    tokens, outcome = runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters)
    assert (tokens, outcome) == (172, evidence)
    assert calls == [
        "runtime",
        "identity",
        "preflight",
        "runtime",
        "identity",
        "attempt",
        "runtime",
        "identity",
    ]


@pytest.mark.parametrize("kind,value", [("state", RESTARTED), ("identity", ("changed", 10, 11))])
def test_initial_mismatch_prevents_preflight_and_attempt(rig, kind, value):
    calls, parameters, current, _ = rig
    current[kind] = value
    with pytest.raises(ValueError, match="before preflight"):
        runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters)
    assert "preflight" not in calls and "attempt" not in calls


@pytest.mark.parametrize("kind,value", [("state", RESTARTED), ("identity", ("changed", 10, 11))])
def test_restart_or_model_change_during_preflight_prevents_completion(rig, kind, value):
    calls, parameters, current, _ = rig
    current["preflight"] = lambda: current.update({kind: value})
    with pytest.raises(ValueError, match="after preflight before completion"):
        runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters)
    assert calls.count("preflight") == 1
    assert calls.count("runtime") == 2
    assert "attempt" not in calls


@pytest.mark.parametrize("kind,value", [("state", RESTARTED), ("identity", ("changed", 10, 11))])
def test_change_during_completion_fails_closed_without_retry(rig, kind, value):
    calls, parameters, current, _ = rig
    current["attempt"] = lambda: current.update({kind: value})
    with pytest.raises(ValueError, match="after completion"):
        runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters)
    assert calls.count("preflight") == 1
    assert calls.count("runtime") == 3
    assert calls.count("attempt") == 1


def test_failed_preflight_never_calls_completion(rig):
    calls, parameters, current, _ = rig

    def fail():
        raise ValueError("input exceeds context or tokenizer failed")

    current["preflight"] = fail
    with pytest.raises(ValueError, match="tokenizer failed"):
        runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters)
    assert calls == ["runtime", "identity", "preflight"]


def test_transport_failure_evidence_preserved_if_runtime_unchanged(rig):
    calls, parameters, _, evidence = rig
    evidence.update(raw=None, transport_error="http_error", finish_reason="transport_error")
    assert runtime.preflight_and_attempt(MESSAGES, FORMAT, **parameters) == (172, evidence)
    assert calls.count("attempt") == 1
    assert calls.count("runtime") == 3
