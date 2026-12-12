"""Offline independent pruning/group audit, synthetic and immutable evidence."""

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope_pruning as audit
from scripts import run_as_safety_negation_scope_pruning as runner


def _record(spec, plan, index):
    core = plan.inventory.core[0].id if plan.inventory.core else None

    def cue(cid):
        value = {"cue_id": cid, "kind": "negation", "relation": "other_event"}
        if spec["arm"] == "grouped":
            value["group_id"] = plan.cue_groups[cid]
        return value

    cues = [cue(plan.inventory.cues[0].id)] if core and plan.inventory.cues else []
    raw = json.dumps({"core_id": core, "cues": cues})
    finish, transport = "stop", None
    if index == 1:
        raw = " \n\t "
    elif index == 2:
        raw, finish = "", "length"
    elif index == 3:
        raw, finish, transport = None, "transport_error", "http_error"
    elif index == 4:
        raw = '{"core_id":1e400,"cues":[]}'
    elif index == 5:
        raw = '{"core_id":"missing","cues":[]}'
    elif index == 6:
        assert spec["arm"] == "grouped"
        raw = json.dumps(
            {"core_id": core, "cues": [{k: v for k, v in cues[0].items() if k != "group_id"}]}
        )
    elif index == 7:
        assert spec["arm"] == "grouped"
        raw = json.dumps({"core_id": core, "cues": [{**cues[0], "group_id": "missing"}]})
    elif index == 8:
        assert spec["arm"] == "compact"
        raw = json.dumps({"core_id": core, "cues": [cues[0], cues[0]]})
    elif index in (9, 10):
        candidates = [c.id for c in plan.inventory.cues]
        first, second = next(
            (a, b)
            for i, a in enumerate(candidates)
            for b in candidates[i + 1 :]
            if plan.cue_groups[a] == plan.cue_groups[b]
        )
        raw = json.dumps({"core_id": core, "cues": [cue(first), cue(second)]})
    elif index == 11:
        assert spec["arm"] == "grouped"
        other = next(g for g in plan.cue_groups.values() if g != cues[0]["group_id"])
        raw = json.dumps({"core_id": core, "cues": [{**cues[0], "group_id": other}]})
    return {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 200 + index,
        "evidence": {
            "raw": raw,
            "finish_reason": finish,
            "transport_error": transport,
            "elapsed_seconds": 1 + index / 100,
        },
    }


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    root = tmp_path_factory.mktemp("negation_pruning_audit")
    private = root / "private"
    private.mkdir(mode=0o700)
    coverage = root / "coverage.json"
    coverage.write_bytes(runner.base.bytes_json(runner.coverage_result()))
    protocol = root / "protocol.json"
    pins = {
        relative: runner.base.sha((runner.base.ROOT / relative).read_bytes())
        for relative in audit.wide_auditor.REQUIRED_FUTURE_DEPENDENCIES
    }
    # Test the new auditor with synthetic evidence before/after a real fixed
    # protocol exists; the complete real manifest is checked by its own
    # mandatory immutable artifact regression.
    protocol.write_bytes(
        runner.base.bytes_json(
            {
                "coverage_sha256": runner.base.sha(coverage.read_bytes()),
                "previous_wide_result_sha256": audit.WIDE_SHA,
                "previous_wide_protocol_sha256": audit.WIDE_PROTOCOL_SHA,
                "previous_scalar_result_sha256": audit.SCALAR_SHA,
                "selected_config": audit.SELECTED,
                "old_results_reused": True,
                "planned_calls": 52,
                "development_calls": 44,
                "historical_regression_calls": 8,
                "training_executed": False,
                "sealed_data_used": False,
                "service_changed": False,
                "implementation_pins": pins,
                "plan": [spec for spec, *_ in runner.planned()],
            }
        )
    )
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
    invs = runner.inventories(runner.SELECTED)
    for index, (spec, *_) in enumerate(runner.planned(), 1):
        private_write(private, f"{index:03}.json", _record(spec, invs[spec["item_id"]], index))
    private_write(
        private, "finish.json", {"attempted_slots": 52, "completion_calls": 52, "runtime": runtime}
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "COVERAGE", coverage)
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
        context = audit._context()
    assert result["complete"] is True
    assert [(r["status"], r["group_status"]) for r in result["rows"][:11]] == [
        ("invalid_json", "decode_invalid"),
        ("finish_reason:length", "not_evaluated"),
        ("transport:http_error", "not_evaluated"),
        ("nonfinite_number", "decode_invalid"),
        ("scope_core_id_invalid", "decode_invalid"),
        ("scope_cue_fields_invalid", "group_fields_invalid"),
        ("scope_cue_id_invalid", "group_id_invalid"),
        ("scope_cue_duplicate", "decode_invalid"),
        ("ok", "duplicate_group"),
        ("scope_cue_duplicate", "duplicate_group"),
        ("scope_cue_id_invalid", "cue_group_mismatch"),
    ]
    return private, result, coverage, protocol, protocol_sha, context


@pytest.fixture
def synthetic(evidence, monkeypatch):
    private, result, coverage, protocol, protocol_sha, context = evidence
    monkeypatch.setattr(runner, "COVERAGE", coverage)
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "check", lambda: protocol_sha)
    return private, deepcopy(result), context


def _save(tmp_path, value):
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(value))
    return path


def _ok(result, arm):
    return next(
        r
        for r in result["rows"]
        if r["arm"] == arm and r["status"] == "ok" and r["core"] and r["cues"]
    )


def test_independent_complete_public_private_replay(synthetic, tmp_path):
    private, result, context = synthetic
    expected = audit._verify_public(result, *context)
    path = _save(tmp_path, result)
    report = audit.audit(path)
    assert report["summary_sha256"] == expected["summary_sha256"]
    assert report["selected_config"] == audit.SELECTED
    assert report["cohort_count"] == 26
    assert report["planned_calls"] == report["attempted_calls"] == 52
    assert all(sum(v.values()) == 26 for v in report["status_counts_by_arm"].values())
    assert report["previous_wide_result_sha256"] == audit.WIDE_SHA
    assert report["previous_scalar_result_sha256"] == audit.SCALAR_SHA
    assert report["private_replay_verified"] is False
    assert audit.audit(path, private_dir=private) == {**report, "private_replay_verified": True}


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", 1),
        ("runtime_final_attested", False),
        ("planned_calls", 52.0),
        ("attempted_calls", 51),
        ("coverage_sha256", "a" * 64),
        ("model_sha256", "b" * 64),
        ("previous_wide_result_sha256", "a" * 64),
        ("previous_scalar_result_sha256", "a" * 64),
        ("protocol_sha256", "a" * 64),
        ("summary", []),
        ("unexpected", None),
    ],
)
def test_strict_header(synthetic, field, value):
    _, result, context = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="completeness"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_sha256", "c" * 64),
        ("inventory_sha256", "c" * 64),
        ("item_id", "NG99-E1"),
        ("arm", "wrong"),
        ("input_tokens", True),
        ("input_tokens", 0),
        ("input_tokens", 4096),
        ("input_tokens", 1.0),
        ("evidence_sha256", "G" * 64),
        ("extra", True),
    ],
)
def test_strict_record_metadata(synthetic, field, value):
    _, result, context = synthetic
    _ok(result, "compact")[field] = value
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("value", [True, -1, "1", 86_400.01, float("nan"), 10**200])
def test_latency_bound(synthetic, value):
    _, result, context = synthetic
    result["rows"][0]["elapsed_seconds"] = value
    with pytest.raises(ValueError, match="latency"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize("index", [0, 51])
def test_fatal_transport_never_complete(synthetic, index):
    _, result, context = synthetic
    result["rows"][index].update(
        status="transport:timeout",
        core=None,
        cues=[],
        group_status="not_evaluated",
        transport_error="timeout",
        finish_reason="transport_error",
    )
    with pytest.raises(ValueError, match="fatal transport"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "status,group_status",
    [
        ("response_type_invalid", "decode_invalid"),
        ("quote_unanchored", "decode_invalid"),
        ("scope_cue_id_invalid", "group_id_invalid"),
        ("scope_cue_fields_invalid", "group_fields_invalid"),
        ("scope_cue_duplicate", "duplicate_group"),
        ("scope_core_id_invalid", "not_evaluated"),
    ],
)
def test_compact_stop_cannot_claim_group_only_error(synthetic, status, group_status):
    _, result, context = synthetic
    result["rows"][0].update(status=status, group_status=group_status)
    with pytest.raises(ValueError, match="decode failure|decode error detail"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "status,group_status",
    [
        ("scope_cue_duplicate", "decode_invalid"),
        ("scope_cue_fields_invalid", "decode_invalid"),
        ("scope_core_id_invalid", "duplicate_group"),
        ("scope_cue_id_invalid", "group_fields_invalid"),
    ],
)
def test_grouped_error_reason_and_status_must_agree(synthetic, status, group_status):
    _, result, context = synthetic
    row = result["rows"][5]
    assert row["arm"] == "grouped"
    row.update(status=status, group_status=group_status)
    with pytest.raises(ValueError, match="decode error detail"):
        audit._verify_public(result, *context)


def test_grouped_does_not_accept_valid_duplicate_group_even_if_flat_does(synthetic):
    _, result, context = synthetic
    compact, grouped = result["rows"][8:10]
    assert compact["status"] == "ok" and compact["group_status"] == "duplicate_group"
    assert grouped["status"] != "ok" and grouped["group_status"] == "duplicate_group"
    compact["group_status"] = "ok"
    with pytest.raises(ValueError, match="group status differs"):
        audit._verify_public(result, *context)
    compact["group_status"] = "duplicate_group"
    grouped.update(
        status="ok",
        group_status="ok",
        core=deepcopy(compact["core"]),
        cues=deepcopy(compact["cues"]),
    )
    with pytest.raises(ValueError, match="group status differs"):
        audit._verify_public(result, *context)


@pytest.mark.parametrize(
    "field,key,value",
    [
        ("core", "start", False),
        ("core", "end", 9999),
        ("core", "quote", "만든 내용"),
        ("cue", "kind", "wrong"),
        ("cue", "relation", "wrong"),
        ("cue", "group_id", "G999"),
    ],
)
def test_source_provenance_and_wire_labels_strict(synthetic, field, key, value):
    _, result, context = synthetic
    row = _ok(result, "grouped")
    span = row["core"] if field == "core" else row["cues"][0]
    span[key] = value
    with pytest.raises(
        ValueError, match="span fields|span coordinates|visible inventory|group status differs"
    ):
        audit._verify_public(result, *context)


def test_truncated_candidate_cannot_enter_successful_grouped_row(synthetic):
    _, result, context = synthetic
    selected = context[3]
    row = _ok(result, "grouped")
    inv = selected[row["item_id"]].inventory
    candidate = inv.generated_cues[len(inv.cues)]
    row["cues"] = [
        {
            "clause_index": candidate.clause_index,
            "start": candidate.start,
            "end": candidate.end,
            "quote": candidate.quote,
            "kind": "negation",
            "relation": "other_event",
        }
    ]
    with pytest.raises(ValueError, match="visible inventory"):
        audit._verify_public(result, *context)


def test_transport_and_length_require_not_evaluated(synthetic):
    _, result, context = synthetic
    result["rows"][1]["group_status"] = "decode_invalid"
    with pytest.raises(ValueError, match="length failure"):
        audit._verify_public(result, *context)
    result["rows"][1]["group_status"] = "not_evaluated"
    result["rows"][2]["group_status"] = "ok"
    with pytest.raises(ValueError, match="transport evidence"):
        audit._verify_public(result, *context)


def test_plan_order_and_summary_mutations(synthetic):
    _, result, context = synthetic
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    with pytest.raises(ValueError, match="row metadata"):
        audit._verify_public(result, *context)
    result["rows"][0], result["rows"][1] = result["rows"][1], result["rows"][0]
    result["summary"]["compact"]["occurrence"]["fresh"]["item_count"] = 0
    with pytest.raises(ValueError, match="summary differs"):
        audit._verify_public(result, *context)


def test_coverage_regeneration_rejects_tampered_config(synthetic, tmp_path, monkeypatch):
    _, _, context = synthetic
    value = json.loads(runner.COVERAGE.read_bytes())
    value["selected_config"] = "original_rank_e8_c16"
    monkeypatch.setattr(runner, "COVERAGE", _save(tmp_path, value))
    with pytest.raises(ValueError, match="coverage or inventory"):
        audit._regenerate_coverage(context[2])


def test_independent_wire_schema_detects_altered_grouped_builder(synthetic, monkeypatch):
    original = audit.group_ids.build_request

    def changed(arm, *args):
        messages, fmt = original(arm, *args)
        if arm == "grouped":
            fmt["schema"]["properties"]["cues"]["items"]["required"].remove("group_id")
        return messages, fmt

    monkeypatch.setattr(audit.group_ids, "build_request", changed)
    with pytest.raises(ValueError, match="wire request"):
        audit._context()


def test_private_hash_mismatch_detected_only_with_original_bytes(synthetic, tmp_path):
    private, result, _ = synthetic
    result["rows"][0]["evidence_sha256"] = "0" * 64
    path = _save(tmp_path, result)
    assert not audit.audit(path)["private_replay_verified"]
    with pytest.raises(ValueError, match="private replay"):
        audit.audit(path, private_dir=private)


def test_private_replay_reads_same_bytes_and_never_remeasures(synthetic, tmp_path, monkeypatch):
    private, result, _ = synthetic
    path = _save(tmp_path, result)
    read_bytes, read_text, counts = Path.read_bytes, Path.read_text, Counter()

    def counted_bytes(source):
        if source.parent == private:
            counts[source.name] += 1
        return read_bytes(source)

    def counted_text(source, *args, **kwargs):
        if source.parent == private:
            pytest.fail("private hash and parsing must use same bytes")
        return read_text(source, *args, **kwargs)

    def forbidden(*_args, **_kwargs):
        pytest.fail("offline audit cannot remeasure historical runtime")

    monkeypatch.setattr(Path, "read_bytes", counted_bytes)
    monkeypatch.setattr(Path, "read_text", counted_text)
    monkeypatch.setattr(runner.sparse, "preflight", forbidden)
    monkeypatch.setattr(runner.session.previous, "attempt", forbidden)
    monkeypatch.setattr(runner.base.runtime, "runtime_check", forbidden)
    monkeypatch.setattr(runner.base.prior, "model_identity", forbidden)
    monkeypatch.setattr(runner.base, "_attest", forbidden)
    report = audit.audit(path, private_dir=private)
    assert report["private_replay_verified"]
    assert (
        "does not retokenize, remeasure latency or independently attest historical runtime"
        in report["public_evidence_scope"]
    )
    assert counts == dict.fromkeys(
        ["start.json", "warmup.json", "finish.json", *(f"{n:03}.json" for n in range(1, 53))], 1
    )


def test_actual_frozen_pruning_artifact_regression():
    path = runner.base.BASE / "results/as-safety-negation-scope-pruning-development.v1.json"
    report = audit.audit(path)
    assert (
        report["protocol_sha256"]
        == "34fe1443ac3e21fd946e896cfa73a5c7b7ac0b6f053acef0668d1a7a85164ab0"
    )
    assert (
        report["public_result_sha256"]
        == "af4713d807dfe134246fdf9725a43a82d065b2c090027aa587ecfa64d7bb9aeb"
    )
    assert (
        report["summary_sha256"]
        == "4cf7e33af0282a8b0c5b764b985ccb0444d3ef728f275fb7d42300a90c7e3643"
    )
    assert (
        report["coverage_sha256"]
        == "1d7588b0c6135059e5f27d04b3d3d218105e4c5a6979c80ca08e338fca08b1ec"
    )
    assert report["previous_wide_result_sha256"] == audit.WIDE_SHA
    assert report["previous_wide_protocol_sha256"] == audit.WIDE_PROTOCOL_SHA
    assert report["previous_scalar_result_sha256"] == audit.SCALAR_SHA
    assert report["cohort_count"] == 26
    assert report["attempted_calls"] == report["planned_calls"] == 52
    assert report["private_replay_verified"] is False
    assert report["status_counts_by_arm"] == {
        "compact": {"ok": 26},
        "grouped": {"ok": 20, "scope_cue_duplicate": 3, "scope_cue_id_invalid": 3},
    }
    assert report["group_status_counts_by_arm"] == {
        "compact": {"duplicate_group": 16, "ok": 10},
        "grouped": {"cue_group_mismatch": 3, "duplicate_group": 3, "ok": 20},
    }
    result = json.loads(path.read_bytes())
    assert [
        (r["item_id"], r["arm"], r["status"], r["group_status"])
        for r in result["rows"]
        if r["status"] != "ok"
    ] == [
        ("NG02-E1", "grouped", "scope_cue_id_invalid", "cue_group_mismatch"),
        ("NG03-E1", "grouped", "scope_cue_id_invalid", "cue_group_mismatch"),
        ("NG04-E2", "grouped", "scope_cue_duplicate", "duplicate_group"),
        ("NG06-E1", "grouped", "scope_cue_duplicate", "duplicate_group"),
        ("NG14-E1", "grouped", "scope_cue_id_invalid", "cue_group_mismatch"),
        ("NG17-E1", "grouped", "scope_cue_duplicate", "duplicate_group"),
    ]
    coverage = json.loads(runner.COVERAGE.read_bytes())["summary"]["modes"]
    for mode, core, cues, joint, feasible, budgets in (
        ("wide", (20, 0, 2), (18, 2, 0), 19, None, (688, 1755)),
        ("original_rank_e8_c16", (19, 1, 2), (14, 6, 0), 15, 15, (176, 352)),
        ("original_rank_e16_c32", (19, 1, 2), (14, 6, 0), 15, 15, (352, 704)),
        ("cue_aware_grouping_e8_c16", (19, 1, 2), (20, 0, 0), 19, 19, (176, 352)),
        ("cue_aware_grouping_e16_c32", (19, 1, 2), (20, 0, 0), 19, 19, (352, 704)),
    ):
        fresh = coverage[mode]["fresh"]
        for role, counts in (("core", core), ("cue_instances", cues)):
            assert fresh[role]["status_counts"] == dict(
                zip(("available", "truncated", "not_generated"), counts, strict=True)
            )
        assert fresh["all_required"]["event"]["retained_all_required"]["numerator"] == joint
        if feasible is None:
            assert fresh["group_feasibility"] is None
        else:
            assert (
                fresh["group_feasibility"]["joint_retained_all_required_group_feasible"][
                    "numerator"
                ]
                == feasible
            )
        counts = fresh["candidate_counts"]["per_event_request"]
        assert (counts["core"]["retained"]["total"], counts["cues"]["retained"]["total"]) == budgets
    for (
        arm,
        metrics,
        duplicates,
        excess,
        wrong_labels,
        fresh_nonoccur,
        fresh_corrected,
        history_corrected,
    ) in (
        (
            "compact",
            ((2, 20, 20), (5, 103, 15), (1, 107, 19)),
            14,
            48,
            4,
            3,
            ["NG03-E1", "NG09-E1"],
            ["SO026"],
        ),
        ("grouped", ((2, 14, 20), (2, 38, 18), (1, 39, 19)), 3, 0, 1, 2, ["NG02-E2"], []),
    ):
        summary = result["summary"][arm]
        groups = summary["selection_groups"]["fresh"]
        selection = summary["selection_groups"]["selection"]["fresh"]
        assert groups["duplicate_group_attempt_rows"] == duplicates
        assert groups["normalized_duplicate_group_excess_count"] == excess
        assert groups["normalized_selected_cue_counts"]["total"] == (
            108 if arm == "compact" else 40
        )
        assert groups["normalized_no_cue_control_counts"]["total"] == (
            10 if arm == "compact" else 3
        )
        assert groups["other_event"]["other_event_false_apply_exact_rate"]["numerator"] == (
            2 if arm == "compact" else 1
        )
        assert groups["other_event"]["other_event_false_apply_overlap_rate"]["numerator"] == (
            6 if arm == "compact" else 4
        )
        for role, (tp, fp, fn) in zip(
            ("core", "cue_instances", "typed_edges"), metrics, strict=True
        ):
            exact = selection[role]["unconditional_exact"]
            assert (exact["true_positive"], exact["false_positive"], exact["false_negative"]) == (
                tp,
                fp,
                fn,
            )
        assert selection["cue_selected_wrong_label_count"] == wrong_labels
        assert selection["full_structure_exact_accuracy"]["numerator"] == 0
        assert selection["no_cue_accuracy"]["numerator"] == 0
        fresh = summary["occurrence"]["fresh"]
        historical = summary["occurrence"]["historical_regression"]
        matrix = fresh["scope_combined"]["metrics"]["confusion"]
        assert matrix == {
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
                "observed": 8 - fresh_nonoccur,
                "uncertain": 3,
                "nonoccurring": fresh_nonoccur,
                "abstain": 0,
                "invalid": 0,
            },
        }
        assert fresh["scope_combined"]["observed_state_miss_rate"]["numerator"] == 0
        assert fresh["scope_combined"]["observed_state_miss_rate"]["denominator"] == 9
        for cohort, corrected in ((fresh, fresh_corrected), (historical, history_corrected)):
            paired = cohort["paired"]
            assert paired["improved_count"] == paired["changed_count"] == len(corrected)
            assert paired["improved_ids"] == paired["changed_ids"] == corrected
            assert paired["regressed_count"] == 0
            assert paired["regressed_ids"] == []
        assert historical["item_count"] == 4 and historical["source_case_count"] == 2
        assert historical["scope_combined"]["metrics"]["confusion"]["nonoccurring"] == {
            "observed": 4 - len(history_corrected),
            "uncertain": 0,
            "nonoccurring": len(history_corrected),
            "abstain": 0,
            "invalid": 0,
        }
