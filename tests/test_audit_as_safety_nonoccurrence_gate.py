"""Offline synthetic gate evidence and frozen-baseline mutation checks."""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_nonoccurrence_gate as auditor
from scripts import run_as_safety_nonoccurrence_gate as runner


def _record(spec, index):
    raw = json.dumps({"decision": auditor.DECISIONS[index % len(auditor.DECISIONS)]})
    finish, transport = "stop", None
    if index == 1:
        raw = " \n\t "
    elif index == 2:
        raw, finish = "", "length"
    elif index == 3:
        raw, finish, transport = None, "transport_error", "http_error"
    elif index == 4:
        raw = '{"decision":1e400}'
    elif index == 5:
        raw = '{"decision":"unknown"}'
    elif index == 6:
        raw = '{"decision":"yes","extra":true}'
    elif index == 7:
        raw = '{"decision":"yes","decision":"no"}'
    return {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 200 + index,
        "evidence": {
            "raw": raw,
            "finish_reason": finish,
            "transport_error": transport,
            "elapsed_seconds": 1.0 + index / 100,
        },
    }


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    root = tmp_path_factory.mktemp("nonoccurrence-gate")
    private = root / "private-evidence"
    private.mkdir(mode=0o700)
    protocol = root / "synthetic-protocol.json"
    protocol.write_bytes(runner.base.bytes_json(runner.manifest()))
    protocol_sha = runner.base.sha(protocol.read_bytes())
    runtime = {"container_id": "synthetic", "started_at": "synthetic", "restart_count": 0}
    private_write(
        private,
        "start.json",
        {
            "protocol_sha256": protocol_sha,
            "model_sha256": runner.base.MODELS["kanana"],
            "runtime": runtime,
        },
    )
    private_write(
        private,
        "warmup.json",
        {
            "request_sha256": runner.base.digest(runner.base._warmup_request()),
            "evidence": {
                "raw": '{"ready":true}',
                "finish_reason": "stop",
                "transport_error": None,
                "elapsed_seconds": 1.0,
            },
        },
    )
    for index, (spec, *_) in enumerate(runner.planned(), 1):
        private_write(private, f"{index:03}.json", _record(spec, index))
    private_write(
        private,
        "finish.json",
        {
            "attempted_slots": 41,
            "completion_calls": 41,
            "runtime": runtime,
        },
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
    assert result["complete"] is True
    # The unknown enum and extra-field cases must fail at their own slots;
    # a set-of-status check cannot prove neither weakened decoder passed.
    assert result["rows"][4]["status"] == "decision_value_invalid"
    assert result["rows"][5]["status"] == "decision_fields_invalid"
    assert result["rows"][4]["decision"] is None
    assert result["rows"][5]["decision"] is None
    assert {row["status"] for row in result["rows"]} >= {
        "ok",
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "nonfinite_number",
        "decision_value_invalid",
        "decision_fields_invalid",
        "duplicate_key",
    }
    return private, result, protocol, protocol_sha


@pytest.fixture
def synthetic(evidence, monkeypatch):
    private, result, protocol, protocol_sha = evidence
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "check", lambda: protocol_sha)
    return private, deepcopy(result)


def _save(tmp_path, result):
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    return path


def _find(result, status):
    return next(row for row in result["rows"] if row["status"] == status)


def test_synthetic_public_and_private_replay_preserves_frozen_baseline(synthetic, tmp_path):
    private, result = synthetic
    path = _save(tmp_path, result)
    report = auditor.audit(path)
    assert report["private_replay_verified"] is False
    assert auditor.audit(path, private_dir=private) == {**report, "private_replay_verified": True}
    assert report["baseline_result_sha256"] == auditor.BASELINE_SHA
    assert report["baseline_protocol_sha256"] == auditor.BASELINE_PROTOCOL_SHA
    assert report["cohort_count"] == report["planned_calls"] == report["attempted_calls"] == 41
    assert sum(report["status_counts"].values()) == 41
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", 1),
        ("complete", False),
        ("runtime_final_attested", 1),
        ("planned_calls", 41.0),
        ("attempted_calls", 40),
        ("baseline_result_sha256", "b" * 64),
        ("model_sha256", "f" * 64),
        ("protocol_sha256", "e" * 64),
        ("summary", None),
        ("unexpected", 1),
    ],
)
def test_public_header_fields_exact(synthetic, tmp_path, field, value):
    _, result = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="completeness"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "field,value",
    [
        ("item_id", "SO999"),
        ("request_sha256", "c" * 64),
        ("evidence_sha256", "H" * 64),
        ("input_tokens", True),
        ("input_tokens", 0),
        ("input_tokens", 4096),
        ("input_tokens", 1.0),
        ("stage", "occurrence"),
        ("arm", "baseline"),
    ],
)
def test_public_row_metadata_fields_exact(synthetic, tmp_path, field, value):
    _, result = synthetic
    _find(result, "ok")[field] = value
    with pytest.raises(ValueError, match="row metadata"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("value", [True, -1, 86_400.1, "1", 10**200])
def test_public_finite_latency_bound(synthetic, tmp_path, value):
    _, result = synthetic
    result["rows"][0]["elapsed_seconds"] = value
    with pytest.raises(ValueError, match="latency"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("decision", ["nonoccurring", "observed", " ", None, 1])
def test_public_gate_enum_exact(synthetic, tmp_path, decision):
    _, result = synthetic
    _find(result, "ok")["decision"] = decision
    with pytest.raises(ValueError, match="decision enum"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "status", [" ", "response_type_invalid", "unknown", "finish_reason:length"]
)
def test_stopped_completion_decode_failure_code_exact(synthetic, tmp_path, status):
    _, result = synthetic
    _find(result, "invalid_json")["status"] = status
    with pytest.raises(ValueError, match="decode failure"):
        auditor.audit(_save(tmp_path, result))


def test_nonfinite_public_input_rejected_before_scoring(synthetic, tmp_path):
    _, result = synthetic
    path = _save(tmp_path, result)
    path.write_text(
        path.read_text().replace('"elapsed_seconds": 1.01', '"elapsed_seconds": 1e400', 1)
    )
    with pytest.raises(ValueError, match="nonfinite_number"):
        auditor.audit(path)


@pytest.mark.parametrize("index", [0, 40])
def test_fatal_transport_never_complete_even_last_slot(synthetic, tmp_path, index):
    _, result = synthetic
    result["rows"][index].update(
        status="transport:timeout",
        decision=None,
        transport_error="timeout",
        finish_reason="transport_error",
    )
    with pytest.raises(ValueError, match="fatal transport"):
        auditor.audit(_save(tmp_path, result))


def test_transport_length_decode_failures_cannot_claim_decision(synthetic, tmp_path):
    _, result = synthetic
    for status, message in (
        ("transport:http_error", "transport evidence"),
        ("finish_reason:length", "length failure"),
        ("invalid_json", "decode failure"),
    ):
        row = _find(result, status)
        row["decision"] = "yes"
        with pytest.raises(ValueError, match=message):
            auditor.audit(_save(tmp_path, result))
        row["decision"] = None


def test_public_row_order_and_summary_exact(synthetic, tmp_path):
    _, result = synthetic
    result["rows"][:2] = reversed(result["rows"][:2])
    with pytest.raises(ValueError, match="row metadata"):
        auditor.audit(_save(tmp_path, result))
    result["rows"][:2] = reversed(result["rows"][:2])
    result["summary"]["invented"] = 0
    with pytest.raises(ValueError, match="summary differs"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "injection", ["previous_decision=observed", "occurrence_expected=nonoccurring"]
)
def test_independent_source_only_gate_plan_rebuild_detects_injection(
    synthetic, tmp_path, monkeypatch, injection
):
    _, result = synthetic
    plan = list(runner.planned())
    spec, messages, fmt = deepcopy(plan[0])
    messages[1]["content"] += "\n" + injection
    plan[0] = ({**spec, "request_sha256": runner.base.digest([messages, fmt])}, messages, fmt)
    monkeypatch.setattr(runner, "planned", lambda: iter(plan))
    with pytest.raises(ValueError, match="source-only plan"):
        auditor.audit(_save(tmp_path, result))


def test_gate_response_format_is_part_of_request_hash(synthetic, tmp_path, monkeypatch):
    _, result = synthetic
    plan = list(runner.planned())
    spec, messages, fmt = deepcopy(plan[0])
    fmt["schema"]["properties"]["decision"]["enum"].reverse()
    plan[0] = ({**spec, "request_sha256": runner.base.digest([messages, fmt])}, messages, fmt)
    monkeypatch.setattr(runner, "planned", lambda: iter(plan))
    with pytest.raises(ValueError, match="source-only plan"):
        auditor.audit(_save(tmp_path, result))


def test_baseline_is_not_replaced_by_gate_inputs_even_with_supplied_summary(
    synthetic, tmp_path, monkeypatch
):
    _, result = synthetic
    items, baseline = runner.inputs()
    modified = deepcopy(baseline)
    modified[0]["decision"] = next(
        d
        for d in ("observed", "nonoccurring", "uncertain", "abstain")
        if d != modified[0]["decision"]
    )
    result["summary"] = runner.summarize(items, modified, result["rows"])
    monkeypatch.setattr(runner, "inputs", lambda: (items, modified))
    with pytest.raises(ValueError, match="baseline identity"):
        auditor.audit(_save(tmp_path, result))


def test_public_claimed_hash_only_authenticated_by_private_replay(synthetic, tmp_path):
    private, result = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert not auditor.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="private replay"):
        auditor.audit(path, private_dir=private)


def test_valid_gate_mutation_needs_private_replay_to_authenticate(synthetic, tmp_path):
    private, result = synthetic
    row = _find(result, "ok")
    row["decision"] = next(d for d in auditor.DECISIONS if d != row["decision"])
    items, baseline = runner.inputs()
    result["summary"] = runner.summarize(items, baseline, result["rows"])
    path = _save(tmp_path, result)
    assert not auditor.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="private replay"):
        auditor.audit(path, private_dir=private)


def test_actual_frozen_gate_artifact_regression():
    path = runner.base.BASE / "results/as-safety-nonoccurrence-gate-development.v1.json"
    report = auditor.audit(path)
    assert (
        report["protocol_sha256"]
        == "8d08c79e9a66d9697f6e69d5d2bee0791cd228ec3592b1385027f996d45eec27"
    )
    assert (
        report["public_result_sha256"]
        == "6df64e8de52987438e9f9c278ab3ef5fc3a233d5bacaecefbf5a9c307651075c"
    )
    assert (
        report["summary_sha256"]
        == "e407d4588afe5987f81fa4cca499813554ce40afe53a180d8a6bef2d30a67883"
    )
    assert report["baseline_result_sha256"] == auditor.BASELINE_SHA
    assert report["baseline_protocol_sha256"] == auditor.BASELINE_PROTOCOL_SHA
    assert report["private_replay_verified"] is False
    assert report["cohort_count"] == report["planned_calls"] == report["attempted_calls"] == 41
    assert report["status_counts"] == {"ok": 41}
    summary = json.loads(path.read_text())["summary"]
    primary = summary["primary"]
    assert primary["item_count"] == 37
    assert primary["gate"]["metrics"]["confusion"] == {
        "yes": {"yes": 4, "no": 2, "abstain": 3, "invalid": 0},
        "no": {"yes": 0, "no": 0, "abstain": 28, "invalid": 0},
    }
    assert primary["gate"]["metrics"]["explicit_abstain_rate"]["numerator"] == 31
    assert primary["gate"]["metrics"]["explicit_abstain_rate"]["denominator"] == 37
    for arm, correct, nonoccurring_correct, abstained in (
        ("baseline", 32, 4, 1),
        ("combined", 33, 5, 0),
    ):
        metrics = primary[arm]["metrics"]
        assert metrics["accuracy_all_inputs"]["numerator"] == correct
        assert metrics["accuracy_all_inputs"]["denominator"] == 37
        assert metrics["confusion"] == {
            "observed": {
                "observed": 19,
                "uncertain": 0,
                "nonoccurring": 0,
                "abstain": 0,
                "invalid": 0,
            },
            "uncertain": {
                "observed": 0,
                "uncertain": 9,
                "nonoccurring": 0,
                "abstain": 0,
                "invalid": 0,
            },
            "nonoccurring": {
                "observed": 4,
                "uncertain": 0,
                "nonoccurring": nonoccurring_correct,
                "abstain": abstained,
                "invalid": 0,
            },
        }
    assert primary["override_counts"] == {
        "changed": 1,
        "improved": 1,
        "regressed": 0,
        "yes_with_invalid_baseline": 0,
        "false_yes": 0,
    }
    assert primary["override_item_ids"]["changed"] == ["SO045"]
    assert primary["paired"]["correctness_transitions"] == {
        "improved": 1,
        "degraded": 0,
        "unchanged_correct": 32,
        "unchanged_incorrect": 4,
    }
    stress = summary["hypothetical_stress"]
    assert stress["item_count"] == 4
    assert stress["gate"]["metrics"]["confusion"] == {
        "yes": {"yes": 2, "no": 0, "abstain": 0, "invalid": 0},
        "no": {"yes": 0, "no": 0, "abstain": 2, "invalid": 0},
    }
    for arm, correct in (("baseline", 2), ("combined", 4)):
        metrics = stress[arm]["metrics"]
        assert metrics["accuracy_all_inputs"]["denominator"] == 4
        assert metrics["accuracy_all_inputs"]["numerator"] == correct
        assert metrics["confusion"]["observed"] == {
            "observed": 2,
            "uncertain": 0,
            "nonoccurring": 0,
            "abstain": 0,
            "invalid": 0,
        }
    assert stress["override_counts"] == {
        "changed": 2,
        "improved": 2,
        "regressed": 0,
        "yes_with_invalid_baseline": 0,
        "false_yes": 0,
    }
    assert stress["override_item_ids"]["changed"] == ["HS002", "HS004"]
    assert stress["paired"]["correctness_transitions"] == {
        "improved": 2,
        "degraded": 0,
        "unchanged_correct": 2,
        "unchanged_incorrect": 0,
    }


def test_private_gate_replay_reads_and_parses_each_evidence_file_once(
    synthetic, tmp_path, monkeypatch
):
    private, result = synthetic
    path = _save(tmp_path, result)
    counts = Counter()
    read_bytes = Path.read_bytes
    read_text = Path.read_text

    def counted_bytes(source):
        if source.parent == private:
            counts[source.name] += 1
        return read_bytes(source)

    def counted_text(source, *args, **kwargs):
        if source.parent == private:
            pytest.fail("private replay must parse the same bytes used for the record hash")
        return read_text(source, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", counted_bytes)
    monkeypatch.setattr(Path, "read_text", counted_text)
    assert auditor.audit(path, private_dir=private)["private_replay_verified"]
    assert counts == dict.fromkeys(
        ["start.json", "warmup.json", "finish.json", *(f"{i:03}.json" for i in range(1, 42))], 1
    )


@pytest.mark.parametrize(
    "raw,finish",
    [
        ("", "stop"),
        (" \t\n", "stop"),
        ('{"ready":true}', "length"),
        ('{"ready":false}', "stop"),
        ('{"ready":1}', "stop"),
        ('{"ready":true,"extra":1}', "stop"),
        ("{", "stop"),
    ],
)
def test_private_gate_replay_rejects_warmup_without_exact_readiness(
    synthetic, tmp_path, monkeypatch, raw, finish
):
    private, result = synthetic
    path = _save(tmp_path, result)
    warmup = private / "warmup.json"
    tampered = json.loads(warmup.read_bytes())
    tampered["evidence"].update(raw=raw, finish_reason=finish)
    read_bytes = Path.read_bytes

    def replacement(source):
        if source == warmup:
            return runner.base.bytes_json(tampered)
        return read_bytes(source)

    monkeypatch.setattr(Path, "read_bytes", replacement)
    assert not auditor.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="warmup readiness"):
        auditor.audit(path, private_dir=private)
