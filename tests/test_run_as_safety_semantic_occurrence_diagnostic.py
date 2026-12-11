"""Frozen request and evidence invariants; never calls a model."""

from collections import Counter

import pytest

from scripts import run_as_safety_semantic_occurrence_diagnostic as runner


def test_fixed_plan_does_not_expose_metadata():
    plan = list(runner.planned())
    items = {x["id"]: x for x in runner.cohort()}
    assert len(plan) == 113 and len(items) == 76
    assert Counter(s["stage"] for s, *_ in plan) == {"semantic": 76, "occurrence": 37}
    for spec, messages, schema in plan:
        item = items[spec["item_id"]]
        assert spec["request_sha256"] == runner.base.digest([messages, schema])
        assert item["id"] not in str(messages) and item["case_id"] not in str(messages)
        assert item["quote"] in str(messages)
        assert spec["stage"] != "occurrence" or item["occurrence_expected"] is not None


def test_interpret_records_failures_without_abstention():
    spec, *_ = next(runner.planned())
    record = {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 150,
        "evidence": {
            "raw": " \n",
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 1.0,
        },
    }
    row = runner.interpret(spec, record, "a" * 64)
    assert row["status"] == "invalid_json" and row["decision"] is None
    record["evidence"]["finish_reason"] = "length"
    assert runner.interpret(spec, record, "a" * 64)["status"] == "finish_reason:length"
    record["request_sha256"] = "b" * 64
    with pytest.raises(ValueError, match="record request identity"):
        runner.interpret(spec, record, "a" * 64)


def test_completion_last_fatal_never_scored():
    rows = [{"transport_error": None} for _ in range(112)] + [{"transport_error": "timeout"}]
    assert runner.policy.is_complete(rows, True, planned_slots=113) is False


@pytest.mark.parametrize("errors", [("timeout",), ("http_error", "timeout")])
def test_live_run_sends_each_slot_once_and_stops_on_fatal(tmp_path, monkeypatch, errors):
    # Exercise actual run -> attempt -> evidence -> replay with every external
    # boundary replaced. A timeout always terminates; an HTTP failure is kept
    # and the *next* distinct request is attempted, never the failed request.
    from experiments.as_safety_v2.transport import Completion, TransportError

    state = {"container_id": "test-container", "started_at": "test-start", "restart_count": 0}
    identity = ("fake-model",)
    monkeypatch.setattr(runner, "local_docker", lambda: object())
    monkeypatch.setattr(runner.base, "_attest", lambda *a: (identity, state))
    monkeypatch.setattr(runner.base.runtime, "runtime_check", lambda *a: state)
    monkeypatch.setattr(runner.base.prior, "model_identity", lambda *a: identity)
    monkeypatch.setattr(runner.sparse, "preflight", lambda messages: 100)
    calls = []
    outcomes = iter(errors)

    def post(messages, schema, **kwargs):
        calls.append(runner.base.digest([messages, schema]))
        if len(calls) == 1:
            return Completion(content='{"ready":true}', finish_reason="stop")
        # Any retry or extra request raises StopIteration and fails this test.
        raise TransportError(next(outcomes))

    monkeypatch.setattr(runner.sparse, "post_json_completion", post)
    result = runner.run(tmp_path / "private", tmp_path / "unused-model", "test-container")
    expected = [runner.base.digest(runner.base._warmup_request())] + [
        spec["request_sha256"] for spec, *_ in list(runner.planned())[: len(errors)]
    ]
    assert calls == expected
    assert result["attempted_calls"] == len(errors)
    assert result["runtime_final_attested"] is True
    assert result["complete"] is False and result["summary"] is None
    assert [x["status"] for x in result["rows"]] == [f"transport:{code}" for code in errors]
    assert all(x["decision"] is None for x in result["rows"])
