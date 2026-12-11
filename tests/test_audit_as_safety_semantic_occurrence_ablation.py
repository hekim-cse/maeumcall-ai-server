"""Independent frozen plan and public/private evidence verification; no model calls."""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.as_safety_v2.semantic_occurrence_ablation import SEMANTIC_LABELS_KO
from experiments.as_safety_v2.semantic_occurrence_diagnostic import OPTIONS
from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_semantic_occurrence_ablation as auditor
from scripts import run_as_safety_semantic_occurrence_ablation as runner


def _record(spec, index):
    options = OPTIONS[spec["stage"]]
    decision = options[index % len(options)]
    if spec["arm"] == "wording":
        decision = SEMANTIC_LABELS_KO[decision]
    raw = json.dumps({"decision": decision}, ensure_ascii=False)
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
        raw = json.dumps({"decision": decision, "extra": True}, ensure_ascii=False)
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
    root = tmp_path_factory.mktemp("semantic-occurrence-ablation")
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
        {"attempted_slots": 258, "completion_calls": 258, "runtime": runtime},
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


def _find(result, **fields):
    return next(
        row for row in result["rows"] if all(row[field] == value for field, value in fields.items())
    )


def test_synthetic_public_and_private_replay(synthetic, tmp_path):
    private, result = synthetic
    path = _save(tmp_path, result)
    public_report = auditor.audit(path)
    private_report = auditor.audit(path, private_dir=private)
    assert public_report["private_replay_verified"] is False
    assert private_report == {**public_report, "private_replay_verified": True}
    assert private_report["cohort_count"] == 80
    assert private_report["planned_calls"] == private_report["attempted_calls"] == 258
    assert {
        (stage, arm): sum(counts.values())
        for stage, arm_counts in private_report["status_counts_by_stage_arm"].items()
        for arm, counts in arm_counts.items()
    } == {
        (stage, arm): 44 if stage == "semantic" else 41
        for stage, arms in auditor.ARMS.items()
        for arm in arms
    }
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
        ("planned_calls", 258.0),
        ("attempted_calls", 257),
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
        ("arm", "unexpected"),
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
    "stage,arm,decision",
    [
        ("semantic", "baseline", "observed"),
        ("semantic", "wording", "불충분"),
        ("semantic", "enum_reverse", " "),
        ("semantic", "json_only", None),
        ("occurrence", "baseline", "sufficient"),
        ("occurrence", "contrast", "reported"),
    ],
)
def test_public_stage_specific_normalized_decision_enum(synthetic, tmp_path, stage, arm, decision):
    _, result = synthetic
    _find(result, status="ok", stage=stage, arm=arm)["decision"] = decision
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


@pytest.mark.parametrize("index", [0, 257])
def test_fatal_transport_never_complete_even_final_slot(synthetic, tmp_path, index):
    _, result = synthetic
    result["rows"][index].update(
        status="transport:timeout",
        decision=None,
        transport_error="timeout",
        finish_reason="transport_error",
    )
    with pytest.raises(ValueError, match="fatal transport"):
        auditor.audit(_save(tmp_path, result))


def test_transport_and_length_and_decode_failures_never_claim_decision(synthetic, tmp_path):
    _, result = synthetic
    for status, message in (
        ("transport:http_error", "transport evidence"),
        ("finish_reason:length", "length failure"),
        ("invalid_json", "decode failure"),
    ):
        row = _find(result, status=status)
        row["decision"] = "abstain"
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


def test_public_claimed_evidence_hash_only_authenticated_by_private_replay(synthetic, tmp_path):
    private, result = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert auditor.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="private replay"):
        auditor.audit(path, private_dir=private)


@pytest.mark.parametrize(
    "mutation", ["label_injection", "schema_injection", "enum_reversal_removed"]
)
def test_independent_source_only_plan_rebuild_detects_request_modification(
    synthetic, tmp_path, monkeypatch, mutation
):
    _, result = synthetic
    plan = list(runner.planned())
    index = next(
        index
        for index, (spec, *_) in enumerate(plan)
        if spec["stage"] == "semantic"
        and spec["arm"] == ("enum_reverse" if mutation == "enum_reversal_removed" else "json_only")
    )
    spec, messages, fmt = deepcopy(plan[index])
    if mutation == "label_injection":
        messages[1]["content"] += "\nsemantic_expected=sufficient"
    elif mutation == "schema_injection":
        fmt["schema"] = {"type": "object"}
    else:
        fmt["schema"]["properties"]["decision"]["enum"].reverse()
    plan[index] = ({**spec, "request_sha256": runner.base.digest([messages, fmt])}, messages, fmt)
    monkeypatch.setattr(runner, "planned", lambda: iter(plan))
    with pytest.raises(ValueError, match="source-only plan"):
        auditor.audit(_save(tmp_path, result))


def test_private_replay_preserves_korean_wiring_and_contract_diagnostics(synthetic, tmp_path):
    private, result = synthetic
    wording_ok = _find(result, stage="semantic", arm="wording", status="ok")
    assert wording_ok["decision"] in OPTIONS["semantic"]
    wrong = deepcopy(result)
    row = _find(wrong, stage="semantic", arm="wording", status="ok")
    row["decision"] = next(label for label in OPTIONS["semantic"] if label != row["decision"])
    wrong["summary"] = runner.summarize(runner.items(), wrong["rows"])
    path = _save(tmp_path, wrong)
    # Public-only consistency cannot recover the original Korean raw label.
    assert not auditor.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="private replay"):
        auditor.audit(path, private_dir=private)


def test_actual_frozen_artifact_regression():
    path = runner.base.BASE / "results/as-safety-semantic-occurrence-ablation-development.v1.json"
    report = auditor.audit(path)
    assert (
        report["protocol_sha256"]
        == "eabc60ca997d547a29baf8d8a64648850bcd9025dd86da4519f879aaacd9543a"
    )
    assert (
        report["public_result_sha256"]
        == "d4ab1309d2458afa2c432f001ed316f1a596f80b241d192ed58f75e218989c06"
    )
    assert (
        report["summary_sha256"]
        == "f375fa675a44db5139cffb001ba7d0e1085c2fbc3310046e2602f49ad4670c43"
    )
    assert report["cohort_count"] == 80
    assert report["planned_calls"] == report["attempted_calls"] == 258
    assert report["private_replay_verified"] is False
    assert report["status_counts_by_stage_arm"] == {
        "semantic": dict.fromkeys(auditor.ARMS["semantic"], {"ok": 44}),
        "occurrence": dict.fromkeys(auditor.ARMS["occurrence"], {"ok": 41}),
    }
    summary = json.loads(path.read_text())["summary"]
    assert summary["cohort"]["semantic_known_count"] == 44
    assert summary["cohort"]["semantic_unresolved_count_excluded"] == 32
    assert summary["cohort"]["occurrence_known_count"] == 37
    semantic = summary["semantic"]
    assert semantic["majority_baseline"]["metrics"]["accuracy_all_inputs"]["numerator"] == 37
    for arm, correct, sufficient_correct, insufficient_correct in (
        ("baseline", 10, 4, 6),
        ("wording", 9, 2, 7),
        ("enum_reverse", 10, 4, 6),
        ("json_only", 10, 4, 6),
    ):
        metrics = semantic["arms"][arm]["metrics"]
        assert metrics["accuracy_all_inputs"]["denominator"] == 44
        assert metrics["accuracy_all_inputs"]["numerator"] == correct
        assert metrics["confusion"] == {
            "sufficient": {
                "sufficient": sufficient_correct,
                "insufficient": 37 - sufficient_correct,
                "abstain": 0,
                "invalid": 0,
            },
            "insufficient": {
                "sufficient": 7 - insufficient_correct,
                "insufficient": insufficient_correct,
                "abstain": 0,
                "invalid": 0,
            },
        }
    assert semantic["paired_vs_baseline"]["wording"]["correctness_transitions"] == {
        "improved": 1,
        "degraded": 2,
        "unchanged_correct": 8,
        "unchanged_incorrect": 33,
    }
    assert semantic["paired_vs_baseline"]["enum_reverse"]["changed_decision_count"] == 0
    assert semantic["paired_vs_baseline"]["json_only"]["changed_decision_count"] == 0
    occurrence = summary["occurrence"]
    for arm, false_uncertain, abstain in (("baseline", 0, 1), ("contrast", 1, 0)):
        metrics = occurrence["arms"][arm]["metrics"]
        assert metrics["accuracy_all_inputs"]["denominator"] == 37
        assert metrics["accuracy_all_inputs"]["numerator"] == 32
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
                "uncertain": false_uncertain,
                "nonoccurring": 4,
                "abstain": abstain,
                "invalid": 0,
            },
        }
    assert occurrence["paired_vs_baseline"]["contrast"]["correctness_transitions"] == {
        "improved": 0,
        "degraded": 0,
        "unchanged_correct": 32,
        "unchanged_incorrect": 5,
    }
    stress = summary["hypothetical_stress"]
    assert stress["item_count"] == 4
    for arm in ("baseline", "contrast"):
        metrics = stress["arms"][arm]["metrics"]
        assert metrics["accuracy_all_inputs"]["denominator"] == 4
        assert metrics["accuracy_all_inputs"]["numerator"] == 2
        assert metrics["confusion"]["nonoccurring"] == {
            "observed": 1,
            "uncertain": 1,
            "nonoccurring": 0,
            "abstain": 0,
            "invalid": 0,
        }
    assert stress["paired_vs_baseline"]["contrast"]["changed_decision_count"] == 0


def test_private_replay_parses_and_hashes_same_single_read(synthetic, tmp_path, monkeypatch):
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
        ["start.json", "warmup.json", "finish.json", *(f"{i:03}.json" for i in range(1, 259))], 1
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
def test_private_replay_rejects_warmup_without_exact_readiness(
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
