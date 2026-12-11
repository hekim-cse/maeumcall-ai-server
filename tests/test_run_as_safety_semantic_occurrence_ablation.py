"""Fixed factorial request plan/evidence boundaries; no model calls."""

from collections import Counter

import pytest

from scripts import run_as_safety_semantic_occurrence_ablation as runner


def test_fixed_plan_and_one_factor_change():
    plan = list(runner.planned())
    assert len(plan) == 258
    counts = Counter((spec["stage"], spec["arm"]) for spec, *_ in plan)
    assert counts == {("semantic", arm): 44 for arm in runner.SEMANTIC_ARMS} | {
        ("occurrence", arm): 41 for arm in runner.OCCURRENCE_ARMS
    }
    pairs = {
        (spec["item_id"], spec["stage"], spec["arm"]): (messages, fmt)
        for spec, messages, fmt in plan
    }
    items = {x["id"]: x for x in runner.items()}
    for spec, msg, fmt in plan:
        item = items[spec["item_id"]]
        assert spec["item_id"] not in str(msg) and item["case_id"] not in str(msg)
        assert spec["request_sha256"] == runner.base.digest([msg, fmt])
        if spec["stage"] == "semantic" and spec["arm"] == "json_only":
            assert msg == pairs[spec["item_id"], "semantic", "baseline"][0] and fmt == {
                "type": "json_object"
            }
    assert sum(x["item_id"].startswith("HS") for x, *_ in plan) == 8


def test_finish_counters_allow_258_not_bool():
    state = {"container_id": "id", "started_at": "now", "restart_count": 0}
    runner.validate_finish(
        {"attempted_slots": 258, "completion_calls": 258, "runtime": state}, 258, state, 258
    )
    with pytest.raises(ValueError, match="finish attestation"):
        runner.validate_finish(
            {"attempted_slots": True, "completion_calls": True, "runtime": state}, 1, state, 258
        )
    with pytest.raises(ValueError, match="finish attestation"):
        runner.validate_finish(
            {"attempted_slots": 259, "completion_calls": 259, "runtime": state}, 259, state, 258
        )
    assert not runner.policy.is_complete(
        [{"transport_error": None}] * 257 + [{"transport_error": "timeout"}],
        True,
        planned_slots=258,
    )


@pytest.mark.parametrize("errors", [("timeout",), ("http_error", "timeout")])
def test_run_uses_distinct_requests_once_and_stops_on_fatal(tmp_path, monkeypatch, errors):
    from experiments.as_safety_v2.transport import Completion, TransportError

    state = {"container_id": "id", "started_at": "now", "restart_count": 0}
    identity = ("test",)
    monkeypatch.setattr(runner, "check", lambda *a, **kw: "a" * 64)
    monkeypatch.setattr(runner, "local_docker", lambda: object())
    monkeypatch.setattr(runner.base, "_attest", lambda *a: (identity, state))
    monkeypatch.setattr(runner.base.runtime, "runtime_check", lambda *a: state)
    monkeypatch.setattr(runner.base.prior, "model_identity", lambda *a: identity)
    monkeypatch.setattr(runner.sparse, "preflight", lambda m: 100)
    calls = []
    outcomes = iter(errors)

    def post(messages, fmt, **kw):
        calls.append(runner.base.digest([messages, fmt]))
        if len(calls) == 1:
            return Completion(content='{"ready":true}', finish_reason="stop")
        raise TransportError(next(outcomes))

    monkeypatch.setattr(runner, "post_json_completion", post)
    result = runner.run(tmp_path / "private", tmp_path / "unused", "test")
    assert calls[1:] == [x["request_sha256"] for x, *_ in list(runner.planned())[: len(errors)]]
    assert len(calls) == len(errors) + 1 and result["attempted_calls"] == len(errors)
    assert not result["complete"] and result["summary"] is None
    assert [row["status"] for row in result["rows"]] == ["transport:" + code for code in errors]
