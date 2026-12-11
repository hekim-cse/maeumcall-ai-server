"""Synthetic evidence and mutation checks; never invoke local inference."""

import copy
import json

import pytest

from experiments.as_safety_v2.staged_grouping import group_candidates
from experiments.as_safety_v2.staged_scoring import summarize
from scripts import audit_as_safety_staged_ablation as audit
from scripts import run_as_safety_staged_ablation as runner


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    directory = tmp_path_factory.mktemp("staged-ablation") / "synthetic"
    directory.mkdir(mode=0o700)
    base = runner.base
    protocol = runner.check()
    planned = list(runner.requests())
    state = {"container_id": "synthetic", "started_at": "synthetic", "restart_count": 0}
    base._private_write(
        directory,
        "start.json",
        {"protocol_sha256": protocol, "model_sha256": base.MODELS["kanana"], "runtime": state},
    )
    base._private_write(
        directory,
        "preflight.json",
        [{**spec, "input_tokens": 200} for spec, *_ in planned],
    )
    base._private_write(
        directory,
        "warmup.json",
        {
            "request_sha256": base.digest(base._warmup_request()),
            "raw": '{"ready": true}',
            "finish_reason": "stop",
            "transport_error": None,
            "latency_ms": 1,
        },
    )
    for index, (spec, _, lattice, *_) in enumerate(planned, 1):
        stage = spec["stage"]
        if stage == "gate":
            # All gate paths are exercised, including bypass and ambiguity.
            payload = {"decision": ("event", "no_event", "abstain")[index % 3]}
        elif stage in {"flat", "grouped_multi"}:
            payload = {
                "events": [{"event_id": lattice.candidates[0].id, "occurrence": "observed"}],
                "overflow": False,
            }
        else:
            groups = group_candidates(lattice)
            payload = {
                group.id: None if stage == "grouped_single" else "NO_EVENT" for group in groups
            }
            payload[groups[0].id] = f"{groups[0].candidates[0].id}:uncertain"
            if stage == "explicit" and len(groups) > 1:
                payload[groups[1].id] = "ABSTAIN"
            payload["overflow"] = False
        event = {
            "request_sha256": spec["request_sha256"],
            "raw": json.dumps(payload),
            "finish_reason": "stop",
            "transport_error": None,
            "latency_ms": 1000 + index,
        }
        if index == 5:
            event.update(raw=None, finish_reason="transport_error", transport_error="http_error")
        if index == 10:
            event.update(finish_reason="length")
        if index == 15:
            event.update(raw="not json")
        if index == 20:
            event.update(raw=" \t\n")
        base._private_write(directory, f"{index:03}.json", event)
    base._private_write(directory, "finish.json", {"attempted_calls": 180, "runtime": state})
    result = runner.replay(directory)
    assert result["complete"] is True
    return directory, result


def _save(path, result):
    path.write_bytes(runner.base.bytes_json(result))
    return path


def _recompute(result):
    cases, lattices, semantic = runner.inputs()
    allowed = {
        cid: [(c.clause_index, c.start, c.end) for c in lattice.candidates]
        for cid, lattice in lattices.items()
    }
    result["logical_rows"] = runner.compose(result["stages"])
    result["summary"] = summarize(
        cases, semantic, result["logical_rows"], allowed_coordinates=allowed
    )


def test_public_and_private_replay_is_exact(evidence, tmp_path):
    private, result = evidence
    path = _save(tmp_path / "result.json", result)
    public = audit.audit(path)
    findings = audit.audit(path, private_dir=private)
    assert findings["private_replay_verified"] is True
    assert public["private_replay_verified"] is False
    assert findings["stage_count"] == 180
    assert findings["logical_row_count"] == 180
    assert findings["reference_count"] == 23
    assert findings["case_count"] == 36
    assert findings["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert findings["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))


@pytest.mark.parametrize(
    "mutation,match",
    [
        ("model", "identity/completion"),
        ("stage_order", "stage row"),
        ("extra_stage_key", "stage row"),
        ("request_hash", "stage row"),
        ("raw_sha", "stage row"),
        ("latency", "stage row"),
        ("preflight_length", "preflight coverage"),
        ("preflight_order", "preflight row"),
        ("preflight_bool", "preflight row"),
        ("preflight_context", "preflight row"),
        ("incomplete", "identity/completion"),
        ("impossible_transport", "transport failure"),
        ("continue_after_fatal", "stop policy"),
        ("finish", "completion finish"),
        ("logical", "logical arm composition"),
        ("summary", "recomputed summary"),
    ],
)
def test_tampered_public_result_rejected(evidence, tmp_path, mutation, match):
    result = copy.deepcopy(evidence[1])
    rows = result["stages"]
    preflight = result["preflight"]
    if mutation == "model":
        result["model_sha256"] = "0" * 64
    elif mutation == "stage_order":
        rows[0], rows[1] = rows[1], rows[0]
    elif mutation == "extra_stage_key":
        rows[0]["unapproved_field"] = True
    elif mutation == "request_hash":
        rows[0]["request_sha256"] = "0" * 64
    elif mutation == "raw_sha":
        rows[0]["raw_sha256"] = "xyz"
    elif mutation == "latency":
        rows[0]["elapsed_seconds"] = True
    elif mutation == "preflight_length":
        preflight.pop()
    elif mutation == "preflight_order":
        preflight[0], preflight[1] = preflight[1], preflight[0]
    elif mutation == "preflight_bool":
        preflight[0]["input_tokens"] = True
    elif mutation == "preflight_context":
        preflight[0]["input_tokens"] = 4096
    elif mutation == "incomplete":
        result["complete"] = False
    elif mutation in {"impossible_transport", "continue_after_fatal"}:
        code = "invented" if mutation == "impossible_transport" else "timeout"
        rows[0].update(
            transport_error=code, finish_reason="transport_error", status="transport:" + code
        )
    elif mutation == "finish":
        rows[0]["finish_reason"] = "unknown"
    elif mutation == "logical":
        result["logical_rows"][0]["calls"] = 999
    elif mutation == "summary":
        result["summary"]["reference_count"] += 1
    with pytest.raises(ValueError, match=match):
        audit.audit(_save(tmp_path / "tampered.json", result))


def test_public_replay_does_not_claim_private_attestation(evidence, tmp_path):
    private, original = evidence
    result = copy.deepcopy(original)
    # Arbitrary evidence digest with valid shape can't be certified without raw.
    result["stages"][0]["raw_sha256"] = "f" * 64
    path = _save(tmp_path / "changed.json", result)
    assert audit.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="private replay and public result bytes differ"):
        audit.audit(path, private_dir=private)


def test_recomputed_aggregate_cannot_hide_outside_candidate_or_wrong_group(evidence, tmp_path):
    result = copy.deepcopy(evidence[1])
    row = next(
        r for r in result["stages"] if r["stage"] == "grouped_single" and r["status"] == "ok"
    )
    _, lattices, _ = runner.inputs()
    groups = group_candidates(lattices[row["case_id"]])
    assert len(groups) > 1
    wrong = groups[1].candidates[0]
    # Replace both raw and approved and recompute all downstream scores.
    row["raw_coordinates"] = [[wrong.clause_index, wrong.start, wrong.end]]
    row["predictions"] = [
        {
            "clause_index": wrong.clause_index,
            "start": wrong.start,
            "end": wrong.end,
            "occurrence": "observed",
        }
    ]
    _recompute(result)
    with pytest.raises(ValueError, match="belongs to another group"):
        audit.audit(_save(tmp_path / "wrong-group.json", result))
    row["raw_coordinates"] = [[1, 999, 1000]]
    with pytest.raises(ValueError, match="outside frozen visible candidates"):
        audit.audit(_save(tmp_path / "bad-coordinate.json", result))


def test_gate_and_explicit_abstention_decisions_validated(evidence, tmp_path):
    result = copy.deepcopy(evidence[1])
    gate = next(r for r in result["stages"] if r["stage"] == "gate" and r["status"] == "ok")
    gate["abstained"] = not gate["abstained"]
    with pytest.raises(ValueError, match="gate decision differs"):
        audit.audit(_save(tmp_path / "gate.json", result))
    gate["abstained"] = not gate["abstained"]
    explicit = next(r for r in result["stages"] if r["stage"] == "explicit" and r["status"] == "ok")
    explicit["abstained"] = not explicit["abstained"]
    with pytest.raises(ValueError, match="group abstention differs"):
        audit.audit(_save(tmp_path / "explicit.json", result))


def test_duplicate_public_json_keys_or_noncanonical_bytes_rejected(evidence, tmp_path):
    result = evidence[1]
    path = tmp_path / "bad.json"
    path.write_text('{"complete": true, "complete": false}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate_key"):
        audit.audit(path)
    path.write_text(json.dumps(result), encoding="utf-8")
    with pytest.raises(ValueError, match="serialization differs"):
        audit.audit(path)


@pytest.mark.parametrize("stage", ["flat", "grouped_single"])
def test_failure_cannot_contradict_public_raw_geometry(evidence, tmp_path, stage):
    result = copy.deepcopy(evidence[1])
    row = next(r for r in result["stages"] if r["stage"] == stage and r["status"] == "ok")
    assert len(row["raw_coordinates"]) == 1
    # A single known valid coordinate cannot violate an array ordering check.
    row.update(status="event_order_invalid", predictions=[])
    _recompute(result)
    with pytest.raises(ValueError, match="failure disagrees with raw geometry"):
        audit.audit(_save(tmp_path / "invalid-order.json", result))


def test_standalone_diagnostic_counts_include_rejected_and_bypassed_rows():
    cases = [
        {
            "id": "a",
            "references": [
                {
                    "id": "r1",
                    "clause_index": 1,
                    "start": 0,
                    "end": 4,
                    "occurrence_status": "observed",
                }
            ],
        },
        {"id": "b", "references": []},
    ]
    rows = []
    for stage in runner.STAGES:
        for cid, latency in (("a", 1.0), ("b", 3.0)):
            gate = stage == "gate"
            groups = stage in {"grouped_single", "explicit"}
            rows.append(
                {
                    "stage": stage,
                    "case_id": cid,
                    "candidate_count": 5,
                    "group_count": 3,
                    "status": "ok" if gate else "event_order_invalid",
                    "gate_decision": ("event" if cid == "a" else "no_event") if gate else None,
                    "elapsed_seconds": latency,
                    "raw_coordinates": (
                        []
                        if gate
                        else ([[1, 0, 4], [1, 1, 4], [1, 0, 4]] if cid == "a" else [[1, 1, 3]])
                    ),
                    "group_choices": ["selected", "abstain", "no_event"] if groups else [],
                }
            )
    report = audit._standalone_diagnostics(rows, cases, [])
    assert report["scope"] == "post_hoc_raw_stage_diagnostics_not_approved_model_scores"
    flat = report["by_stage"]["flat"]
    raw = flat["raw_selection_diagnostics"]
    assert flat["http_latency_all_attempts"]["p50_seconds"] == 2.0
    assert flat["http_latency_all_attempts"]["p95_seconds"] == pytest.approx(2.9)
    assert raw["visible_candidate_count_total"] == 10
    assert raw["raw_selected_coordinate_count"] == 4
    assert raw["raw_nonempty_cases"] == 2
    assert raw["raw_repeated_coordinate_cases"] == 1
    assert raw["raw_repeated_coordinate_count"] == 1
    assert raw["raw_overlap_cases"] == 1
    assert raw["raw_distinct_overlap_pairs"] == 1
    assert raw["reference_count"] == 1
    assert raw["raw_exact_reference_hits"] == raw["raw_exact_hits_in_rejected_outputs"] == 1
    assert (
        raw["raw_reviewed_semantic_reference_hits"]
        == raw["raw_reviewed_semantic_hits_in_rejected_outputs"]
        == 1
    )
    assert raw["no_reference_cases"] == raw["no_reference_raw_nonempty_cases"] == 1
    assert report["by_stage"]["gate"]["raw_selection_diagnostics"] is None
    assert report["gate_by_reference_occurrence"]["observed"]["event"] == 1
    assert report["gate_by_reference_occurrence"]["none"]["no_event"] == 1
    assert report["gate_by_reference_occurrence"]["uncertain"]["case_count"] == 0
    assert report["by_stage"]["explicit"]["decoded_group_maps"] == {
        "case_count": 2,
        "choices_including_rejected_outputs": {
            "selected": 2,
            "implicit_none": 0,
            "no_event": 2,
            "abstain": 2,
        },
    }


def test_actual_published_result_recomputed_without_private_model_evidence():
    path = runner.base.BASE / "results/as-safety-staged-ablation-development.v1.json"
    report = audit.audit(path)
    assert report["private_replay_verified"] is False
    supplement = report["supplemental_review_metrics"]
    assert supplement["explicit_group_response_case_abstain_rate"] == {
        "numerator": 0,
        "denominator": 0,
        "ratio": None,
    }
    assert supplement["empty_common_valid_counts"]["flat->gated_grouped_multi"] == {
        side: {"strict_reference_count": 0, "semantic_prediction_count": 0}
        for side in ("left", "right")
    }
    assert (
        report["protocol_sha256"]
        == "a51d8e46cdffe901d09937696df1f275c17850edb6df050f1b189742e35d35c1"
    )
    assert (
        report["public_result_sha256"]
        == "72abae2af27dd3f1ca7e8c6e7bde011fd7dbe0cd8268989cf899b1a78fcd8388"
    )
    assert (
        report["summary_sha256"]
        == "cae664bd7d59ab28839056c384ce4fd6f84cffbfffae8a7a3d29ffa1dcb27164"
    )
    assert (
        report["case_count"],
        report["reference_count"],
        report["stage_count"],
        report["logical_row_count"],
    ) == (36, 23, 180, 180)
    assert report["status_counts_by_stage"] == {
        "flat": {"event_order_invalid": 35, "ok": 1},
        "gate": {"ok": 36},
        "grouped_multi": {"event_order_invalid": 36},
        "grouped_single": {"event_order_invalid": 2, "events_invalid": 32, "overflow_invalid": 2},
        "explicit": {"event_order_invalid": 1, "events_invalid": 34, "overflow_invalid": 1},
    }
    diagnostics = report["standalone_stage_diagnostics"]
    stages = diagnostics["by_stage"]
    metrics = (
        "raw_selected_coordinate_count",
        "raw_distinct_overlap_pairs",
        "raw_overlap_cases",
        "raw_exact_reference_hits",
        "raw_reviewed_semantic_reference_hits",
        "raw_exact_hits_in_rejected_outputs",
        "raw_reviewed_semantic_hits_in_rejected_outputs",
        "no_reference_raw_nonempty_cases",
    )
    assert {
        stage: tuple(stages[stage]["raw_selection_diagnostics"][key] for key in metrics)
        for stage in ("flat", "grouped_multi", "grouped_single", "explicit")
    } == {
        "flat": (108, 97, 35, 6, 7, 6, 7, 13),
        "grouped_multi": (108, 91, 36, 9, 12, 9, 12, 13),
        "grouped_single": (303, 791, 35, 12, 18, 12, 18, 12),
        "explicit": (300, 771, 36, 12, 17, 12, 17, 13),
    }
    assert diagnostics["gate_by_reference_occurrence"] == {
        "observed": {"case_count": 13, "event": 13, "no_event": 0, "abstain": 0, "unavailable": 0},
        "uncertain": {"case_count": 5, "event": 5, "no_event": 0, "abstain": 0, "unavailable": 0},
        "nonoccurring": {
            "case_count": 5,
            "event": 1,
            "no_event": 4,
            "abstain": 0,
            "unavailable": 0,
        },
        "none": {"case_count": 13, "event": 3, "no_event": 10, "abstain": 0, "unavailable": 0},
    }
    assert stages["grouped_single"]["decoded_group_maps"] == {
        "case_count": 36,
        "choices_including_rejected_outputs": {
            "selected": 303,
            "implicit_none": 15,
            "no_event": 0,
            "abstain": 0,
        },
    }
    assert stages["explicit"]["decoded_group_maps"] == {
        "case_count": 36,
        "choices_including_rejected_outputs": {
            "selected": 300,
            "implicit_none": 0,
            "no_event": 18,
            "abstain": 0,
        },
    }


def test_whitespace_completion_is_auditable_failure(evidence, tmp_path):
    directory, result = evidence
    row = result["stages"][19]
    assert row["finish_reason"] == "stop"
    assert row["status"] == "invalid_json"
    assert row["predictions"] == [] and row["abstained"] is None
    assert audit.audit(_save(tmp_path / "whitespace.json", result), private_dir=directory)[
        "private_replay_verified"
    ]


def test_invalid_id_cannot_have_raw_coordinates(evidence, tmp_path):
    _, result = evidence
    result = copy.deepcopy(result)
    row = next(r for r in result["stages"] if r["stage"] == "flat" and r["status"] == "ok")
    row.update(status="candidate_id_invalid", predictions=[])
    _recompute(result)
    with pytest.raises(ValueError, match="invalid candidate ID contains raw geometry"):
        audit.audit(_save(tmp_path / "impossible.json", result))
    row["raw_coordinates"] = []
    _recompute(result)
    assert audit.audit(_save(tmp_path / "plausible.json", result))["stage_count"] == 180


def test_independent_stage_rejects_unrealistic_finite_latency(evidence, tmp_path):
    _, result = evidence
    result = copy.deepcopy(result)
    row = next(r for r in result["stages"] if r["stage"] == "grouped_multi")
    row["elapsed_seconds"] = 1e308
    with pytest.raises(ValueError, match="latency differs"):
        audit.audit(_save(tmp_path / "huge-latency.json", result))
