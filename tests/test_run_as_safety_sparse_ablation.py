"""Preregistered dynamic input and stage replay invariants (no model calls)."""

import json
from collections import Counter

import pytest

from scripts import run_as_safety_sparse_ablation as runner


def test_plan_counterbalance_and_same_candidate_set():
    planned = list(runner.plan())
    assert len(planned) == 180
    assert Counter(spec["stage"] for spec, *_ in planned) == dict.fromkeys(
        ("gate", *runner.ARMS), 36
    )
    assert sum(spec["candidate_count"] for spec, *_ in planned if spec["stage"] == "gate") == 904
    for i in range(0, len(planned), 5):
        assert planned[i][0]["stage"] == "gate"
        assert {s["stage"] for s, *_ in planned[i + 1 : i + 5]} == set(runner.ARMS)
    manifest = runner.manifest()
    assert sum(s["request_sha256"] is None for s in manifest["plan"]) == 72
    assert sum(s["request_sha256"] is not None for s in manifest["plan"]) == 108


def _call(spec, message, lattice, gate, raw):
    messages, schema, _, skip = runner.request_for(spec, message, lattice, gate)
    assert not skip
    record = {
        "kind": "call",
        "request_sha256": runner.base.digest([messages, schema]),
        "input_tokens": 200,
        "dependency_sha256": gate["evidence_sha256"]
        if spec["stage"].startswith("filtered_")
        else None,
        "evidence": {
            "raw": json.dumps(raw),
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 1.0,
        },
    }
    return record


def test_dynamic_filter_retains_abstain_and_checks_parent_digest():
    planned = list(runner.plan())[:5]
    spec, message, lattice = planned[0]
    groups = runner.group_coordinates(lattice)
    raw = {gid: "abstain" if i == 0 else "ordinary" for i, gid in enumerate(groups)}
    record = _call(spec, message, lattice, None, raw)
    gate = runner.interpret(spec, message, lattice, None, record, "a" * 64)
    fs, m, lat = next(x for x in planned if x[0]["stage"] == "filtered_capped")
    messages, schema, allowed, skip = runner.request_for(fs, m, lat, gate)
    assert allowed == [next(iter(groups))] and skip is None
    assert schema["properties"]["events"]["maxItems"] == 1
    selection = _call(fs, m, lat, gate, {"decision": "abstain", "events": []})
    row = runner.interpret(fs, m, lat, gate, selection, "b" * 64)
    assert row["status"] == "ok" and row["abstained"] is True
    selection["dependency_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="gate dependency"):
        runner.interpret(fs, m, lat, gate, selection, "b" * 64)


def test_ordinary_gate_terminal_not_abstention():
    planned = list(runner.plan())[:5]
    spec, m, lat = planned[0]
    record = _call(spec, m, lat, None, dict.fromkeys(runner.group_coordinates(lat), "ordinary"))
    gate = runner.interpret(spec, m, lat, None, record, "a" * 64)
    fs, _, _ = next(x for x in planned if x[0]["stage"] == "filtered_uncapped")
    assert runner.request_for(fs, m, lat, gate)[-1] == "all_groups_ordinary"
    row = runner.interpret(
        fs,
        m,
        lat,
        gate,
        {"kind": "skip", "dependency_sha256": "a" * 64, "reason": "all_groups_ordinary"},
        "b" * 64,
    )
    assert row["status"] == "ok" and row["decision"] == "no_event" and row["abstained"] is False
    gate.update(status="invalid_json", decisions={})
    error = runner.interpret(
        fs,
        m,
        lat,
        gate,
        {"kind": "skip", "dependency_sha256": "a" * 64, "reason": "gate_error"},
        "c" * 64,
    )
    assert (
        error["decision"] is None
        and error["abstained"] is None
        and error["status"] == "gate:invalid_json"
    )


def test_timeout_attempt_does_not_send_again(monkeypatch):
    calls = []

    def timed(*args, **kwargs):
        calls.append(1)
        raise runner.TransportError("timeout")

    monkeypatch.setattr(runner, "post_json_completion", timed)
    evidence = runner.attempt([], {})
    assert calls == [1] and runner.evidence_status(evidence) == "transport:timeout"
