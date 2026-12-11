"""Synthetic frozen evidence, public audit and dependency mutation checks.

No network, Docker or actual completion calls run in these tests. A synthetic
protocol hash is used only during private/stage fixture creation; the real
published artifact regression always uses the committed protocol.
"""

import json
from copy import deepcopy
from itertools import combinations

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from experiments.as_safety_v2.staged_grouping import group_candidates
from scripts import audit_as_safety_sparse_ablation as auditor
from scripts import run_as_safety_sparse_ablation as runner


def _position(c):
    return c.clause_index, c.start, c.end


def _event(candidate):
    return {"event_id": candidate.id, "occurrence": "observed"}


def _record(spec, message, lattice, gate, case_index):
    messages, schema, allowed, skip = runner.request_for(spec, message, lattice, gate)
    stage = spec["stage"]
    dep = gate["evidence_sha256"] if stage.startswith("filtered_") else None
    if skip:
        return {"kind": "skip", "dependency_sha256": dep, "reason": skip}
    groups = group_candidates(lattice)
    active = [g for g in groups if allowed is None or g.id in allowed]
    finish, transport = "stop", None
    if stage == "gate":
        if case_index == 0:
            raw = json.dumps({g.id: "ordinary" for g in groups})
        elif case_index == 1:
            raw = " \n\t "
        else:
            raw = json.dumps(
                {
                    g.id: ("abstain" if i == 0 else "ordinary" if i == 1 else "event")
                    for i, g in enumerate(groups)
                }
            )
    else:
        raw = json.dumps({"decision": "select", "events": [_event(active[0].candidates[0])]})
        if case_index == 0:
            selected = sorted([g.candidates[0] for g in active[:4]], key=_position)
            assert len(selected) == 4
            raw = json.dumps({"decision": "select", "events": [_event(c) for c in selected]})
        elif case_index == 1:
            if stage == "flat_uncapped":
                finish = "length"
            elif stage == "flat_capped":
                raw, finish, transport = None, "transport_error", "http_error"
        elif case_index == 2 and stage == "filtered_uncapped":
            excluded = next(g for g in groups if g.id not in allowed)
            raw = json.dumps({"decision": "select", "events": [_event(excluded.candidates[0])]})
        elif case_index == 3 and stage == "flat_uncapped":
            selected = sorted([g.candidates[0] for g in active[:2]], key=_position, reverse=True)
            raw = json.dumps({"decision": "select", "events": [_event(c) for c in selected]})
        elif case_index == 4 and stage == "flat_uncapped":
            c = active[0].candidates[0]
            raw = json.dumps({"decision": "select", "events": [_event(c), _event(c)]})
        elif case_index == 5 and stage == "flat_uncapped":
            raw = json.dumps(
                {"decision": "select", "events": [{"event_id": "P999", "occurrence": "observed"}]}
            )
        elif case_index == 6 and stage == "flat_uncapped":
            raw = json.dumps({"decision": "no_event", "events": []})
        elif case_index == 7 and stage == "flat_uncapped":
            raw = json.dumps({"decision": "abstain", "events": []})
    return {
        "kind": "call",
        "dependency_sha256": dep,
        "request_sha256": runner.base.digest([messages, schema]),
        "input_tokens": 200,
        "evidence": {
            "raw": raw,
            "finish_reason": finish,
            "transport_error": transport,
            "elapsed_seconds": 1.0 + case_index / 100,
        },
    }


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    root = tmp_path_factory.mktemp("sparse-ablation")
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
    gate = None
    calls = 0
    for index, (spec, message, lattice) in enumerate(runner.plan(), 1):
        record = _record(spec, message, lattice, gate, (index - 1) // 5)
        digest = private_write(private, f"{index:03}.json", record)
        row = runner.interpret(spec, message, lattice, gate, record, digest)
        if spec["stage"] == "gate":
            gate = row
        calls += int(row["kind"] == "call")
    private_write(
        private,
        "finish.json",
        {"attempted_slots": 180, "completion_calls": calls, "runtime": runtime},
    )
    # Replay fixture raw records with their own protocol; no production data or
    # committed model response is modified. Actual-artifact test below uses
    # real runner.check, not this narrowly scoped test stand-in.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "PROTOCOL", protocol)
        patch.setattr(runner, "check", lambda: protocol_sha)
        result = runner.replay(private)
    assert result["complete"] is True
    assert calls == 176
    assert {row["status"] for row in result["stages"]} >= {
        "events_invalid",
        "selection_count_invalid",
        "candidate_group_excluded",
        "selection_order_invalid",
        "selection_group_duplicate",
        "candidate_id_invalid",
        "finish_reason:length",
        "transport:http_error",
        "invalid_json",
        "gate:invalid_json",
        "ok",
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


def _find(result, *, stage=None, status=None, kind=None):
    return next(
        row
        for row in result["stages"]
        if (stage is None or row["stage"] == stage)
        and (status is None or row["status"] == status)
        and (kind is None or row["kind"] == kind)
    )


def _recompose(result):
    cases, lattices, semantic = runner.previous.inputs()
    rows = runner.compose(result["stages"])
    result["rows"] = rows
    result["summary"] = auditor.summarize(
        cases,
        semantic,
        rows,
        allowed_coordinates={cid: runner.coordinates(lattice) for cid, lattice in lattices.items()},
        group_coordinates={
            cid: runner.group_coordinates(lattice) for cid, lattice in lattices.items()
        },
    )


def test_public_and_private_replay_exact(tmp_path, synthetic):
    private, result = synthetic
    path = _save(tmp_path, result)
    public = auditor.audit(path)
    verified = auditor.audit(path, private_dir=private)
    assert public["private_replay_verified"] is False
    assert public["reviewed_private_replay_verified"] is False
    assert verified == {
        **public,
        "private_replay_verified": True,
        "reviewed_private_replay_verified": True,
    }
    assert (verified["case_count"], verified["reference_count"]) == (36, 23)
    assert (verified["stage_count"], verified["logical_row_count"]) == (180, 144)
    assert verified["completion_calls"] == 176 and verified["skipped_slots"] == 4
    assert verified["skip_reasons"] == {"all_groups_ordinary": 2, "gate_error": 2}
    assert verified["reviewed_summary_reproduced"] is True
    assert "not authenticated model text" in verified["public_raw_diagnostics_scope"]
    contrasts = verified["request_contrast_counts"]
    assert contrasts["flat_uncapped->flat_capped"] == {
        "both_called": 36,
        "one_or_both_skipped": 0,
        "identical_requests": 2,
        "distinct_requests": 34,
    }
    assert contrasts["filtered_uncapped->filtered_capped"]["both_called"] == 34
    assert contrasts["filtered_uncapped->filtered_capped"]["one_or_both_skipped"] == 2
    assert all(
        contrast["both_called"] == contrast["identical_requests"] + contrast["distinct_requests"]
        and contrast["both_called"] + contrast["one_or_both_skipped"] == 36
        for contrast in contrasts.values()
    )
    # The two treatments see the exact same retained groups and gate digest.
    for first, second in zip(result["rows"][2::4], result["rows"][3::4], strict=True):
        assert first["retained_coordinates"] == second["retained_coordinates"]
    assert verified["status_counts_by_stage"]["flat_uncapped"]["events_invalid"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("complete", False),
        ("runtime_final_attested", False),
        ("attempted_slots", True),
        ("planned_slots", 179),
        ("completion_calls", 177),
        ("model_sha256", "0" * 64),
    ],
)
def test_public_header_and_actual_physical_calls(tmp_path, synthetic, field, value):
    _, result = synthetic
    result[field] = value
    with pytest.raises(ValueError):
        auditor.audit(_save(tmp_path, result))


def test_missing_or_reordered_slot_rejected(tmp_path, synthetic):
    _, result = synthetic
    original = deepcopy(result["stages"])
    result["stages"] = original[:-1]
    with pytest.raises(ValueError, match="coverage"):
        auditor.audit(_save(tmp_path, result))
    result["stages"] = original
    result["stages"][0], result["stages"][1] = result["stages"][1], result["stages"][0]
    with pytest.raises(ValueError, match="stage fields"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_sha256", "a" * 64),
        ("dependency_sha256", "b" * 64),
        ("allowed_groups", []),
        ("input_tokens", True),
        ("input_tokens", 4096),
        ("elapsed_seconds", 1e308),
        ("evidence_sha256", "not-a-digest"),
    ],
)
def test_filtered_call_metadata_mutations(tmp_path, synthetic, field, value):
    _, result = synthetic
    stage = _find(result, stage="filtered_capped", kind="call")
    stage[field] = value
    with pytest.raises(ValueError):
        auditor.audit(_save(tmp_path, result))


def test_gate_abstain_cannot_be_removed(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, stage="filtered_capped", kind="call")
    gate = next(
        row
        for row in result["stages"]
        if row["stage"] == "gate" and row["case_id"] == stage["case_id"]
    )
    group = next(gid for gid, state in gate["decisions"].items() if state == "abstain")
    stage["allowed_groups"].remove(group)
    with pytest.raises(ValueError, match="retained groups"):
        auditor.audit(_save(tmp_path, result))


def test_gate_missing_group_key(tmp_path, synthetic):
    _, result = synthetic
    gate = _find(result, stage="gate", status="ok")
    gate["decisions"].pop(next(iter(gate["decisions"])))
    with pytest.raises(ValueError, match="gate choices"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("invalid", ["no_event", " \t\n ", None])
def test_public_gate_invalid_enum_and_whitespace_rejected_before_summary(
    tmp_path, synthetic, invalid
):
    _, result = synthetic
    gate = _find(result, stage="gate", status="ok")
    gate["decisions"][next(iter(gate["decisions"]))] = invalid
    with pytest.raises(ValueError, match="gate choices"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("location", ["group", "stage"])
def test_public_gate_unknown_fields_rejected_before_summary(tmp_path, synthetic, location):
    _, result = synthetic
    gate = _find(result, stage="gate", status="ok")
    if location == "group":
        gate["decisions"]["G999"] = "event"
        expected = "gate choices"
    else:
        gate["unknown_field"] = "ignored?"
        expected = "stage fields"
    with pytest.raises(ValueError, match=expected):
        auditor.audit(_save(tmp_path, result))


def test_skip_cannot_claim_abstain_or_unrelated_digest(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, stage="filtered_capped", kind="skip", status="ok")
    stage["evidence_sha256"] = "a" * 64
    with pytest.raises(ValueError, match="skip record"):
        auditor.audit(_save(tmp_path, result))
    stage["evidence_sha256"] = runner.base.sha(
        auditor.private_bytes(
            {
                "kind": "skip",
                "dependency_sha256": stage["dependency_sha256"],
                "reason": stage["skip_reason"],
            }
        )
    )
    stage["decision"] = "abstain"
    stage["abstained"] = True
    with pytest.raises(ValueError, match="skipped selection decision"):
        auditor.audit(_save(tmp_path, result))


def test_sparse_valid_over_cap_is_not_common_approved(tmp_path, synthetic):
    _, result = synthetic
    uncapped = _find(result, stage="flat_uncapped", status="events_invalid")
    assert len(uncapped["raw_coordinates"]) == 4 and uncapped["selection_valid"] is True
    uncapped["status"] = "ok"
    uncapped["abstained"] = False
    with pytest.raises(ValueError, match="common approval status"):
        auditor.audit(_save(tmp_path, result))
    uncapped["status"] = "events_invalid"
    uncapped["abstained"] = None
    capped = _find(result, stage="flat_capped", status="selection_count_invalid")
    capped["selection_valid"] = True
    capped["decision"] = "select"
    capped["status"] = "events_invalid"
    with pytest.raises(ValueError, match="sparse-valid decision"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize(
    "status",
    [
        "selection_decision_conflict",
        "event_fields_invalid",
        "candidate_group_excluded",
        "occurrence_invalid",
        "selection_group_duplicate",
        "selection_order_invalid",
    ],
)
def test_over_limit_raw_array_cannot_report_later_validation_failure(tmp_path, synthetic, status):
    _, result = synthetic
    if status == "candidate_group_excluded":
        stage = _find(result, stage="filtered_capped", kind="call")
        _, lattices, _ = runner.previous.inputs()
        lattice = lattices[stage["case_id"]]
        excluded = next(g for g in group_candidates(lattice) if g.id not in stage["allowed_groups"])
        stage.update(
            raw_coordinates=[list(_position(excluded.candidates[0]))] * 4,
            predictions=[],
            selection_valid=False,
            decision=None,
            abstained=None,
        )
    else:
        stage = _find(result, stage="flat_capped", status="selection_count_invalid")
    assert len(stage["raw_coordinates"]) == 4
    # Satisfy geometry checks for duplicate, order and excluded-group
    # statuses wherever possible: the known array size is still conclusive.
    stage["raw_coordinates"][-1] = stage["raw_coordinates"][0]
    stage["status"] = status
    with pytest.raises(ValueError, match="sparse failure contradicts available raw geometry"):
        auditor.audit(_save(tmp_path, result))


@pytest.mark.parametrize("status", ["selection_fields_invalid", "selection_decision_invalid"])
def test_over_limit_raw_array_can_report_earlier_validation_failure(tmp_path, synthetic, status):
    _, result = synthetic
    stage = _find(result, stage="flat_capped", status="selection_count_invalid")
    stage["status"] = status
    _recompose(result)
    report = auditor.audit(_save(tmp_path, result))
    assert report["status_counts_by_stage"]["flat_capped"][status] == 1


def test_removed_geometry_cannot_be_approved(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, status="candidate_group_excluded")
    stage.update(selection_valid=True, status="ok", decision="select", abstained=False)
    stage["predictions"] = [
        dict(
            zip(("clause_index", "start", "end"), stage["raw_coordinates"][0], strict=True),
            occurrence="observed",
        )
    ]
    with pytest.raises(ValueError, match="coordinate outside frozen visible/retained"):
        auditor.audit(_save(tmp_path, result))


def test_raw_selection_failure_cannot_claim_known_coordinate_for_unknown_ID(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, status="candidate_id_invalid")
    cases, lattices, _ = runner.previous.inputs()
    del cases
    stage["raw_coordinates"] = [runner.coordinates(lattices[stage["case_id"]])[0]]
    with pytest.raises(ValueError, match="invalid candidate failure contains raw geometry"):
        auditor.audit(_save(tmp_path, result))


def test_sparse_order_and_group_duplicate_failures_rejected_if_claimed_valid(tmp_path, synthetic):
    _, result = synthetic
    for code in ("selection_order_invalid", "selection_group_duplicate"):
        stage = _find(result, status=code)
        forged = deepcopy(stage)
        forged.update(status="event_order_invalid", selection_valid=True, decision="select")
        with pytest.raises(ValueError, match="sparse-valid decision"):
            _, message, lattice = next(
                (spec, message, lattice)
                for spec, message, lattice in runner.plan()
                if spec["stage"] == stage["stage"] and spec["case_id"] == stage["case_id"]
            )
            auditor._verify_selection(forged, group_candidates(lattice), None, None)


def test_distinct_group_overlap_violates_common_contract(synthetic):
    _, result = synthetic
    stage = _find(result, stage="flat_uncapped", status="ok")
    for spec, _message, lattice in runner.plan():
        if spec["stage"] != "flat_uncapped":
            continue
        groups = group_candidates(lattice)
        pairs = (
            (left, right)
            for g, h in combinations(groups, 2)
            for left in g.candidates
            for right in h.candidates
            if left.clause_index == right.clause_index
            and max(left.start, right.start) < min(left.end, right.end)
        )
        pair = next(pairs, None)
        if pair is not None:
            break
    assert pair is not None
    raw = [list(_position(c)) for c in sorted(pair, key=_position)]
    stage.update(
        status="event_order_invalid",
        raw_coordinates=raw,
        selection_valid=True,
        decision="select",
        predictions=[],
        abstained=None,
    )
    auditor._verify_selection(stage, groups, None, None)  # correctly rejected raw selection
    stage["status"] = "ok"
    with pytest.raises(ValueError, match="common approval status"):
        auditor._verify_selection(stage, groups, None, None)


def test_model_abstain_needs_empty_selection(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, stage="flat_capped", status="ok", kind="call")
    assert stage["raw_coordinates"]
    stage.update(decision="abstain", abstained=True)
    with pytest.raises(ValueError, match="sparse-valid decision"):
        auditor.audit(_save(tmp_path, result))


def test_fatal_transport_cannot_precede_more_slots(tmp_path, synthetic):
    _, result = synthetic
    stage = _find(result, status="transport:http_error")
    stage.update(transport_error="timeout", status="transport:timeout")
    with pytest.raises(ValueError, match="stop policy"):
        auditor.audit(_save(tmp_path, result))


def test_reviewed_complete_public_audit_rejects_final_slot_fatal_transport(tmp_path, synthetic):
    _, result = synthetic
    stage = result["stages"][-1]
    assert stage["kind"] == "call"
    stage.update(
        transport_error="timeout",
        finish_reason="transport_error",
        status="transport:timeout",
        selection_valid=False,
        predictions=[],
        raw_coordinates=[],
        decision=None,
        abstained=None,
    )
    _recompose(result)
    # The original byte-pinned replay regarded an attempted final slot as
    # complete. The review supplement deliberately does not certify it.
    with pytest.raises(ValueError, match="stop policy"):
        auditor.audit(_save(tmp_path, result))


def test_public_composition_and_summary_are_exact(tmp_path, synthetic):
    _, result = synthetic
    result["rows"][0]["calls"] += 1
    with pytest.raises(ValueError, match="logical arm composition"):
        auditor.audit(_save(tmp_path, result))
    _recompose(result)
    result["summary"]["not_real_metric"] = 1
    with pytest.raises(ValueError, match="recomputed summary"):
        auditor.audit(_save(tmp_path, result))


def test_reviewed_scoring_must_preserve_frozen_summary_bytes(tmp_path, synthetic, monkeypatch):
    _, result = synthetic
    original = auditor.summarize_reviewed

    def changed_summary(*args, **kwargs):
        summary = original(*args, **kwargs)
        summary["reference_count"] += 1
        return summary

    monkeypatch.setattr(auditor, "summarize_reviewed", changed_summary)
    with pytest.raises(ValueError, match="reviewed summary differs"):
        auditor.audit(_save(tmp_path, result))


def test_coherent_forged_public_latency_not_verified_by_private_evidence(tmp_path, synthetic):
    private, result = synthetic
    stage = _find(result, stage="flat_capped", kind="call")
    stage["elapsed_seconds"] += 0.5
    _recompose(result)
    path = _save(tmp_path, result)
    assert auditor.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="private replay and public result bytes differ"):
        auditor.audit(path, private_dir=private)


def test_reviewed_private_replay_must_preserve_frozen_bytes(tmp_path, synthetic, monkeypatch):
    private, result = synthetic
    original = auditor.replay_reviewed.replay

    def changed_result(*args, **kwargs):
        replayed = original(*args, **kwargs)
        replayed["summary"]["reference_count"] += 1
        return replayed

    monkeypatch.setattr(auditor.replay_reviewed, "replay", changed_result)
    with pytest.raises(ValueError, match="reviewed private replay"):
        auditor.audit(_save(tmp_path, result), private_dir=private)


def test_actual_public_artifact_reproduces_locked_experiment_without_private_evidence():
    result = runner.base.BASE / "results" / "as-safety-sparse-ablation-development.v1.json"
    report = auditor.audit(result)
    assert (
        report["protocol_sha256"]
        == "d1dcacce11d769c495758a0062a44599166280ebf0b4d0c002728cfca5200426"
    )
    assert (
        report["public_result_sha256"]
        == "f4336cccb5d8d3a48b5d5321b42d48bf8e17772769d6c8e3480450f36b8fb287"
    )
    assert (
        report["summary_sha256"]
        == "aa346f8066516a65868a1d063eca1f00ac7b894adae92096f5c5b3ca7d18a98a"
    )
    assert report["case_count"] == 36
    assert report["reference_count"] == 23
    assert report["stage_count"] == 180
    assert report["logical_row_count"] == 144
    assert report["completion_calls"] == 180
    assert report["skipped_slots"] == 0
    assert report["reviewed_summary_reproduced"] is True
    assert report["skip_reasons"] == {}
    assert report["private_replay_verified"] is False
    assert report["reviewed_private_replay_verified"] is False
    assert report["status_counts_by_stage"] == {
        "gate": {"ok": 36},
        "flat_uncapped": {"event_order_invalid": 1, "ok": 28, "selection_group_duplicate": 7},
        "flat_capped": {"event_order_invalid": 1, "ok": 28, "selection_group_duplicate": 7},
        "filtered_uncapped": {"event_order_invalid": 3, "ok": 27, "selection_group_duplicate": 6},
        "filtered_capped": {"event_order_invalid": 3, "ok": 27, "selection_group_duplicate": 6},
    }
    assert {
        arm: (count["identical_requests"], count["distinct_requests"])
        for arm, count in report["request_contrast_counts"].items()
    } == {
        "flat_uncapped->flat_capped": (2, 34),
        "filtered_uncapped->filtered_capped": (14, 22),
        "flat_uncapped->filtered_uncapped": (2, 34),
        "flat_capped->filtered_capped": (2, 34),
    }
    published = json.loads(result.read_bytes())
    summary = published["summary"]
    arms = [summary["arms"][arm] for arm in runner.ARMS]
    assert [arm["strict"]["matched_reference_count"] for arm in arms] == [1, 1, 2, 2]
    assert [arm["strict"]["prediction_count"] for arm in arms] == [32, 32, 30, 30]
    assert [arm["semantic"]["matched_reference_count"] for arm in arms] == [5, 5, 6, 6]
    assert [arm["raw"]["count"] for arm in arms] == [72, 52, 54, 49]
    assert [arm["raw"]["over_cap_cases"] for arm in arms] == [3, 0, 1, 0]
    assert [arm["raw"]["distinct_overlap_pairs"] for arm in arms] == [99, 16, 19, 11]
    assert [arm["no_reference"]["raw_nonempty_rate"]["numerator"] for arm in arms] == [13] * 4
    assert [arm["no_reference"]["approved_nonempty_rate"]["numerator"] for arm in arms] == [9] * 4
    for arm in arms:
        assert arm["abstention"]["valid_deliberate_abstention_rate_all_inputs"]["numerator"] == 0
        nonoccurring = arm["occurrence_strata"]["nonoccurring"]
        assert nonoccurring["retained_strict_matched"] == 5
        assert nonoccurring["strict_occurrence_correct"] == 0
    assert [arm["occurrence_strata"]["nonoccurring"]["strict_matched"] for arm in arms] == [
        1,
        1,
        0,
        0,
    ]
    for arm in arms[2:]:
        assert arm["gate"]["retained_candidate_count"] == 581
        assert arm["gate"]["decoded_group_decision_counts"] == {
            "abstain": 80,
            "event": 85,
            "ordinary": 153,
        }
    # Equal aggregates alone would not prove per-case approval invariance.
    # Both cap contrasts preserve every approved occurrence as well as the
    # validation status and abstention, yet change some rejected/raw output.
    by_key = {(row["case_id"], row["arm"]): row for row in published["rows"]}
    case_ids = {key[0] for key in by_key}
    approved_fields = ("status", "predictions", "decision", "abstained", "selection_valid")
    for left, right, expected_raw_diff in (
        ("flat_uncapped", "flat_capped", 3),
        ("filtered_uncapped", "filtered_capped", 2),
    ):
        pairs = [(by_key[cid, left], by_key[cid, right]) for cid in case_ids]
        assert all(a[k] == b[k] for a, b in pairs for k in approved_fields)
        assert (
            sum(a["raw_coordinates"] != b["raw_coordinates"] for a, b in pairs) == expected_raw_diff
        )
