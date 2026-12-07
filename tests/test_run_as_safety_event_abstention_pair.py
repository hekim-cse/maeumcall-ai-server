import json
from unittest.mock import Mock

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_event_abstention_pair as runner
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior


def _runtime(start="start1"):
    return {"container_id": "container", "started_at": start, "restart_count": 0}


def fake_records():
    return {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "raw_sha256": "mock",
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }


def _items(monkeypatch):
    monkeypatch.setattr(v1, "gate_records", lambda _: fake_records())
    return runner.items_for(None)


def _install_fake_run(tmp_path, monkeypatch, *, calls=10):
    items = _items(monkeypatch)[:calls]
    monkeypatch.setattr(runner, "items_for", lambda _: items)
    monkeypatch.setattr(
        runner,
        "committed_protocol",
        lambda _: {
            "request_sha256": {
                v1.call_id(c, arm): prior.request_digest(view["messages"], view["schema"])
                for c, arm, _, _, view in items
            }
        },
    )
    protocol = tmp_path / "protocol.json"
    protocol.write_text("{}")
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(v2, "wait_ready", Mock())
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    state = {"runtime": _runtime()}
    monkeypatch.setattr(v2, "attest", lambda *args: ("identity", state["runtime"]))
    monkeypatch.setattr(v2, "runtime_check", lambda *args: state["runtime"])

    def do_restart(*args):
        state["runtime"] = _runtime("start2")
        return state["runtime"]

    restart = Mock(side_effect=do_restart)
    monkeypatch.setattr(v2, "restart", restart)
    responses = [
        Completion(
            json.dumps(dict.fromkeys(view["group_ids"], "NONE" if arm == "none" else None)), "stop"
        )
        for _, arm, _, _, view in items
    ]
    return items, responses, restart


def test_same_filtered_candidates_and_alternating_pair_order(monkeypatch):
    items = _items(monkeypatch)
    assert len(items) == 40
    assert [v1.call_id(case, arm) for case, arm, *_ in items[:4]] == [
        "ES01-null",
        "ES01-none",
        "ES02-none",
        "ES02-null",
    ]
    original = {
        case["id"]: view for case, arm, _, _, view in v1.requests(None) if arm == "filtered"
    }
    for case, arm, _, _, view in items:
        reference = original[case["id"]]
        assert view["candidate_ids"] == reference["candidate_ids"]
        assert view["group_ids"] == reference["group_ids"]
        if arm == "null":
            assert view == reference
        else:
            assert prior.request_digest(view["messages"], view["schema"]) != prior.request_digest(
                reference["messages"], reference["schema"]
            )


def test_score_counts_abstained_groups_and_rejects_null_in_explicit_arm(monkeypatch):
    case, arm, lattice, record, view = _items(monkeypatch)[1]
    assert arm == "none"
    all_none = json.dumps(dict.fromkeys(view["group_ids"], "NONE"))
    result = runner.score(case, arm, lattice, record, view, all_none, "stop")
    assert result["contract_valid"] and result["selected"] == 0
    assert result["abstained_groups"] == len(view["group_ids"])
    payload = dict.fromkeys(view["group_ids"], "NONE")
    payload[view["group_ids"][0]] = None
    invalid = runner.score(case, arm, lattice, record, view, json.dumps(payload), "stop")
    assert not invalid["contract_valid"] and invalid["abstained_groups"] is None


def test_both_arms_identically_score_exact_occurrence_and_overlap(monkeypatch):
    items = [item for item in _items(monkeypatch) if item[0]["id"] == "ES03"]
    case, _, lattice, _, _ = items[0]
    gold_span, gold_occurrence = prior.gold_items(case, "events")[0]
    groups = group_event_candidates(lattice)
    group, candidate = next(
        (g, c) for g in groups for c in g.candidates if prior.candidate_key(c) == gold_span
    )
    other_group, other_candidate = next(
        (g, c)
        for g in groups
        for c in g.candidates
        if g.id != group.id
        and c.clause_index == candidate.clause_index
        and max(c.start, candidate.start) < min(c.end, candidate.end)
    )
    rows = []
    for case, arm, lattice, record, view in items:
        payload = dict.fromkeys(view["group_ids"], "NONE" if arm == "none" else None)
        payload[group.id] = f"{candidate.id}:{gold_occurrence}"
        payload[other_group.id] = f"{other_candidate.id}:{gold_occurrence}"
        row = runner.score(case, arm, lattice, record, view, json.dumps(payload), "stop")
        assert row["contract_valid"]
        assert row["span_correct"] == row["span_occurrence_correct"] == 1
        assert row["overlap_conflicts"] == 1 and row["selected"] == 2
        assert not row["complete_exact"]
        rows.append({k: v for k, v in row.items() if k != "arm"})
    assert rows[0] == rows[1]


def test_pair_run_and_replay_share_batch_boundary(tmp_path, monkeypatch):
    _, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    raw = tmp_path / "raw"
    result = runner.run(raw, None, tmp_path / "model", "mock")
    assert completion.call_count == 10
    assert restart.call_count == 1
    assert result["summary"]["valid_paired_cases"] == 5
    assert set(result["summary"]["arms"]) == {"null", "none"}
    for arm in runner.ARMS:
        metrics = result["summary"]["arms"][arm]["valid_paired_metrics"]
        assert metrics["abstained_groups"] == metrics["evaluated_groups"]
        assert metrics["selected"] == 0
    assert [row["batch"] for row in result["rows"]] == [1] * 8 + [2] * 2
    assert len(result["runtime_checkpoints"]) == 4
    assert result == runner.replay(raw, None)
    (raw / "batch-02-start.json").write_text("{}")
    with pytest.raises(ValueError):
        runner.replay(raw, None)


@pytest.mark.parametrize("transport", [True, False])
def test_failure_stops_pair_run_without_restart_or_retry_and_replays(
    tmp_path, monkeypatch, transport
):
    items, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    responses[7] = TransportError("timeout") if transport else Completion("{}", "stop")
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    raw = tmp_path / "raw"
    result = runner.run(raw, None, tmp_path / "model", "mock")
    assert completion.call_count == 8 and restart.call_count == 0
    assert result["summary"]["attempted_calls"] == 8
    assert result["summary"]["failed_contract_calls"] == 1
    assert result["summary"]["valid_paired_cases"] == 3
    assert result["rows"][-1]["abstained_groups"] is None
    if transport:
        ident = v1.call_id(*items[7][:2])
        evidence = json.loads((raw / f"{ident}.json").read_bytes())
        assert evidence["raw"] is None
        assert evidence["finish_reason"] == "transport_error"
        assert result["rows"][-1]["error"] == "transport:timeout"
    assert result == runner.replay(raw, None)


def test_failed_runtime_attestation_retains_raw_without_scored_result(tmp_path, monkeypatch):
    _, responses, restart = _install_fake_run(tmp_path, monkeypatch)
    completion = Mock(side_effect=responses)
    monkeypatch.setattr(runner, "post_json_completion", completion)

    def fail_after_first_call(*args):
        if completion.call_count:
            raise ValueError("runtime stopped")
        return _runtime()

    monkeypatch.setattr(v2, "runtime_check", fail_after_first_call)
    raw = tmp_path / "raw"
    with pytest.raises(ValueError, match="runtime stopped"):
        runner.run(raw, None, tmp_path / "model", "mock")
    assert completion.call_count == 1 and restart.call_count == 0
    assert (raw / "ES01-null.json").is_file()
    assert not (raw / "ES01-null.summary.json").exists()
    assert not (raw / "result.json").exists()


def test_published_result_is_exactly_the_frozen_development_run():
    path = (
        prior.ROOT
        / "evals/structured_nlu/results/as-safety-event-abstention-pair-development.v1.json"
    )
    assert prior.sha(path) == "45d5e6f9d00f88ca4f8f4e0bf8af852f4cf778e77a607683260f6defba3e09b3"
    result = json.loads(path.read_bytes())
    assert result["protocol_sha256"] == prior.sha(runner.PROTOCOL)
    assert (
        result["scope"] == "exposed_ES_paired_explicit_abstention_recorded_gate_not_live_end_to_end"
    )
    summary = runner.summarize(result["coverage"], result["rows"])
    assert summary == result["summary"]
    assert summary["complete"] and summary["valid_paired_cases"] == 20
    assert summary["attempted_calls"] == 40
    assert len(result["runtime_checkpoints"]) == 10
    for arm, expected_abstained, expected_wrong in (("null", 0, 54), ("none", 1, 53)):
        metrics = summary["arms"][arm]["valid_paired_metrics"]
        assert metrics["span_occurrence_correct"] == 1
        assert metrics["abstained_groups"] == expected_abstained
        assert metrics["wrong_span_selections"] == expected_wrong
        assert metrics["overlap_conflicts"] == 52
