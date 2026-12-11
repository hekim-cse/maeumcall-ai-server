"""Offline synthetic evidence and independent public audit mutation checks."""

import json
from copy import deepcopy

import pytest

from experiments.as_safety_v2.semantic_occurrence_diagnostic import OPTIONS
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_semantic_occurrence_diagnostic as auditor
from scripts import run_as_safety_semantic_occurrence_diagnostic as runner


def _record(spec, index):
    raw = json.dumps({"decision": OPTIONS[spec["stage"]][index % len(OPTIONS[spec["stage"]])]})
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
        raw = '{"extra":true}'
    elif index == 7:
        raw = '{"decision":"foo","decision":"bar"}'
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
    root = tmp_path_factory.mktemp("semantic-occurrence")
    private = root / "synthetic-evidence"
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
        {"attempted_slots": 113, "completion_calls": 113, "runtime": runtime},
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
    assert result["complete"] is True
    assert {row["status"] for row in result["rows"]} >= {
        "ok",
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "decision_fields_invalid",
        "decision_value_invalid",
        "duplicate_key",
        "nonfinite_number",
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


def _find(result, *, status=None, stage=None):
    return next(
        row
        for row in result["rows"]
        if (status is None or row["status"] == status) and (stage is None or row["stage"] == stage)
    )


def test_complete_synthetic_public_and_private_replay(synthetic, tmp_path):
    private, result = synthetic
    path = _save(tmp_path, result)
    public_report = auditor.audit(path)
    private_report = auditor.audit(path, private_dir=private)
    assert public_report["private_replay_verified"] is False
    assert private_report["private_replay_verified"] is True
    assert private_report["cohort_count"] == 76
    assert private_report["planned_calls"] == private_report["attempted_calls"] == 113
    assert {
        stage: sum(counts.values())
        for stage, counts in private_report["status_counts_by_stage"].items()
    } == {"semantic": 76, "occurrence": 37}
    assert private_report["summary_sha256"] == runner.base.sha(
        runner.base.bytes_json(result["summary"])
    )
    assert private_report["public_result_sha256"] == runner.base.sha(path.read_bytes())


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", 1),
        ("complete", False),
        ("runtime_final_attested", 1),
        ("runtime_final_attested", False),
        ("planned_calls", 113.0),
        ("attempted_calls", 112),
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
        ("stage", "unexpected"),
        ("request_sha256", "c" * 64),
        ("evidence_sha256", "H" * 64),
        ("input_tokens", True),
        ("input_tokens", 0),
        ("input_tokens", 4096),
        ("input_tokens", 1.0),
        ("unexpected", "field"),
    ],
)
def test_public_row_metadata_fields_exact(synthetic, tmp_path, field, value):
    _, result = synthetic
    _find(result, status="ok")[field] = value
    with pytest.raises(ValueError, match="row metadata"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("value", [True, -1, 86_400.1, "1", 10**200])
def test_public_finite_latency_bound(synthetic, tmp_path, value):
    _, result = synthetic
    result["rows"][0]["elapsed_seconds"] = value
    with pytest.raises(ValueError, match="latency"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "stage,decision",
    [
        ("semantic", "observed"),
        ("occurrence", "sufficient"),
        ("semantic", " "),
        ("occurrence", None),
    ],
)
def test_public_stage_specific_decision_enum(synthetic, tmp_path, stage, decision):
    _, result = synthetic
    _find(result, status="ok", stage=stage)["decision"] = decision
    with pytest.raises(ValueError, match="decision enum"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "status", [" ", "response_type_invalid", "unknown", "finish_reason:length"]
)
def test_public_stopped_decode_failure_cannot_be_impossible(synthetic, tmp_path, status):
    _, result = synthetic
    _find(result, status="invalid_json")["status"] = status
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


@pytest.mark.parametrize("index", [0, 112])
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


def test_transport_and_length_failure_decisions_rejected(synthetic, tmp_path):
    _, result = synthetic
    _find(result, status="transport:http_error")["decision"] = "abstain"
    with pytest.raises(ValueError, match="transport evidence"):
        auditor.audit(_save(tmp_path, result))
    _find(result, status="transport:http_error")["decision"] = None
    _find(result, status="finish_reason:length")["decision"] = "abstain"
    with pytest.raises(ValueError, match="length failure"):
        auditor.audit(_save(tmp_path, result))


def test_decode_failure_cannot_be_abstention(synthetic, tmp_path):
    _, result = synthetic
    _find(result, status="invalid_json")["decision"] = "abstain"
    with pytest.raises(ValueError, match="decode failure"):
        auditor.audit(_save(tmp_path, result))


def test_public_row_order_and_summary_exact(synthetic, tmp_path):
    _, result = synthetic
    result["rows"][:2] = reversed(result["rows"][:2])
    with pytest.raises(ValueError, match="row metadata"):
        auditor.audit(_save(tmp_path, result))
    result["rows"][:2] = reversed(result["rows"][:2])
    result["summary"]["invented"] = 0
    with pytest.raises(ValueError, match="summary differs"):
        auditor.audit(_save(tmp_path, result))


def test_public_hash_claim_not_authenticated_without_private_replay(synthetic, tmp_path):
    private, result = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert auditor.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="private replay"):
        auditor.audit(path, private_dir=private)


def test_static_request_independent_rebuild_rejects_label_injection(
    synthetic, tmp_path, monkeypatch
):
    _, result = synthetic
    stages = list(runner.planned())
    spec, messages, schema = stages[0]
    injected = deepcopy(messages)
    injected[1]["content"] += "\nsemantic_expected=sufficient"
    stages[0] = (
        {**spec, "request_sha256": runner.base.digest([injected, schema])},
        injected,
        schema,
    )
    monkeypatch.setattr(runner, "planned", lambda: iter(stages))
    with pytest.raises(ValueError, match="source-only plan"):
        auditor.audit(_save(tmp_path, result))


def test_actual_frozen_artifact_regression():
    path = runner.base.BASE / "results/as-safety-semantic-occurrence-development.v1.json"
    report = auditor.audit(path)
    assert (
        report["protocol_sha256"]
        == "b428b66ea1d6d290fed86c74bf0ecd3f07522ca33fabc37120a4b18ddc74f027"
    )
    assert (
        report["public_result_sha256"]
        == "34869ed78a3e6eabd613faa92a2f3edceac6818156577cbc27d23e13ad92b46a"
    )
    assert (
        report["summary_sha256"]
        == "6197392d3f00d64e503549231038f89aa43a1131a8b551d5efe64aa009d8270c"
    )
    assert report["cohort_count"] == 76
    assert report["planned_calls"] == report["attempted_calls"] == 113
    assert report["private_replay_verified"] is False
    assert report["status_counts_by_stage"] == {"semantic": {"ok": 76}, "occurrence": {"ok": 37}}
    summary = json.loads(path.read_text())["summary"]
    assert summary["cohort"]["case_count"] == 34
    assert summary["cohort"]["semantic_known_count"] == 44
    assert summary["cohort"]["occurrence_known_count"] == 37
    assert summary["semantic"]["reviewed_known"]["accuracy_all_inputs"]["numerator"] == 10
    assert summary["semantic"]["reviewed_known"]["confusion"] == {
        "sufficient": {"sufficient": 4, "insufficient": 33, "abstain": 0, "invalid": 0},
        "insufficient": {"sufficient": 1, "insufficient": 6, "abstain": 0, "invalid": 0},
    }
    assert summary["occurrence"]["all_known"]["accuracy_all_inputs"]["numerator"] == 32
    assert summary["occurrence"]["exact_oracle"]["accuracy_all_inputs"]["numerator"] == 20
    assert summary["occurrence"]["reviewed_alternative"]["accuracy_all_inputs"]["numerator"] == 12
    assert summary["occurrence"]["all_known"]["confusion"]["nonoccurring"] == {
        "observed": 4,
        "uncertain": 0,
        "nonoccurring": 4,
        "abstain": 1,
        "invalid": 0,
    }
    assert summary["actual_selected_union"]["semantic_unresolved"] == {
        "item_count": 29,
        "decision_counts": {"sufficient": 8, "insufficient": 21, "abstain": 0, "invalid": 0},
    }
    for arm, denominator in (("flat_capped", 5), ("filtered_capped", 6)):
        paired = summary["actual_selected_by_arm"][arm]["occurrence_paired_known"]
        assert paired["baseline_occurrence_accuracy"]["numerator"] == 3
        assert paired["baseline_occurrence_accuracy"]["denominator"] == denominator
        assert paired["independent_occurrence_accuracy"]["numerator"] == denominator
        assert paired["independent_occurrence_accuracy"]["denominator"] == denominator
        assert paired["semantic_pass_and_occurrence_accuracy"]["numerator"] == 0
