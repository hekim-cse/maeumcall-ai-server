import json
import sys
from unittest.mock import Mock

import pytest

from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_order as runner


def _items(monkeypatch, cases=2):
    records = {
        case["id"]: {
            "labels": dict.fromkeys(numbered_clauses(case["user_message"]), "hazard_mention"),
            "raw_sha256": "mock",
            "latency_ms": 5000,
        }
        for case in prior.fixture()
    }
    monkeypatch.setattr(v1, "gate_records", lambda _: records)
    controls = [
        (case, lattice, rec, view)
        for case, arm, lattice, rec, view in v1.requests(None)
        if arm == "filtered"
    ][:cases]
    items = []
    for index, (case, lattice, rec, view) in enumerate(controls):
        groups = view["group_ids"]
        state = {
            "semantic": dict.fromkeys(groups, "hazard"),
            "clusters": dict.fromkeys(groups, groups[0]),
        }
        for arm in runner.ORDER[index]:
            items.append((case, arm, lattice, rec, state))
    return items


def _protocol(items):
    return {
        "request_sha256": {
            v1.call_id(*item[:2]): runner._digest(runner._initial_view(*item)) for item in items
        },
        "input_state_sha256": {item[0]["id"]: runner._state_digest(item[-1]) for item in items},
        "presentation_order_sha256": {
            v1.call_id(*item[:2]): runner._state_digest(
                runner._initial_view(*item)["group_candidate_ids"]
            )
            for item in items
        },
    }


def _install(tmp_path, monkeypatch, cases=2):
    items = _items(monkeypatch, cases)
    monkeypatch.setattr(runner, "items_for", lambda *_: items)
    p = tmp_path / "protocol.json"
    p.write_text("{}")
    monkeypatch.setattr(
        runner, "committed_protocol", lambda *_, **__: (_protocol(items), prior.sha(p))
    )
    monkeypatch.setattr(runner, "PROTOCOL", p)
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(v2, "wait_ready", Mock())
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    state = {"starts": 1, "runtime": {"container_id": "id", "started_at": "1", "restart_count": 0}}
    monkeypatch.setattr(v2, "attest", lambda *args: ("identity", state["runtime"]))
    monkeypatch.setattr(v2, "runtime_check", lambda *args: state["runtime"])

    def restart(*args):
        state["starts"] += 1
        state["runtime"] = dict(state["runtime"], started_at=str(state["starts"]))
        return state["runtime"]

    restart = Mock(side_effect=restart)
    monkeypatch.setattr(v2, "restart", restart)
    return items, restart, state


def _none(messages, schema, **kwargs):
    return Completion(json.dumps(dict.fromkeys(schema["properties"], "NONE")), "stop")


def _first(messages, schema, **kwargs):
    return Completion(
        json.dumps({key: prop["enum"][1] for key, prop in schema["properties"].items()}),
        "stop",
    )


def test_order_balanced():
    assert len(runner.ORDER) == 20
    for i in range(3):
        for arm in runner.ARMS:
            assert sum(o[i] == arm for o in runner.ORDER) in (6, 7)


def test_complete_runs_restart_and_replays(tmp_path, monkeypatch):
    _, restart, _ = _install(tmp_path, monkeypatch)
    completion = Mock(side_effect=_first)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 6 and restart.call_count == 1
    assert result["summary"]["valid_triplets"] == 2
    assert result["summary"]["physical_calls"] == 6
    assert all(row["selected"] == 1 for row in result["rows"])
    arms = result["summary"]["arms"]
    assert arms["original"]["valid_triplet_metrics"]["selected_group_first"] == 2
    assert arms["reverse"]["valid_triplet_metrics"]["selected_group_first"] == 0
    assert arms["reverse"]["valid_triplet_metrics"]["changed_cases_vs_original"] == 0
    assert result == runner.replay(d, None, None)


@pytest.mark.parametrize("failure", [Completion("{}", "stop"), TransportError("timeout")])
def test_invalid_second_arm_stops_before_third_and_replays(tmp_path, monkeypatch, failure):
    items, restart, _ = _install(tmp_path, monkeypatch)
    first = _none(**{k: runner._initial_view(*items[0])[k] for k in ("messages", "schema")})
    completion = Mock(side_effect=[first, failure])
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 2 and restart.call_count == 0
    assert result["summary"]["valid_triplets"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    assert result["summary"]["arms"]["original"]["valid_triplet_metrics"]["expected"] == 0
    assert result == runner.replay(d, None, None)


def test_runtime_failure_preserves_raw_stops(tmp_path, monkeypatch):
    _, restart, state = _install(tmp_path, monkeypatch)

    def changed(*args, **kwargs):
        state["runtime"] = dict(state["runtime"], started_at="changed")
        return _none(*args, **kwargs)

    completion = Mock(side_effect=changed)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    with pytest.raises(ValueError, match="runtime changed after call"):
        runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 1 and restart.call_count == 0
    assert (d / "ES01-original.json").exists()
    assert not (d / "result.json").exists()


def test_digest_snapshot(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, cases=1)
    original = prior.sha(runner.PROTOCOL)

    def mutate(*args, **kwargs):
        if prior.sha(runner.PROTOCOL) == original:
            runner.PROTOCOL.write_text('{"changed":true}')
        return _none(*args, **kwargs)

    monkeypatch.setattr(runner, "post_json_completion", mutate)
    result = runner.run(tmp_path / "raw", None, None, tmp_path / "model", "mock")
    assert result["protocol_sha256"] == original
    assert prior.sha(runner.PROTOCOL) != original


@pytest.mark.parametrize("raw", ["", " ", "\t\r\n"])
def test_replay_rejects_blank_raw_even_for_length(tmp_path, monkeypatch, raw):
    _install(tmp_path, monkeypatch, cases=1)
    monkeypatch.setattr(
        runner, "post_json_completion", Mock(return_value=Completion("{", "length"))
    )
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert result == runner.replay(d, None, None)
    p = d / "ES01-original.json"
    evidence = json.loads(p.read_bytes())
    evidence["raw"] = raw
    p.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="request or evidence differs"):
        runner.replay(d, None, None)


def test_prepare_failure_does_not_create_protocol(tmp_path, monkeypatch):
    path = tmp_path / "protocol.json"
    monkeypatch.setattr(runner, "PROTOCOL", path)
    monkeypatch.setattr(runner, "manifest", Mock(side_effect=ValueError("invalid input")))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "runner",
            "--prepare",
            "--gate-directory",
            str(tmp_path),
            "--staged-directory",
            str(tmp_path),
        ],
    )
    with pytest.raises(ValueError, match="invalid input"):
        runner.main()
    assert not path.exists()


def test_changed_selected_candidate_counts(tmp_path, monkeypatch):
    items, _, _ = _install(tmp_path, monkeypatch, cases=1)
    responses = []
    for item in items:
        view = runner._initial_view(*item)
        # Choose the first displayed candidate, not the first enum ID.
        rep = next(iter(view["schema"]["properties"]))
        candidate = next(iter(view["group_candidate_ids"].values()))[0]
        responses.append(Completion(json.dumps({rep: candidate}), "stop"))
    monkeypatch.setattr(runner, "post_json_completion", Mock(side_effect=responses))
    result = runner.run(tmp_path / "raw", None, None, tmp_path / "model", "mock")
    reverse = result["summary"]["arms"]["reverse"]["valid_triplet_metrics"]
    assert reverse["selected_group_first"] == 1
    assert reverse["selected_original_group_first"] == 0
    assert reverse["changed_clusters_vs_original"] == reverse["changed_cases_vs_original"] == 1


def test_published_order_comparison_matches_frozen_run():
    path = prior.ROOT / "evals/structured_nlu/results/as-safety-span-order-development.v1.json"
    assert prior.sha(path) == "9ca639175bb3d736121e43cdd3dd69cf90cb8495be00c1a0b1595cda7447d297"
    result = json.loads(path.read_bytes())
    assert result["protocol_sha256"] == prior.sha(runner.PROTOCOL)
    summary = runner.summarize(result["coverage"], result["rows"])
    assert summary == result["summary"]
    assert summary["complete"] and summary["valid_triplets"] == 20
    assert summary["physical_calls"] == 60 and len(result["runtime_checkpoints"]) == 40
    for arm, exact, first, overreach, changed in (
        ("original", 2, 22, 14, 0),
        ("reverse", 0, 0, 14, 22),
        ("shuffle", 1, 8, 12, 20),
    ):
        metrics = summary["arms"][arm]["valid_triplet_metrics"]
        assert metrics["included"] == 18 and metrics["expected"] == 22
        assert metrics["span_correct"] == exact
        assert metrics["selected_group_first"] == first
        assert metrics["gold_same_end_overreach"] == overreach
        assert metrics["changed_clusters_vs_original"] == changed
