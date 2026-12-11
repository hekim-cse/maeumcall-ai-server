"""Exercise the real follow-up run loop with only external I/O mocked."""

import json
from collections import Counter

import pytest

from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_nonoccurrence_gate as runner


@pytest.mark.parametrize(
    "outcomes,complete",
    [
        pytest.param(("timeout",), False, id="fatal-first-slot"),
        pytest.param(("http_error", None, "timeout"), False, id="continuable-then-fatal"),
        pytest.param(("http_error", *([None] * 40)), True, id="continuable-full-run"),
        pytest.param((*([None] * 40), "timeout"), False, id="fatal-final-slot"),
    ],
)
def test_run_keeps_each_attempt_once_and_never_retries(tmp_path, monkeypatch, outcomes, complete):
    protocol_sha = "a" * 64
    state = {"container_id": "id", "started_at": "now", "restart_count": 0}
    identity = ("mock-model",)
    docker = object()
    model = tmp_path / "unused-model"
    container = "fake-container"
    directory = tmp_path / "private"

    attests = []
    identity_checks = []
    runtime_checks = []
    token_checks = []
    calls = []

    def attest(container_arg, model_arg, alias, docker_arg):
        attests.append((container_arg, model_arg, alias, docker_arg))
        return identity, state

    def runtime_check(container_arg, model_arg, docker_arg):
        runtime_checks.append((container_arg, model_arg, docker_arg))
        return state

    def model_identity(model_arg):
        identity_checks.append(model_arg)
        return identity

    def preflight(messages):
        token_checks.append(messages)
        return 100 + len(token_checks)

    monkeypatch.setattr(runner, "check", lambda: protocol_sha)
    monkeypatch.setattr(runner, "local_docker", lambda: docker)
    monkeypatch.setattr(runner.base, "_attest", attest)
    monkeypatch.setattr(runner.base.runtime, "runtime_check", runtime_check)
    monkeypatch.setattr(runner.base.prior, "model_identity", model_identity)
    monkeypatch.setattr(runner.sparse, "preflight", preflight)

    remaining = iter(outcomes)

    def post(messages, fmt, *, policy):
        assert policy == runner.base.POLICY
        calls.append(runner.base.digest([messages, fmt]))
        if len(calls) == 1:
            return Completion(content='{"ready":true}', finish_reason="stop")
        outcome = next(remaining)
        if outcome is not None:
            raise TransportError(outcome)
        return Completion(content='{"decision":"no"}', finish_reason="stop")

    # Patch the actual completion boundary called by previous.attempt, not
    # the attempt adapter or replay, so the real evidence path is exercised.
    monkeypatch.setattr(runner.previous, "post_json_completion", post)

    plan = list(runner.planned())
    expected_plan = [spec for spec, *_ in plan[: len(outcomes)]]
    warm_messages, warm_schema = runner.base._warmup_request()
    result = runner.run(directory, model, container)

    n = len(outcomes)
    assert list(remaining) == []
    assert calls == [
        runner.base.digest([warm_messages, {"type": "json_object", "schema": warm_schema}]),
        *(spec["request_sha256"] for spec in expected_plan),
    ]
    assert len(set(calls)) == n + 1
    assert result["planned_calls"] == 41
    assert result["attempted_calls"] == n
    assert result["runtime_final_attested"] is True
    assert result["complete"] is complete
    assert (result["summary"] is not None) is complete
    assert len(result["rows"]) == n
    assert Counter(row["status"] for row in result["rows"]) == Counter(
        "transport:" + outcome if outcome is not None else "ok" for outcome in outcomes
    )

    assert attests == [(container, model, "kanana", docker)] * 2
    assert identity_checks == [model] * (2 * n)
    assert runtime_checks == [(container, model, docker)] * (2 * n)
    assert token_checks == [messages for _, messages, _ in plan[:n]]
    assert {file.name for file in directory.iterdir()} == {
        "start.json",
        "warmup.json",
        "finish.json",
        *(f"{i:03}.json" for i in range(1, n + 1)),
    }
    assert json.loads((directory / "finish.json").read_bytes()) == {
        "attempted_slots": n,
        "completion_calls": n,
        "runtime": state,
    }

    for i, (row, outcome, spec) in enumerate(
        zip(result["rows"], outcomes, expected_plan, strict=True), 1
    ):
        raw = (directory / f"{i:03}.json").read_bytes()
        evidence = json.loads(raw)["evidence"]
        assert row["item_id"] == spec["item_id"]
        assert row["request_sha256"] == spec["request_sha256"]
        assert row["input_tokens"] == 100 + i
        assert row["evidence_sha256"] == runner.base.sha(raw)
        assert evidence["transport_error"] == row["transport_error"] == outcome
        if outcome is None:
            assert row["status"] == "ok" and row["decision"] == "no"
        else:
            assert row["status"] == f"transport:{outcome}"
            assert row["decision"] is None
            assert row["finish_reason"] == "transport_error"
            assert evidence["raw"] is None

    # Replay never invokes the completion boundary again.
    assert runner.replay(directory) == result
    assert len(calls) == n + 1
