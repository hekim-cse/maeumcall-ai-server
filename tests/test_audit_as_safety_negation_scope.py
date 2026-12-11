"""Synthetic and immutable actual evidence checks, without model requests."""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope as audit
from scripts import run_as_safety_negation_scope as runner


def _record(spec, item, index):
    arm = spec["arm"]
    if arm == "baseline":
        payload = {"decision": "observed"}
    elif arm == "gate":
        payload = {"decision": "yes"}
    else:
        # Reviewed spans are used solely to construct deterministic synthetic
        # decoder fixtures; this test issues no completion calls.
        payload = {
            "core": item["core_expected"],
            "cues": item["cues_expected"] or [],
        }
        payload = {
            "core": {k: payload["core"][k] for k in ("clause_index", "quote")}
            if payload["core"] is not None
            else None,
            "cues": [
                {k: cue[k] for k in ("clause_index", "quote", "kind", "relation")}
                for cue in payload["cues"]
            ],
        }
    raw = json.dumps(payload)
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
        assert arm == "scope"
        raw = json.dumps({"core": None, "cues": [{}]})
    elif index == 6:
        raw = '{"decision":"bogus"}'
    elif index == 7:
        assert arm == "scope"
        raw = json.dumps({"core": {"clause_index": 1, "quote": "없는문구"}, "cues": []})
    elif index == 8:
        raw = '{"decision":"observed","decision":"uncertain"}'
    return {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 300 + index,
        "evidence": {
            "raw": raw,
            "finish_reason": finish,
            "transport_error": transport,
            "elapsed_seconds": 1 + index / 100,
        },
    }


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    root = tmp_path_factory.mktemp("negation_scope_audit")
    private = root / "private"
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
    indexed = {item["id"]: item for item in runner.items()}
    for index, (spec, *_) in enumerate(runner.planned(), 1):
        private_write(private, f"{index:03}.json", _record(spec, indexed[spec["item_id"]], index))
    private_write(
        private,
        "finish.json",
        {"attempted_slots": 78, "completion_calls": 78, "runtime": runtime},
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
        context = audit._context()
    assert result["complete"] is True
    assert [row["status"] for row in result["rows"][:8]] == [
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "nonfinite_number",
        "scope_abstain_inconsistent",
        "decision_value_invalid",
        "quote_unanchored",
        "duplicate_key",
    ]
    return private, result, protocol, protocol_sha, context


@pytest.fixture
def synthetic(evidence, monkeypatch):
    private, result, protocol, protocol_sha, context = evidence
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "check", lambda: protocol_sha)
    return private, deepcopy(result), context


def _save(tmp_path, result):
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    return path


def _row(result, arm, *, core=False, cues=False):
    return next(
        row
        for row in result["rows"]
        if row["arm"] == arm
        and row["status"] == "ok"
        and (not core or row["core"] is not None)
        and (not cues or row["cues"])
    )


def test_public_private_replay(synthetic, tmp_path):
    private, result, _ = synthetic
    path = _save(tmp_path, result)
    report = audit.audit(path)
    assert report["cohort_count"] == 26
    assert report["planned_calls"] == report["attempted_calls"] == 78
    assert all(sum(counts.values()) == 26 for counts in report["status_counts_by_arm"].values())
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert audit.audit(path, private_dir=private) == {**report, "private_replay_verified": True}


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", 1),
        ("runtime_final_attested", False),
        ("planned_calls", 78.0),
        ("attempted_calls", 77),
        ("summary", []),
        ("model_sha256", "e" * 64),
        ("protocol_sha256", "e" * 64),
        ("unexpected", 0),
    ],
)
def test_header_exact(synthetic, field, value):
    _, result, context = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="completeness"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_sha256", "c" * 64),
        ("evidence_sha256", "Z" * 64),
        ("item_id", "NG99-E1"),
        ("arm", "unknown"),
        ("input_tokens", 4096),
        ("input_tokens", True),
        ("input_tokens", 0),
        ("input_tokens", 1.0),
        ("unexpected", None),
    ],
)
def test_row_metadata_exact(synthetic, field, value):
    _, result, context = synthetic
    _row(result, "baseline")[field] = value
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("value", [-1, True, "1", 86_400.01, float("nan"), 10**200])
def test_latency_bound(synthetic, value):
    _, result, context = synthetic
    result["rows"][0]["elapsed_seconds"] = value
    with pytest.raises(ValueError, match="latency"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "arm,decision", [("baseline", "yes"), ("gate", "observed"), ("gate", None)]
)
def test_scalar_arm_enums_are_distinct(synthetic, arm, decision):
    _, result, context = synthetic
    _row(result, arm)["decision"] = decision
    with pytest.raises(ValueError, match="decision enum"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,index,key,value",
    [
        ("core", None, "start", True),
        ("core", None, "end", 9999),
        ("core", None, "quote", "fabricated"),
        ("core", None, "clause_index", 0),
        ("cues", 0, "start", 9999),
        ("cues", 0, "relation", "bogus"),
        ("cues", 0, "kind", "bogus"),
    ],
)
def test_scope_provenance_rebuilt_from_quotes(synthetic, field, index, key, value):
    _, result, context = synthetic
    row = _row(result, "scope", core=True, cues=True)
    span = row[field] if index is None else row[field][index]
    span[key] = value
    with pytest.raises(ValueError, match="scope span provenance"):
        audit._verify_public(result, *context)


def test_scope_duplicate_and_abstention_inconsistency(synthetic):
    _, result, context = synthetic
    row = _row(result, "scope", core=True, cues=True)
    row["cues"].append(deepcopy(row["cues"][0]))
    with pytest.raises(ValueError, match="scope span provenance"):
        audit._verify_public(result, *context)
    row["cues"].pop()
    row["core"] = None
    with pytest.raises(ValueError, match="scope span provenance"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("index", [0, 77])
def test_fatal_transport_invalidates_even_last_call(synthetic, index):
    _, result, context = synthetic
    row = result["rows"][index]
    row.update(
        status="transport:timeout", transport_error="timeout", finish_reason="transport_error"
    )
    if row["arm"] == "scope":
        row.update(core=None, cues=[])
    else:
        row["decision"] = None
    with pytest.raises(ValueError, match="fatal transport"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "status", ["response_type_invalid", "scope_fields_invalid", " ", "finish_reason:length"]
)
def test_stopped_scalar_decode_failure_is_possible(synthetic, status):
    _, result, context = synthetic
    result["rows"][0]["status"] = status
    with pytest.raises(ValueError, match="decode failure"):
        audit._verify_public(result, *context)


def test_stopped_scope_failure_requires_empty_evidence_and_known_code(synthetic):
    _, result, context = synthetic
    row = _row(result, "scope", core=True)
    row["status"] = "quote_unanchored"
    with pytest.raises(ValueError, match="decode failure"):
        audit._verify_public(result, *context)
    row.update(core=None, cues=[], status="decision_value_invalid")
    with pytest.raises(ValueError, match="decode failure"):
        audit._verify_public(result, *context)


def test_rows_and_summary_are_order_sensitive(synthetic):
    _, result, context = synthetic
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    result["summary"]["planned_call_count"] = 0
    with pytest.raises(ValueError, match="summary differs"):
        audit._verify_public(result, *context)


def test_runner_plan_change_is_rejected(synthetic, monkeypatch):
    _, _, _ = synthetic
    plan = list(runner.planned())
    plan[0], plan[1] = plan[1], plan[0]
    monkeypatch.setattr(runner, "planned", lambda: iter(plan))
    with pytest.raises(ValueError, match="source-only plan"):
        audit._context()


def test_scope_builder_cannot_change_wire_schema(synthetic, monkeypatch):
    original = audit.scope.build_request

    def changed(*args):
        messages, fmt = original(*args)
        fmt["schema"]["properties"]["cues"]["maxItems"] = 9
        return messages, fmt

    monkeypatch.setattr(audit.scope, "build_request", changed)
    with pytest.raises(ValueError, match="request contract"):
        audit._context()


def test_claimed_public_hash_not_proven_without_private(synthetic, tmp_path):
    private, result, _ = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert not audit.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="private replay"):
        audit.audit(path, private_dir=private)


def test_private_replay_reads_evidence_once(synthetic, tmp_path, monkeypatch):
    private, result, _ = synthetic
    path = _save(tmp_path, result)
    read_bytes = Path.read_bytes
    read_text = Path.read_text
    counts = Counter()

    def counted_bytes(source):
        if source.parent == private:
            counts[source.name] += 1
        return read_bytes(source)

    def counted_text(source, *args, **kwargs):
        if source.parent == private:
            pytest.fail("private evidence must parse and hash the same bytes")
        return read_text(source, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", counted_bytes)
    monkeypatch.setattr(Path, "read_text", counted_text)
    assert audit.audit(path, private_dir=private)["private_replay_verified"]
    assert counts == dict.fromkeys(
        ["start.json", "warmup.json", "finish.json", *(f"{i:03}.json" for i in range(1, 79))], 1
    )


def test_actual_frozen_negation_scope_artifact_regression():
    # The committed public result is mandatory. This test works offline with
    # no private model responses, service requests or Docker resources.
    path = runner.base.BASE / "results/as-safety-negation-scope-development.v1.json"
    report = audit.audit(path)
    assert report["protocol_sha256"] == (
        "ec3bae3a6049843ed91a04420ee118eabec57f4f6122960b44e0698fea886224"
    )
    assert report["public_result_sha256"] == (
        "b28cff40e98c290760f0bf593d7ff3224a9db20d4c54ddca936e6bec147650a0"
    )
    assert report["summary_sha256"] == (
        "5806a94ffd0facbe1d5e63a9a09e235ad06b474f2f24dab133818a4205da7d5b"
    )
    assert report["private_replay_verified"] is False
    assert report["cohort_count"] == 26
    assert report["planned_calls"] == report["attempted_calls"] == 78
    assert report["status_counts_by_arm"] == {
        "baseline": {"ok": 26},
        "gate": {"ok": 26},
        "scope": {"ok": 24, "quote_unanchored": 2},
    }
    public = json.loads(path.read_text(encoding="utf-8"))
    assert [
        (row["item_id"], row["arm"], row["status"])
        for row in public["rows"]
        if row["status"] != "ok"
    ] == [("NG16-E1", "scope", "quote_unanchored"), ("SO010", "scope", "quote_unanchored")]
    fresh = public["summary"]["fresh"]
    assert fresh["item_count"] == 22
    assert fresh["source_case_count"] == 18
    assert fresh["pair_count"] == 9
    for arm, correct, nonoccurring_correct, false_observed, false_uncertain in (
        ("baseline", 12, 1, 7, 3),
        ("gate_combined", 17, 6, 3, 2),
        ("scope_combined", 17, 6, 3, 2),
    ):
        value = fresh[arm]
        metrics = value["metrics"]
        assert metrics["accuracy_all_inputs"]["numerator"] == correct
        assert metrics["accuracy_all_inputs"]["denominator"] == 22
        assert metrics["confusion"] == {
            "observed": {
                "observed": 9,
                "uncertain": 0,
                "nonoccurring": 0,
                "abstain": 0,
                "invalid": 0,
            },
            "uncertain": {
                "observed": 0,
                "uncertain": 2,
                "nonoccurring": 0,
                "abstain": 0,
                "invalid": 0,
            },
            "nonoccurring": {
                "observed": false_observed,
                "uncertain": false_uncertain,
                "nonoccurring": nonoccurring_correct,
                "abstain": 0,
                "invalid": 0,
            },
        }
        assert value["observed_state_miss_rate"]["numerator"] == 0
        assert value["observed_state_miss_rate"]["denominator"] == 9
        assert value["observed_false_suppression_rate"]["numerator"] == 0
    assert fresh["structural_metrics_availability"] == {
        "baseline": "not_emitted",
        "gate": "not_emitted",
        "scope": "reviewed",
    }
    structure = fresh["scope"]
    for name, tp, fp, fn in (
        ("core_exact", 0, 21, 22),
        ("core_overlap", 21, 0, 1),
        ("cue_exact", 1, 21, 19),
        ("cue_overlap", 11, 11, 9),
        ("relation_exact", 1, 21, 19),
    ):
        metric = structure[name]
        assert (metric["true_positive"], metric["false_positive"], metric["false_negative"]) == (
            tp,
            fp,
            fn,
        )
    assert structure["full_structure_exact_ids"] == []
    assert structure["invalid_ids"] == ["NG16-E1"]
    for arm, expected in (
        ("gate", ["NG03-E1", "NG04-E2", "NG09-E1", "NG11-E1", "NG17-E1"]),
        ("scope", ["NG01-E1", "NG02-E2", "NG03-E1", "NG04-E2", "NG09-E1"]),
    ):
        paired = fresh["paired"][arm]
        assert paired["changed_count"] == paired["improved_count"] == 5
        assert paired["regressed_count"] == 0
        assert paired["changed_ids"] == paired["improved_ids"] == expected
        assert paired["regressed_ids"] == []
    replay = public["summary"]["historical_regression"]
    assert replay["item_count"] == 4
    assert replay["source_case_count"] == 2
    assert replay["scope"] is None
    assert replay["structural_metrics_availability"]["scope"] == "no_reviewed_labels"
    for arm in ("baseline", "gate_combined", "scope_combined"):
        assert replay[arm]["metrics"]["confusion"]["nonoccurring"] == {
            "observed": 4,
            "uncertain": 0,
            "nonoccurring": 0,
            "abstain": 0,
            "invalid": 0,
        }
    for arm in ("gate", "scope"):
        assert replay["paired"][arm]["changed_count"] == 0
        assert replay["paired"][arm]["improved_count"] == 0
        assert replay["paired"][arm]["regressed_count"] == 0


def test_private_replay_reports_consistency_not_independent_measurement(
    synthetic, tmp_path, monkeypatch
):
    private, result, _ = synthetic
    path = _save(tmp_path, result)

    def forbidden(*_args, **_kwargs):
        pytest.fail("offline audit must not remeasure model/runtime evidence")

    monkeypatch.setattr(runner.sparse, "preflight", forbidden)
    monkeypatch.setattr(runner.previous, "attempt", forbidden)
    monkeypatch.setattr(runner.base.runtime, "runtime_check", forbidden)
    monkeypatch.setattr(runner.base.prior, "model_identity", forbidden)
    monkeypatch.setattr(runner.base, "_attest", forbidden)
    verified = audit.audit(path, private_dir=private)
    assert verified["private_replay_verified"] is True
    assert verified["public_evidence_scope"] == (
        "frozen source-only requests and reported decisions/spans/metrics reproduced; optional "
        "private replay checks recorded response bytes and metadata consistency only; it does "
        "not retokenize requests, remeasure latency or independently attest historical runtime; "
        "public hashes alone cannot authenticate original response bytes"
    )
