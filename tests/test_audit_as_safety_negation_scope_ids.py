"""Offline synthetic and immutable candidate-ID evidence verification."""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope_ids as audit
from scripts import run_as_safety_negation_scope_ids as runner


def _record(spec, inventory, index):
    core = inventory.core[0].id if inventory.core else None
    cues = []
    if core and inventory.cues:
        cues = [{"cue_id": inventory.cues[0].id, "kind": "negation", "relation": "other_event"}]
    raw = json.dumps({"core_id": core, "cues": cues})
    finish, transport = "stop", None
    if index == 1:
        raw = " \t\n "
    elif index == 2:
        raw, finish = "", "length"
    elif index == 3:
        raw, finish, transport = None, "transport_error", "http_error"
    elif index == 4:
        raw = '{"core_id":1e400,"cues":[]}'
    elif index == 5:
        raw = '{"core_id":"not-an-ID","cues":[]}'
    elif index == 6:
        raw = '{"core_id":null,"core_id":null,"cues":[]}'
    elif index == 7:
        assert core
        raw = json.dumps({"core_id": core, "cues": [{**cues[0], "cue_id": "not-an-ID"}]})
    elif index == 8:
        assert core and len(inventory.cues) >= 2
        raw = json.dumps(
            {"core_id": core, "cues": [cues[0], {**cues[0], "relation": "unresolved"}]}
        )
    elif index == 9:
        assert cues
        raw = json.dumps({"core_id": None, "cues": cues})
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
    root = tmp_path_factory.mktemp("negation_scope_ids_audit")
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
    inventories = runner.inventories(runner.SELECTED)
    for index, (spec, *_) in enumerate(runner.planned(), 1):
        private_write(
            private, f"{index:03}.json", _record(spec, inventories[spec["item_id"]], index)
        )
    private_write(
        private,
        "finish.json",
        {"attempted_slots": 26, "completion_calls": 26, "runtime": runtime},
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
        context = audit._context()
    assert result["complete"] is True
    assert [row["status"] for row in result["rows"][:9]] == [
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "nonfinite_number",
        "scope_core_id_invalid",
        "duplicate_key",
        "scope_cue_id_invalid",
        "scope_cue_duplicate",
        "scope_abstain_inconsistent",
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


def _ok(result):
    return next(r for r in result["rows"] if r["status"] == "ok" and r["core"] and r["cues"])


def test_complete_offline_public_and_private_replay(synthetic, tmp_path):
    private, result, context = synthetic
    assert audit._verify_public(result, *context)["cohort_count"] == 26
    path = _save(tmp_path, result)
    report = audit.audit(path)
    assert report["cohort_count"] == report["planned_calls"] == report["attempted_calls"] == 26
    assert report["coverage_sha256"] == runner.coverage_check()
    assert report["previous_result_sha256"] == audit.PREVIOUS_SHA
    assert report["previous_protocol_sha256"] == audit.PREVIOUS_PROTOCOL_SHA
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert report["private_replay_verified"] is False
    assert audit.audit(path, private_dir=private) == {**report, "private_replay_verified": True}


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", 1),
        ("runtime_final_attested", False),
        ("planned_calls", 26.0),
        ("attempted_calls", 25),
        ("coverage_sha256", "a" * 64),
        ("previous_result_sha256", "a" * 64),
        ("model_sha256", "a" * 64),
        ("protocol_sha256", "a" * 64),
        ("summary", []),
        ("extra", 1),
    ],
)
def test_header_contract_exact(synthetic, field, value):
    _, result, context = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="completeness"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_sha256", "b" * 64),
        ("inventory_sha256", "b" * 64),
        ("evidence_sha256", "F" * 64),
        ("item_id", "NG99-E1"),
        ("input_tokens", True),
        ("input_tokens", 0),
        ("input_tokens", 4096),
        ("input_tokens", 1.0),
        ("scope", "fresh"),
    ],
)
def test_public_record_metadata_exact(synthetic, field, value):
    _, result, context = synthetic
    _ok(result)[field] = value
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("value", [-1, True, 86_400.01, "1", float("nan"), 10**200])
def test_finite_elapsed_bounds(synthetic, value):
    _, result, context = synthetic
    result["rows"][0]["elapsed_seconds"] = value
    with pytest.raises(ValueError, match="latency"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "response_type_invalid"),
        ("status", "quote_unanchored"),
        ("status", "finish_reason:length"),
        ("status", "transport:http_error"),
        ("finish_reason", "other"),
    ],
)
def test_impossible_stopped_completion_evidence(synthetic, field, value):
    _, result, context = synthetic
    result["rows"][0][field] = value
    with pytest.raises(ValueError, match="decode failure|completion finish"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("index", [0, 25])
def test_fatal_transport_never_complete(synthetic, index):
    _, result, context = synthetic
    result["rows"][index].update(
        status="transport:timeout",
        core=None,
        cues=[],
        transport_error="timeout",
        finish_reason="transport_error",
    )
    with pytest.raises(ValueError, match="fatal transport"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,key,value",
    [
        ("core", "start", False),
        ("core", "end", 10000),
        ("core", "quote", "조작"),
        ("core", "quote_sha256", "b" * 64),
        ("cue", "kind", "bogus"),
        ("cue", "relation", "bogus"),
    ],
)
def test_visible_id_and_type_validation(synthetic, field, key, value):
    _, result, context = synthetic
    row = _ok(result)
    span = row["core"] if field == "core" else row["cues"][0]
    span[key] = value
    with pytest.raises(
        ValueError, match="span fields|span coordinates|visible inventory|span provenance"
    ):
        audit._verify_public(result, *context)


def test_truncated_but_grounded_candidate_rejected(synthetic):
    _, result, context = synthetic
    invs = context[3]
    row = next(
        r
        for r in result["rows"]
        if r["status"] == "ok"
        and r["core"]
        and len(invs[r["item_id"]].generated_cues) > len(invs[r["item_id"]].cues)
    )
    inv = invs[row["item_id"]]
    candidate = inv.generated_cues[len(inv.cues)]
    row["cues"] = [
        {
            "clause_index": candidate.clause_index,
            "start": candidate.start,
            "end": candidate.end,
            "quote": candidate.quote,
            "kind": "negation",
            "relation": "applies_to_event",
        }
    ]
    with pytest.raises(ValueError, match="visible inventory"):
        audit._verify_public(result, *context)


def test_repeated_selected_id_and_missing_core_rejected(synthetic):
    _, result, context = synthetic
    row = _ok(result)
    row["cues"].append(deepcopy(row["cues"][0]))
    with pytest.raises(ValueError, match="span provenance"):
        audit._verify_public(result, *context)
    row["cues"].pop()
    row["core"] = None
    with pytest.raises(ValueError, match="span provenance"):
        audit._verify_public(result, *context)


def test_non_ok_row_cannot_carry_evidence(synthetic):
    _, result, context = synthetic
    _ok(result)["status"] = "scope_core_id_invalid"
    with pytest.raises(ValueError, match="decode failure"):
        audit._verify_public(result, *context)


def test_order_and_summary_mutations(synthetic):
    _, result, context = synthetic
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    result["summary"]["selection"]["fresh"]["item_count"] = 0
    with pytest.raises(ValueError, match="summary differs"):
        audit._verify_public(result, *context)


def test_independent_coverage_detects_tampered_summary(synthetic, tmp_path, monkeypatch):
    _, _, context = synthetic
    coverage = json.loads(runner.COVERAGE.read_bytes())
    coverage["selected_config"] = "surface_w5"
    bad_path = _save(tmp_path, coverage)
    monkeypatch.setattr(runner, "COVERAGE", bad_path)
    with pytest.raises(ValueError, match="coverage or inventory"):
        audit._regenerate_coverage(context[2])


def test_independent_scope_wire_schema_detects_mutated_builder(synthetic, monkeypatch):
    original = audit.ids.build_request

    def changed(*args):
        messages, fmt = original(*args)
        fmt["schema"]["properties"]["cues"]["maxItems"] = 9
        return messages, fmt

    monkeypatch.setattr(audit.ids, "build_request", changed)
    with pytest.raises(ValueError, match="wire request"):
        audit._context()


def test_public_claimed_evidence_hash_requires_private_bytes(synthetic, tmp_path):
    private, result, _ = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert audit.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="private replay"):
        audit.audit(path, private_dir=private)


def test_private_replay_single_read_and_no_model_remeasurement(synthetic, tmp_path, monkeypatch):
    private, result, _ = synthetic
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
            pytest.fail("must parse the same private bytes as hashed")
        return read_text(source, *args, **kwargs)

    def forbidden(*_args, **_kwargs):
        pytest.fail("offline audit must not remeasure historical runtime/model metadata")

    monkeypatch.setattr(Path, "read_bytes", counted_bytes)
    monkeypatch.setattr(Path, "read_text", counted_text)
    monkeypatch.setattr(runner.sparse, "preflight", forbidden)
    monkeypatch.setattr(runner.previous, "attempt", forbidden)
    monkeypatch.setattr(runner.base.runtime, "runtime_check", forbidden)
    monkeypatch.setattr(runner.base.prior, "model_identity", forbidden)
    monkeypatch.setattr(runner.base, "_attest", forbidden)
    report = audit.audit(path, private_dir=private)
    assert report["private_replay_verified"] is True
    assert (
        "no retokenization, latency remeasurement or independent historical-runtime attestation"
        in report["public_evidence_scope"]
    )
    assert counts == dict.fromkeys(
        ["start.json", "warmup.json", "finish.json", *(f"{n:03}.json" for n in range(1, 27))], 1
    )


def test_actual_frozen_id_scope_artifact_regression():
    path = runner.base.BASE / "results/as-safety-negation-scope-ids-development.v1.json"
    report = audit.audit(path)
    assert report["protocol_sha256"] == (
        "f8ea0adac0f16536c7e45c3a27b81006492bec3494e4fff8d3fbeb510342427a"
    )
    assert report["public_result_sha256"] == (
        "da667784842d2b628d751ea92668fa6d087894376c3f4c7553af88c31600c917"
    )
    assert report["summary_sha256"] == (
        "b350a8aa048375a1a3267f40f52f9993d0028241b595f316ffbf5b116f5816e9"
    )
    assert report["coverage_sha256"] == (
        "eb61a8487d8098fe657b7783d6af3165c387bd79295f6fe38cdf3d432bb0e4aa"
    )
    assert report["previous_protocol_sha256"] == audit.PREVIOUS_PROTOCOL_SHA
    assert report["previous_result_sha256"] == audit.PREVIOUS_SHA
    assert report["selected_config"] == "morphology_w8"
    assert report["private_replay_verified"] is False
    assert report["cohort_count"] == report["planned_calls"] == report["attempted_calls"] == 26
    assert report["status_counts"] == {"ok": 26}
    assert report["supplemental_dependency_audit"] == audit.supplemental_dependency_audit()
    coverage = json.loads(runner.COVERAGE.read_bytes())["summary"]["modes"]
    for config, core, cues, joint in (
        ("surface_w5", (13, 0, 9), (19, 0, 1), 12),
        ("surface_w8", (15, 0, 7), (20, 0, 0), 15),
        ("morphology_w5", (16, 0, 6), (19, 0, 1), 15),
        ("morphology_w8", (20, 0, 2), (18, 2, 0), 19),
        ("union_w5", (16, 0, 6), (19, 0, 1), 15),
        ("union_w8", (20, 0, 2), (18, 2, 0), 19),
    ):
        fresh = coverage[config]["fresh"]
        assert fresh["core"]["status_counts"] == dict(
            zip(("available", "truncated", "not_generated"), core, strict=True)
        )
        assert fresh["cue_instances"]["status_counts"] == dict(
            zip(("available", "truncated", "not_generated"), cues, strict=True)
        )
        assert fresh["all_required"]["event"]["retained_all_required"]["numerator"] == joint
    result = json.loads(path.read_bytes())
    selection = result["summary"]["selection"]
    fresh = selection["fresh"]
    assert fresh["item_count"] == 22
    assert fresh["source_case_count"] == 18
    for role, selected, unchosen, truncated, absent, predicted, references, tp, fp, fn in (
        ("core", 1, 19, 0, 2, 22, 22, 1, 21, 21),
        ("cue_instances", 7, 11, 2, 0, 126, 20, 7, 119, 13),
        ("typed_edges", 4, 14, 2, 0, 126, 20, 4, 122, 16),
    ):
        metric = fresh[role]
        assert metric["status_counts"] == {
            "selected_exact": selected,
            "available_but_not_chosen": unchosen,
            "available_invalid": 0,
            "available_abstained": 0,
            "truncated": truncated,
            "not_generated": absent,
        }
        assert metric["covered_exact_recall"]["numerator"] == selected
        assert metric["covered_exact_recall"]["denominator"] == references - truncated - absent
        exact = metric["unconditional_exact"]
        assert (exact["predicted"], exact["reference"]) == (predicted, references)
        assert (exact["true_positive"], exact["false_positive"], exact["false_negative"]) == (
            tp,
            fp,
            fn,
        )
    for role, tp, fp, fn in (("core", 22, 0, 0), ("cue_instances", 18, 108, 2)):
        overlap = fresh[role]["unconditional_overlap"]
        assert (overlap["true_positive"], overlap["false_positive"], overlap["false_negative"]) == (
            tp,
            fp,
            fn,
        )
    assert fresh["cue_selected_wrong_label_count"] == 3
    assert fresh["full_structure_exact_accuracy"]["numerator"] == 0
    assert fresh["full_structure_exact_accuracy"]["denominator"] == 22
    assert fresh["no_cue_accuracy"]["numerator"] == 0
    assert fresh["no_cue_accuracy"]["denominator"] == 4
    assert selection["historical_regression"] == {
        "item_count": 4,
        "structural_selection": None,
        "status_counts": {"ok": 4},
    }
    occurrence = result["summary"]["occurrence"]
    current = occurrence["fresh"]
    for arm, count, tp, fp in (("baseline", 12, 1, 7), ("scope_combined", 15, 4, 4)):
        metric = current[arm]
        assert metric["metrics"]["accuracy_all_inputs"]["numerator"] == count
        assert metric["metrics"]["accuracy_all_inputs"]["denominator"] == 22
        assert metric["metrics"]["confusion"] == {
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
                "observed": fp,
                "uncertain": 3,
                "nonoccurring": tp,
                "abstain": 0,
                "invalid": 0,
            },
        }
        assert metric["observed_state_miss_rate"]["numerator"] == 0
        assert metric["observed_state_miss_rate"]["denominator"] == 9
    older = occurrence["historical_regression"]
    assert older["item_count"] == 4 and older["source_case_count"] == 2
    for arm, observed, nonoccurring in (("baseline", 4, 0), ("scope_combined", 1, 3)):
        assert older[arm]["metrics"]["confusion"]["nonoccurring"] == {
            "observed": observed,
            "uncertain": 0,
            "nonoccurring": nonoccurring,
            "abstain": 0,
            "invalid": 0,
        }
    for group, improved in (
        (current, ["NG02-E2", "NG03-E1", "NG04-E2"]),
        (older, ["SO010", "SO026", "SO062"]),
    ):
        paired = group["paired"]
        assert paired["changed_count"] == paired["improved_count"] == 3
        assert paired["regressed_count"] == 0
        assert paired["changed_ids"] == paired["improved_ids"] == improved
        assert paired["regressed_ids"] == []


def test_supplemental_dependency_matches_preregistration_not_v1_pin():
    report = audit.supplemental_dependency_audit()
    assert report == {
        "path": "experiments/as_safety_v2/negation_scope_scoring_v2.py",
        "sha256": "7e8586a5e80c1c7b2a141c22ef9787628e5dbe6aae1aed5a77ddadd01ba7fd5c",
        "preregistration_commit": "c963267e50bd99d855be1652845fc5428fd4291e",
        "checkout_matches_preregistration_git_blob": True,
        "included_in_v1_implementation_pins": False,
        "scope": "retrospective dependency audit, not a v1 pre-run protocol pin",
    }


def test_tampered_checkout_dependency_rejected_even_if_imported_code_is_unchanged(
    synthetic, tmp_path, monkeypatch
):
    _, result, _ = synthetic
    public = _save(tmp_path, result)
    dependency = runner.base.ROOT / audit.SUPPLEMENTAL_DEPENDENCY
    original = Path.read_bytes

    def changed(path):
        raw = original(path)
        if path == dependency:
            return raw + b"\n# changed bytes\n"
        return raw

    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(ValueError, match="supplemental scorer dependency checkout SHA differs"):
        audit.audit(public)


def test_preregistration_blob_mismatch_is_not_reported_as_verified(monkeypatch):
    original = audit.subprocess.check_output

    def changed(command, *args, **kwargs):
        if command == ("git", "show", f"{audit.PREREG_COMMIT}:{audit.SUPPLEMENTAL_DEPENDENCY}"):
            return b"changed historical blob"
        return original(command, *args, **kwargs)

    monkeypatch.setattr(audit.subprocess, "check_output", changed)
    with pytest.raises(ValueError, match="preregistration blob differs"):
        audit.supplemental_dependency_audit()


def test_missing_preregistration_commit_fails_closed(monkeypatch):
    original = audit.subprocess.check_output

    def missing(command, *args, **kwargs):
        if command == ("git", "show", f"{audit.PREREG_COMMIT}:{audit.SUPPLEMENTAL_DEPENDENCY}"):
            raise audit.subprocess.CalledProcessError(128, command)
        return original(command, *args, **kwargs)

    monkeypatch.setattr(audit.subprocess, "check_output", missing)
    with pytest.raises(ValueError, match="preregistration blob unavailable"):
        audit.supplemental_dependency_audit()


def test_future_protocol_requires_current_transitive_dependency_pin(tmp_path):
    dependency = tmp_path / audit.SUPPLEMENTAL_DEPENDENCY
    dependency.parent.mkdir(parents=True)
    dependency.write_bytes(b"future revision\n")
    future_sha = runner.base.sha(dependency.read_bytes())
    pins = {audit.SUPPLEMENTAL_DEPENDENCY: future_sha}
    audit.require_future_dependency_pins(pins, root=tmp_path)
    with pytest.raises(ValueError, match="lacks current scorer dependency pin"):
        audit.require_future_dependency_pins({}, root=tmp_path)
    dependency.write_bytes(b"another future revision\n")
    with pytest.raises(ValueError, match="lacks current scorer dependency pin"):
        audit.require_future_dependency_pins(pins, root=tmp_path)
