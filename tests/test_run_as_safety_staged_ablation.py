import json
from collections import Counter

import pytest

from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v2.transport import TransportError
from scripts import run_as_safety_bulk_lattice_pair as base
from scripts import run_as_safety_staged_ablation as runner


def test_frozen_cohort_and_rotation_preserve_baseline():
    specs = list(runner.requests())
    earlier = {
        spec["case_id"]: spec["request_sha256"]
        for spec, *_ in base.requests(base._source())
        if spec["arm"] == "v2"
    }
    assert len(specs) == 180
    assert len(earlier) == 36
    assert Counter(spec["stage"] for spec, *_ in specs) == dict.fromkeys(runner.STAGES, 36)
    for spec, *_ in specs:
        if spec["stage"] == "flat":
            assert spec["request_sha256"] == earlier[spec["case_id"]]
    assert sum(spec["candidate_count"] for spec, *_ in specs if spec["stage"] == "flat") == 904
    assert sum(spec["group_count"] for spec, *_ in specs if spec["stage"] == "flat") == 318


def _stages(gate="event"):
    rows = []
    case_id = None
    for spec, message, lattice, *_ in runner.requests():
        if case_id is None:
            case_id = spec["case_id"]
        if spec["case_id"] != case_id:
            break
        stage = spec["stage"]
        if stage == "gate":
            raw = {"decision": gate}
        elif stage in ("flat", "grouped_multi"):
            raw = {"events": [], "overflow": False}
        else:
            raw = {
                g.id: None if stage == "grouped_single" else "ABSTAIN"
                for g in group_candidates(lattice)
            }
            raw["overflow"] = False
        evidence = {
            "request_sha256": spec["request_sha256"],
            "raw": json.dumps(raw),
            "finish_reason": "stop",
            "transport_error": None,
            "latency_ms": 1000,
        }
        rows.append(runner.interpret(spec, message, lattice, evidence, "a" * 64))
    return rows


@pytest.mark.parametrize(
    "gate,calls,abstain", [("event", 2, True), ("no_event", 1, False), ("abstain", 1, True)]
)
def test_composition_uses_only_executed_logical_stages(gate, calls, abstain):
    rows = runner.compose(_stages(gate))
    assert len(rows) == 5
    assert rows[0]["calls"] == 1 and rows[0]["gate_decision"] is None
    for row in rows[1:]:
        assert row["calls"] == calls
        assert row["elapsed_seconds"] == calls
        assert row["gate_decision"] == gate
        assert row["status"] == "ok"
    assert rows[-1]["abstained"] is abstain
    if gate != "event":
        assert all(not row["group_choices"] for row in rows)


def test_failed_gate_is_not_abstention():
    rows = _stages()
    gate = next(row for row in rows if row["stage"] == "gate")
    gate.update(status="invalid_json", gate_decision=None, abstained=None)
    composed = runner.compose(rows)
    assert all(
        row["status"] == "invalid_json" and row["abstained"] is None and row["calls"] == 1
        for row in composed[1:]
    )
    assert composed[0]["status"] == "ok"


def test_duplicate_stage_rejected():
    rows = _stages()
    with pytest.raises(ValueError, match="duplicate stage"):
        runner.compose([*rows, rows[0]])


def test_transport_blank_and_length_distinction():
    spec, message, lattice, *_ = next(runner.requests())
    evidence = {
        "request_sha256": spec["request_sha256"],
        "raw": "",
        "finish_reason": "stop",
        "transport_error": None,
        "latency_ms": 3,
    }
    assert runner.interpret(spec, message, lattice, evidence, "a" * 64)["status"] == "invalid_json"
    evidence["finish_reason"] = "length"
    assert (
        runner.interpret(spec, message, lattice, evidence, "a" * 64)["status"]
        == "finish_reason:length"
    )


def test_timeout_is_recorded_once_without_retry(monkeypatch):
    spec, message, lattice, messages, schema = next(runner.requests())
    calls = []

    def timeout(*args, **kwargs):
        calls.append((args, kwargs))
        raise TransportError("timeout")

    monkeypatch.setattr(runner, "post_json_completion", timeout)
    evidence = runner.attempt(messages, schema, spec["request_sha256"])
    assert calls == [((messages, schema), {"policy": base.POLICY})]
    assert evidence["transport_error"] == "timeout"
    assert evidence["finish_reason"] == "transport_error"
    assert evidence["raw"] is None
    assert evidence["latency_ms"] >= 0
    assert "timeout" not in runner.CONTINUABLE_TRANSPORT
    row = runner.interpret(spec, message, lattice, evidence, "a" * 64)
    assert row["status"] == "transport:timeout"
    assert row["predictions"] == []
    assert row["abstained"] is None
