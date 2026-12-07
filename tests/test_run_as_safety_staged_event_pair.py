import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_staged_event_pair as runner


def _runtime(start="start1"):
    return {"container_id": "container", "started_at": start, "restart_count": 0}


def _items(monkeypatch):
    records = {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "raw_sha256": "mock",
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }
    monkeypatch.setattr(v1, "gate_records", lambda _: records)
    return runner.items_for(None)


def _protocol(items):
    return {
        "request_sha256": {
            v1.call_id(*item[:2]): runner._digest(runner._initial_view(*item)) for item in items
        }
    }


def _install_fake_run(tmp_path, monkeypatch, *, pairs=2):
    items = _items(monkeypatch)[: pairs * 2]
    monkeypatch.setattr(runner, "items_for", lambda _: items)
    monkeypatch.setattr(runner, "committed_protocol", lambda _: _protocol(items))
    protocol = tmp_path / "protocol.json"
    protocol.write_text("{}")
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(v2, "wait_ready", Mock())
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    state = {"runtime": _runtime(), "starts": 1}
    monkeypatch.setattr(v2, "attest", lambda *args: ("identity", state["runtime"]))
    monkeypatch.setattr(v2, "runtime_check", lambda *args: state["runtime"])

    def do_restart(*args):
        state["starts"] += 1
        state["runtime"] = _runtime(f"start{state['starts']}")
        return state["runtime"]

    restart = Mock(side_effect=do_restart)
    monkeypatch.setattr(v2, "restart", restart)
    return items, restart


def _ordinary_completion(messages, schema, **kwargs):
    props = schema["properties"]
    choices = {
        key: "ordinary" if field.get("enum") == ["hazard", "ordinary"] else None
        for key, field in props.items()
    }
    return Completion(json.dumps(choices), "stop")


def test_initial_candidates_and_control_hash_preserved(monkeypatch):
    items = _items(monkeypatch)
    assert [v1.call_id(*item[:2]) for item in items[:4]] == [
        "ES01-control",
        "ES01-staged",
        "ES02-staged",
        "ES02-control",
    ]
    reference = {
        case["id"]: view for case, arm, _, _, view in v1.requests(None) if arm == "filtered"
    }
    for case, arm, *rest in items:
        request = runner._initial_view(case, arm, *rest)
        assert request["group_ids"] == reference[case["id"]]["group_ids"]
        assert request["candidate_ids"] == reference[case["id"]]["candidate_ids"]
        if arm == "control":
            assert request == reference[case["id"]]
        else:
            assert runner._digest(request) != runner._digest(reference[case["id"]])


def test_hazard_group_cluster_capacity_and_exact_selection(monkeypatch):
    item = next(i for i in _items(monkeypatch) if i[0]["id"] == "ES06" and i[1] == "staged")
    case, _, lattice, record, view = item
    gold = dict(prior.gold_items(case, "events"))
    assert len(gold) == 2
    group_gold = {
        group.id: [c for c in group.candidates if prior.candidate_key(c) in gold]
        for group in group_event_candidates(lattice)
        if group.id in view["group_ids"]
    }
    selected_ids = [groups[0].id for groups in group_gold.values() if groups]
    gold_groups = [gid for gid, groups in group_gold.items() if groups]
    assert len(gold_groups) == len(selected_ids) == 2
    first = gold_groups[0]

    def fetch(stage, request, before):
        options = request["schema"]["properties"]
        if stage == 1:
            data = {gid: "hazard" if gid in gold_groups else "ordinary" for gid in options}
        elif stage == 2:
            # Deliberately merge two distinct gold events to exercise capacity.
            data = dict.fromkeys(options, first)
        elif stage == 3:
            data = {first: selected_ids[0]}
        else:
            lookup = {c.id: prior.candidate_key(c) for c in lattice.candidates}
            data = {pid: gold[lookup[pid]] for pid in options}
        return {
            "raw": json.dumps(data),
            "finish_reason": "stop",
            "transport_error": None,
            "latency_ms": 10,
        }, f"sha{stage}"

    row = runner.process_arm(*item, fetch, _protocol([item]))
    assert row["contract_valid"] and row["physical_calls"] == 4
    assert row["semantic_gold_candidates"] == row["cluster_gold_candidates"] == 2
    assert row["cluster_gold_capacity"] == 1
    assert row["merged_groups"] == 1
    assert row["span_correct"] == row["span_occurrence_correct"] == 1
    assert not row["complete_exact"]


def test_run_skips_dynamic_stages_and_replay_checks_hashes(tmp_path, monkeypatch):
    _, restart = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=_ordinary_completion)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    directory = tmp_path / "raw"
    result = runner.run(directory, None, tmp_path / "model", "mock")
    assert completion.call_count == 4
    assert restart.call_count == 1
    assert result["summary"]["valid_paired_cases"] == 2
    assert result["summary"]["physical_calls"] == 4
    assert len(result["runtime_checkpoints"]) == 4
    staged_rows = [r for r in result["rows"] if r["arm"] == "staged"]
    assert all(
        [s["called"] for s in r["stages"]] == [True, False, False, False] for r in staged_rows
    )
    assert result == runner.replay(directory, None)
    path = directory / "ES01-staged-stage1.json"
    evidence = json.loads(path.read_bytes())
    evidence["state_before_sha256"] = "tampered"
    path.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="dynamic request or evidence differs"):
        runner.replay(directory, None)


def test_four_stages_run_and_replay_preserve_dynamic_requests(tmp_path, monkeypatch):
    items, _ = _install_fake_run(tmp_path, monkeypatch, pairs=1)
    case, _, lattice, _, view = items[0]
    groups = {g.id: g for g in group_event_candidates(lattice) if g.id in view["group_ids"]}
    first = next(iter(groups))
    pid = groups[first].candidates[0].id
    payloads = [
        dict.fromkeys(groups),
        {key: "hazard" if key == first else "ordinary" for key in groups},
        {first: first},
        {first: pid},
        {pid: "observed"},
    ]
    completion = Mock(side_effect=[Completion(json.dumps(v), "stop") for v in payloads])
    monkeypatch.setattr(runner, "post_json_completion", completion)
    directory = tmp_path / "raw"
    result = runner.run(directory, None, tmp_path / "model", "mock")
    assert completion.call_count == 5 and result["summary"]["physical_calls"] == 5
    assert result["rows"][1]["selected"] == 1
    assert result == runner.replay(directory, None)
    path = directory / f"{case['id']}-staged-stage3.json"
    evidence = json.loads(path.read_bytes())
    evidence["request_sha256"] = "tampered"
    path.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="dynamic request or evidence differs"):
        runner.replay(directory, None)


@pytest.mark.parametrize("transport", [True, False])
def test_failure_in_stage_stops_without_retry(tmp_path, monkeypatch, transport):
    items, restart = _install_fake_run(tmp_path, monkeypatch)
    first, staged_item = items[:2]
    groups = staged_item[-1]["group_ids"]
    responses = [
        Completion(json.dumps(dict.fromkeys(first[-1]["group_ids"])), "stop"),
        Completion(json.dumps(dict.fromkeys(groups, "hazard")), "stop"),
        TransportError("timeout") if transport else Completion("{}", "stop"),
    ]
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    directory = tmp_path / "raw"
    result = runner.run(directory, None, tmp_path / "model", "mock")
    assert completion.call_count == 3 and restart.call_count == 0
    assert result["summary"]["valid_paired_cases"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    assert not result["rows"][-1]["contract_valid"]
    assert len(result["rows"][-1]["stages"]) == 2
    assert not (directory / "ES01-staged-stage3.json").exists()
    assert result == runner.replay(directory, None)


def test_runtime_failure_raw_retained_without_final_result(tmp_path, monkeypatch):
    _, _ = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=_ordinary_completion)
    monkeypatch.setattr(runner, "post_json_completion", completion)

    def fail_after_first_call(*args):
        if completion.call_count:
            raise ValueError("runtime stopped")
        return _runtime()

    monkeypatch.setattr(v2, "runtime_check", fail_after_first_call)
    directory = tmp_path / "raw"
    with pytest.raises(ValueError, match="runtime stopped"):
        runner.run(directory, None, tmp_path / "model", "mock")
    assert completion.call_count == 1
    assert (directory / "ES01-control-stage0.json").exists()
    assert not (directory / "ES01-control.summary.json").exists()
    assert not (directory / "result.json").exists()


def test_published_staged_result_matches_frozen_development_run():
    path = (
        prior.ROOT / "evals/structured_nlu/results/as-safety-staged-event-pair-development.v1.json"
    )
    assert prior.sha(path) == "2bad2c811dedb1b7c3fa8147600d589e4cc43c23eb29ae458dcc461f6de5b358"
    result = json.loads(path.read_bytes())
    assert result["protocol_sha256"] == prior.sha(runner.PROTOCOL)
    assert result["scope"] == "exposed_ES_staged_event_pair_recorded_gate_not_live_end_to_end"
    summary = runner.summarize(result["coverage"], result["rows"])
    assert summary == result["summary"]
    assert summary["complete"] and summary["valid_paired_cases"] == 20
    assert summary["physical_calls"] == 100 and len(result["runtime_checkpoints"]) == 40
    for arm, correct, wrong, overlap in (("control", 1, 54, 52), ("staged", 2, 24, 6)):
        metrics = summary["arms"][arm]["valid_paired_metrics"]
        assert metrics["span_correct"] == correct
        assert metrics["span_occurrence_correct"] == 1
        assert metrics["wrong_span_selections"] == wrong
        assert metrics["overlap_conflicts"] == overlap
    diagnostic = summary["staged_diagnostics"]
    assert diagnostic["semantic_gold_candidates"] == 18
    assert diagnostic["cluster_gold_capacity"] == 18
