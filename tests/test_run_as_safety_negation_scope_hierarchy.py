"""Source-only two-phase hierarchy runner and public/private replay regressions."""

import json
import re
import shutil
from collections import Counter
from copy import deepcopy
from dataclasses import asdict

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope_hierarchy as auditor
from scripts import run_as_safety_negation_scope_hierarchy as runner


@pytest.fixture(scope="module")
def selection_plan():
    return tuple(runner.selection_plan())


def _span_lines(messages):
    return {
        identifier: (int(clause), int(start), int(end), json.loads(quote))
        for identifier, clause, start, end, quote in re.findall(
            r'^([EC]\d+) \[(\d+):(\d+)-(\d+)\] (".*")$',
            messages[1]["content"],
            re.MULTILINE,
        )
    }


def test_initial_plan_fixed_same_compact_inventory(selection_plan):
    cohort = runner.items()
    assert len(cohort) == len(selection_plan) == 26
    assert len({item["id"] for item in cohort}) == 26
    assert Counter(item["scope"] for item in cohort) == {"fresh": 22, "historical_regression": 4}
    for item, (spec, messages, fmt) in zip(cohort, selection_plan, strict=True):
        inv = runner.inventories()[item["id"]]
        assert spec == {
            "item_id": item["id"],
            "arm": "selection",
            "inventory_sha256": runner.base.digest(asdict(inv)),
            "request_sha256": runner.base.digest([messages, fmt]),
        }
        assert _span_lines(messages) == {
            c.id: (c.clause_index, c.start, c.end, c.quote)
            for c in (*inv.inventory.core, *inv.inventory.cues)
        }
        fields = fmt["schema"]["properties"]
        assert set(fields) == {"core_id", "cue_ids"}
        assert fields["cue_ids"]["items"]["enum"] == [c.id for c in inv.inventory.cues]


def _record(spec, index, raw):
    return {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 200 + index,
        "evidence": {
            "raw": raw,
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 1 + index / 100,
        },
    }


def _selection_record(spec, index, *, empty=False):
    inv = runner.inventories()[spec["item_id"]]
    core = inv.inventory.core[0].id if inv.inventory.core else None
    cue = inv.inventory.cues[0].id if inv.inventory.cues else None
    value = {"core_id": core, "cue_ids": [] if empty or not core or cue is None else [cue]}
    record = _record(spec, index, json.dumps(value))
    if empty:
        return record
    if index == 2:
        record["evidence"]["raw"] = '{"core_id":null,"cue_ids":[]}'
    elif index == 3:
        record["evidence"]["raw"] = json.dumps({"core_id": core, "cue_ids": []})
    elif index == 4:
        record["evidence"]["raw"] = " \t "
    elif index == 5:
        record["evidence"] |= {"raw": "", "finish_reason": "length"}
    elif index == 6:
        record["evidence"] |= {
            "raw": None,
            "finish_reason": "transport_error",
            "transport_error": "http_error",
        }
    elif index == 7:
        first, second = next(
            (a.id, b.id)
            for a in inv.inventory.cues
            for b in inv.inventory.cues
            if a.id != b.id and inv.cue_groups[a.id] == inv.cue_groups[b.id]
        )
        record["evidence"]["raw"] = json.dumps({"core_id": core, "cue_ids": [first, second]})
    return record


def _label_record(spec, index, selection):
    parent = next(row for row in selection["rows"] if row["item_id"] == spec["item_id"])
    arm = spec["arm"]
    value = "negation" if arm == "kind" else "other_event"
    raw = json.dumps({"labels": {cid: value for cid in parent["cue_ids"]}})
    record = _record(spec, index, raw)
    if index == 3:
        record["evidence"]["raw"] = '{"labels":{}}'
    elif index == 5:
        record["evidence"]["raw"] = json.dumps(
            {"labels": {cid: value + " " for cid in parent["cue_ids"]}}
        )
    return record


def _write_session(directory, digest, plan, make_record, *, runtime=None):
    runtime = runtime or {
        "container_id": "synthetic",
        "started_at": "synthetic",
        "restart_count": 0,
    }
    directory.mkdir(mode=0o700)
    private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": digest,
            "model_sha256": runner.base.MODELS["kanana"],
            "runtime": runtime,
        },
    )
    private_write(
        directory,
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
    for index, (spec, *_) in enumerate(plan, 1):
        private_write(directory, f"{index:03}.json", make_record(spec, index))
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": len(plan), "completion_calls": len(plan), "runtime": runtime},
    )


@pytest.fixture(scope="module")
def evidence(tmp_path_factory, selection_plan):
    root = tmp_path_factory.mktemp("negation_hierarchy")
    selection_dir, label_dir = root / "selection", root / "labels"
    protocol_sha = "a" * 64
    selection_file, derived_file = root / "selection.json", root / "derived.json"
    _write_session(selection_dir, protocol_sha, selection_plan, _selection_record)
    original_check_derived = runner.check_derived
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "check", lambda committed=True: protocol_sha)
        patch.setattr(runner, "SELECTION", selection_file)
        patch.setattr(runner, "DERIVED", derived_file)
        patch.setattr(
            runner,
            "check_derived",
            lambda value, committed=True: original_check_derived(value, False),
        )
        selection = runner.replay_phase("selection", selection_dir)
        selection_file.write_bytes(runner.base.bytes_json(selection))
        derived = runner.derived_manifest(selection)
        derived_file.write_bytes(runner.base.bytes_json(derived))
        derived_sha = runner.check_derived(selection, False)
        label_plan = tuple(runner.derived_plan(selection))
        _write_session(
            label_dir, derived_sha, label_plan, lambda s, i: _label_record(s, i, selection)
        )
        labels = runner.replay_phase("labels", label_dir, selection)
        result = runner.build_result(selection, labels)
    return selection_dir, label_dir, selection_file, derived_file, protocol_sha, result


@pytest.fixture
def synthetic(evidence, monkeypatch):
    selection_dir, label_dir, selection_file, derived_file, protocol_sha, result = evidence
    original_check_derived = runner.check_derived
    monkeypatch.setattr(runner, "check", lambda committed=True: protocol_sha)
    monkeypatch.setattr(runner, "SELECTION", selection_file)
    monkeypatch.setattr(runner, "DERIVED", derived_file)
    monkeypatch.setattr(
        runner, "check_derived", lambda value, committed=True: original_check_derived(value, False)
    )
    return selection_dir, label_dir, deepcopy(result)


def test_derived_plan_only_eligible_items_same_frozen_ids(synthetic):
    _, _, result = synthetic
    selection = result["selection"]
    assert [row["status"] for row in selection["rows"][:7]] == [
        "ok",
        "ok",
        "ok",
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "scope_cue_duplicate",
    ]
    plan = tuple(runner.derived_plan(selection))
    expected = [row for row in selection["rows"] if row["status"] == "ok" and row["cue_ids"]]
    assert 0 < len(plan) == 2 * len(expected) < 52
    for n, row in enumerate(selection["rows"]):
        arms = [(s, m, f) for s, m, f in plan if s["item_id"] == row["item_id"]]
        if row not in expected:
            assert not arms
            continue
        assert [spec["arm"] for spec, *_ in arms] == (
            ["kind", "relation"] if n % 2 == 0 else ["relation", "kind"]
        )
        for spec, messages, fmt in arms:
            inv = runner.inventories()[row["item_id"]]
            wanted = set([row["core_id"], *row["cue_ids"]])
            assert set(_span_lines(messages)) == wanted
            assert spec["selection_sha256"] == runner.base.digest(row)
            assert spec["inventory_sha256"] == runner.base.digest(asdict(inv))
            assert spec["request_sha256"] == runner.base.digest([messages, fmt])
            label_props = fmt["schema"]["properties"]["labels"]["properties"]
            assert list(label_props) == row["cue_ids"]
            enum = (
                runner.contract.CUE_KINDS
                if spec["arm"] == "kind"
                else runner.contract.CUE_RELATIONS
            )
            assert all(v["enum"] == list(enum) for v in label_props.values())


def test_public_private_replay(synthetic, tmp_path):
    selection_dir, label_dir, result = synthetic
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    report = auditor.audit(path, selection_dir=selection_dir, label_dir=label_dir)
    assert report["private_replay_verified"] is True
    assert report["actual_attempted_calls"] == 26 + len(result["labels"]["rows"])
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert auditor.audit(path)["private_replay_verified"] is False
    with pytest.raises(ValueError, match="both private phases"):
        auditor.audit(path, selection_dir=selection_dir)
    with pytest.raises(ValueError, match="requires the selection"):
        auditor.audit(path, label_dir=label_dir)


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_tokens", True),
        ("elapsed_seconds", False),
        ("finish_reason", "other"),
        ("status", "not-real"),
        ("evidence_sha256", "f" * 63),
        ("request_sha256", "e" * 64),
        ("cue_ids", ["C999"]),
        ("core_id", "E999"),
    ],
)
def test_public_selection_rejects_tampered_row(synthetic, field, value):
    _, _, result = synthetic
    result["selection"]["rows"][0][field] = value
    with pytest.raises(ValueError):
        auditor._verify_public(result)


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_tokens", True),
        ("elapsed_seconds", -1),
        ("finish_reason", "length"),
        ("status", "scope_unknown"),
        ("selection_sha256", "a" * 64),
        ("labels", {"C999": "negation"}),
        ("evidence_sha256", "x" * 64),
    ],
)
def test_public_label_rejects_tampered_row(synthetic, field, value):
    _, _, result = synthetic
    result["labels"]["rows"][0][field] = value
    with pytest.raises(ValueError):
        auditor._verify_public(result)


@pytest.mark.parametrize(
    "phase,field,value",
    [
        ("selection", "planned_calls", 26.0),
        ("selection", "attempted_calls", 25),
        ("selection", "attested_calls", 26.0),
        ("selection", "complete", 1),
        ("labels", "runtime_final_attested", False),
        ("labels", "unattested_attempt", {}),
    ],
)
def test_public_phase_completeness_strict(synthetic, phase, field, value):
    _, _, result = synthetic
    result[phase][field] = value
    with pytest.raises(ValueError):
        auditor._verify_public(result)


def test_reverse_label_rows_and_summary_tampering(synthetic):
    _, _, result = synthetic
    broken = deepcopy(result)
    broken["labels"]["rows"].reverse()
    with pytest.raises(ValueError, match="row metadata"):
        auditor._verify_public(broken)
    result["summary"] = {}
    with pytest.raises(ValueError, match="recomputed result"):
        auditor._verify_public(result)


def test_derived_commit_pins_selection_and_plan(synthetic, tmp_path):
    _, _, result = synthetic
    parent = result["selection"]
    wrong = deepcopy(parent)
    wrong["rows"][0]["elapsed_seconds"] += 1
    with pytest.raises(ValueError, match="artifact differs"):
        runner.check_derived(wrong, False)
    path = tmp_path / "derived.json"
    artifact = runner.derived_manifest(parent)
    artifact["plan"][0]["request_sha256"] = "a" * 64
    path.write_bytes(runner.base.bytes_json(artifact))
    with pytest.raises(ValueError, match="artifact differs"):
        runner._check_file(path, runner.derived_manifest(parent), False)


def test_interpret_rejects_wrong_upstream_row_digest(synthetic):
    _, _, result = synthetic
    spec, *_ = next(iter(runner.derived_plan(result["selection"])))
    with pytest.raises(ValueError, match="upstream row digest"):
        runner.interpret(
            spec | {"selection_sha256": "b" * 64},
            _label_record(spec, 1, result["selection"]),
            "c" * 64,
            result["selection"],
        )


def test_zero_label_phase_no_runtime_or_private_dir(monkeypatch, tmp_path, selection_plan):
    selection_dir = tmp_path / "all-empty-selection"
    protocol_sha = "a" * 64
    monkeypatch.setattr(runner, "check", lambda committed=True: protocol_sha)
    _write_session(
        selection_dir,
        protocol_sha,
        selection_plan,
        lambda s, i: _selection_record(s, i, empty=True),
    )
    selection = runner.replay_phase("selection", selection_dir)
    assert tuple(runner.derived_plan(selection)) == ()
    monkeypatch.setattr(runner, "check_derived", lambda *args: "b" * 64)
    label_dir = tmp_path / "no-calls"
    labels = runner.replay_phase("labels", label_dir, selection)
    assert labels["complete"] is True and labels["runtime_final_attested"] is False
    assert labels["planned_calls"] == labels["attempted_calls"] == 0
    assert labels["rows"] == [] and not label_dir.exists()
    label_dir.mkdir()
    with pytest.raises(ValueError, match="zero planned labels"):
        runner.replay_phase("labels", label_dir, selection)


def test_private_replay_rejects_runtime_change_between_valid_phases(synthetic, tmp_path):
    selection_dir, label_dir, result = synthetic
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    tampered = tmp_path / "labels-different-container"
    shutil.copytree(label_dir, tampered)
    for name in ("start.json", "finish.json"):
        record = tampered / name
        value = json.loads(record.read_text())
        value["runtime"]["container_id"] = "other-runtime-instance"
        record.write_bytes(runner.base.bytes_json(value))
    # Both phases independently have internally consistent recorded state.
    assert runner.replay_phase("labels", tampered, result["selection"]) == result["labels"]
    with pytest.raises(ValueError, match="runtime changed between phases"):
        auditor.audit(path, selection_dir=selection_dir, label_dir=tampered)


def test_private_replay_rejects_changed_raw_evidence(synthetic, tmp_path):
    selection_dir, label_dir, result = synthetic
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    tampered = tmp_path / "labels-changed-record"
    shutil.copytree(label_dir, tampered)
    record = tampered / "001.json"
    value = json.loads(record.read_text())
    value["evidence"]["elapsed_seconds"] += 0.01
    record.write_bytes(runner.base.bytes_json(value))
    with pytest.raises(ValueError, match="label private evidence differs"):
        auditor.audit(path, selection_dir=selection_dir, label_dir=tampered)


def test_selection_only_audit_before_children(synthetic, tmp_path):
    selection_dir, _, result = synthetic
    path = tmp_path / "selection.json"
    path.write_bytes(runner.base.bytes_json(result["selection"]))
    report = auditor.audit_selection(path, private_dir=selection_dir)
    assert report["private_replay_verified"] is True
    assert report["actual_attempted_calls"] == 26
    assert report["derived_calls"] == result["labels"]["planned_calls"]
    assert "summary" not in report


def test_plan_independent_from_reference_labels(synthetic, monkeypatch):
    _, _, result = synthetic
    first = tuple(runner.selection_plan())
    second = tuple(runner.derived_plan(result["selection"]))
    changed = deepcopy(runner.items())
    for item in changed:
        item["core_expected"] = "SHOULD NEVER REACH REQUEST"
        item["cues_expected"] = ["SHOULD NEVER REACH REQUEST"]
        item["occurrence_expected"] = "SHOULD NEVER REACH REQUEST"
        item["product_relation"] = "SHOULD NEVER REACH REQUEST"
    monkeypatch.setattr(runner, "items", lambda: changed)
    monkeypatch.setattr(runner, "indexed", lambda: {item["id"]: item for item in changed})
    assert tuple(runner.selection_plan()) == first
    assert tuple(runner.derived_plan(result["selection"])) == second


def test_immutable_actual_hierarchy_result_and_development_metrics():
    # Real run, not the synthetic fixtures above. A missing fixture fails rather
    # than skipping, and all four public artifacts retain their recorded bytes.
    expected_hashes = {
        runner.PROTOCOL: "6210424928c2b0488f0014c2a362dd75bedb991ea497beed52c9d20bf558b265",
        runner.DERIVED: "70f91b967aa68286da149d88fa816680d954b8e2c323aee2e9adbc29993f24e0",
        runner.SELECTION: "3e02c20a5359bfa69e74b683cabe18957deb4d765330f76fded97bdcb67dc84b",
        runner.RESULT: "6dfc5358732fe47508a7a193462a9f88b02a5e22dfaab6661812db65e823d0d8",
        runner.PREVIOUS_RESULT: "af4713d807dfe134246fdf9725a43a82d065b2c090027aa587ecfa64d7bb9aeb",
    }
    for path, digest in expected_hashes.items():
        assert runner.base.sha(path.read_bytes()) == digest
    result = json.loads(runner.RESULT.read_text())
    assert runner.base.bytes_json(result["selection"]) == runner.SELECTION.read_bytes()
    report = auditor.audit(runner.RESULT)
    assert report["public_result_sha256"] == expected_hashes[runner.RESULT]
    assert report["protocol_sha256"] == expected_hashes[runner.PROTOCOL]
    assert report["derived_protocol_sha256"] == expected_hashes[runner.DERIVED]
    assert (
        report["summary_sha256"]
        == "fb018fcf847f9f3526f3aab4f9ea2706d34cdaeed6e8aebc7010e32ec32afa3e"
    )
    assert report["actual_attempted_calls"] == 58
    assert report["status_counts"] == {
        "selection:ok": 16,
        "selection:scope_cue_duplicate": 10,
        "kind:ok": 16,
        "relation:ok": 16,
    }
    for phase, calls in (("selection", 26), ("labels", 32)):
        value = result[phase]
        assert value["complete"] is value["runtime_final_attested"] is True
        assert (
            value["attempted_calls"] == value["planned_calls"] == value["attested_calls"] == calls
        )
        assert value["unattested_attempt"] is None
        assert all(
            row["transport_error"] is None and row["finish_reason"] == "stop"
            for row in value["rows"]
        )
    duplicate_ids = [row["item_id"] for row in result["selection"]["rows"] if row["status"] != "ok"]
    assert duplicate_ids == [
        "NG01-E1",
        "NG02-E2",
        "NG03-E1",
        "NG10-E1",
        "NG11-E1",
        "NG16-E1",
        "NG17-E1",
        "SO010",
        "SO060",
        "SO062",
    ]
    summary = result["summary"]
    structure = summary["fresh"]["structural_diagnostics"]
    selection = structure["selection"]
    assert selection["reference_status_counts"] == {
        "core": {"invalid_selection": 7, "not_generated": 2, "not_selected": 12, "truncated": 1},
        "cue": {"invalid_selection": 7, "not_selected": 12, "selected_exact": 1},
    }
    real_cues = selection["cue_exact"]
    assert (
        real_cues["true_positive"],
        real_cues["false_positive"],
        real_cues["false_negative"],
    ) == (1, 21, 19)
    assert selection["core_exact"]["true_positive"] == 0
    assert selection["presence_positive_prf"]["true_positive"] == 12
    assert selection["presence_accuracy"]["numerator"] == 12
    assert selection["no_cue_accuracy"] == {"numerator": 0, "denominator": 4, "ratio": 0.0}
    assert selection["no_cue_selected_count"] == 4
    assert selection["invalid_rate"]["numerator"] == 7
    assert selection["abstain_rate"]["numerator"] == 0
    conditional = structure["conditional_labels_on_exact_selected_cues"]
    assert conditional["kind"]["status_counts"] == {"correct": 1, "incorrect": 0, "invalid": 0}
    assert (
        conditional["relation"]["status_counts"]
        == conditional["both"]["status_counts"]
        == {"correct": 0, "incorrect": 1, "invalid": 0}
    )
    assert all(head["accuracy"]["denominator"] == 1 for head in conditional.values())
    assert structure["per_item"]["NG18-E1"]["matched_labels"] == {
        "C014": {"kind": "correct", "relation": "incorrect", "both": "incorrect"}
    }
    assert structure["per_item"]["NG18-E1"]["core_status"] == "not_selected"
    assert structure["unreviewed_selected_coordinates"]["count"] == 21
    ceiling = structure["oracle_label_ceilings_fixed_stage1_selection"]["oracle_both"]
    assert ceiling["f1"]["ratio"] == pytest.approx(2 / 42)
    for arm, comparison in structure[
        "paired_head_comparison_common_exact_gold_coordinates"
    ].items():
        assert arm in ("compact", "grouped")
        assert comparison["common_gold_coordinates"] == 0
        assert comparison["both"]["hierarchy_correct"]["ratio"] is None
    # All arms retain the same reference denominator; no conditional survivor
    # count can make an invalid response look like an accurate structure.
    comparison = [
        summary["strict_cascade"],
        summary["previous"]["compact"],
        summary["previous"]["grouped"],
    ]
    for arm, expected in zip(
        comparison,
        (
            (0, 1, 0, 22, 7, 12, 2, 1, 0),
            (2, 5, 1, 108, 0, 14, 3, 0, 1),
            (2, 2, 1, 40, 6, 13, 2, 0, 0),
        ),
        strict=True,
    ):
        sel = arm["selection_groups"]["selection"]["fresh"]
        occ = arm["occurrence"]["fresh"]["scope_combined"]
        hist = arm["occurrence"]["historical_regression"]["scope_combined"]
        actual = (
            sel["core"]["unconditional_exact"]["true_positive"],
            sel["cue_instances"]["unconditional_exact"]["true_positive"],
            sel["typed_edges"]["unconditional_exact"]["true_positive"],
            sel["cue_instances"]["unconditional_exact"]["predicted"],
            sel["invalid_rate"]["numerator"],
            occ["metrics"]["accuracy_all_inputs"]["numerator"],
            occ["nonoccurring_recall"]["numerator"],
            occ["observed_state_miss_rate"]["numerator"],
            hist["metrics"]["accuracy_all_inputs"]["numerator"],
        )
        assert actual == expected
        assert sel["full_structure_exact_accuracy"]["numerator"] == 0
    risk = summary["strict_cascade"]["occurrence"]["fresh"]
    assert risk["paired"]["improved_ids"] == ["NG09-E1"]
    assert risk["paired"]["regressed_ids"] == ["NG14-E1"]
    assert risk["scope_combined"]["observed_false_suppression_ids"] == ["NG14-E1"]
    assert risk["scope_combined"]["current_observed_state_miss_rate"]["ratio"] == 1 / 8
    assert summary["historical_regression"]["structural_diagnostics"] is None
    timing = summary["fresh"]["stage_timing"]
    assert [timing[arm]["attempted"] for arm in runner.STAGES] == [22, 15, 15]
    assert timing["cascade_logical_sum"]["attempted_model_calls"] == 52
    assert timing["cascade_logical_sum"]["all_items"]["p50_seconds"] == pytest.approx(24.874831)
    assert timing["cascade_logical_sum"]["all_items"]["p95_seconds"] == pytest.approx(27.9625788)
