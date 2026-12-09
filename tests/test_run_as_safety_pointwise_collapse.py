import json
import sys
from unittest.mock import Mock

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_refinement import derive_ends
from experiments.as_safety_staged_event_selection import validate_stage_response
from experiments.as_safety_v2.quotes import split_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_pointwise_collapse as runner


def _items(cases=2):
    result = []
    for index in range(cases):
        message = "기기를 접수하려는데 화면에서 연기가 났어요."
        clauses = split_clauses(message)
        quotes = ("화면에서 연기가 났어요", "연기가 났어요")
        positions = [(1, message.index(q), message.index(q) + len(q)) for q in quotes]
        lattice = _make_lattice(message, clauses, positions)
        labels = {"C001": "hazard_mention"}
        groups = group_event_candidates(lattice)
        state = validate_stage_response(
            1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
        )
        state = validate_stage_response(
            2, json.dumps({g.id: g.id for g in groups}), message, lattice, labels, state
        )
        candidates = groups[0].candidates
        pos, neg = candidates[0].id, candidates[1].id
        ends = derive_ends(message, lattice, labels, state, {groups[0].id: pos})
        control = (
            {"id": f"ES{index + 1:02}", "user_message": message},
            "pointwise",
            lattice,
            {"labels": labels},
            state,
            ends,
        )
        result.extend(
            runner._probes(control, pos, neg, "truncated", runner.ORDER[index], index % 2 == 1)
        )
    return result


def _protocol(items):
    return {
        "order": [p.ident for p in items],
        "request_sha256": {p.ident: runner._digest(runner._view(p)) for p in items},
        "input_state_sha256": {p.case["id"]: runner._state_digest(p.state) for p in items},
        "fixed_ends_sha256": {p.case["id"]: runner._state_digest(p.fixed_ends) for p in items},
        "candidate_scope_sha256": {
            p.case["id"]: runner._state_digest(runner._scope(p)) for p in items
        },
    }


def _install(tmp_path, monkeypatch, cases=2):
    items = _items(cases)
    monkeypatch.setattr(runner, "items_for", lambda *_: items)
    protocol = tmp_path / "protocol.json"
    protocol.write_text("{}")
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(
        runner, "committed_protocol", lambda *_: (_protocol(items), prior.sha(protocol))
    )
    monkeypatch.setattr(runner, "local_docker", Mock())
    monkeypatch.setattr(v2, "wait_ready", Mock())
    monkeypatch.setattr(prior, "model_identity", lambda _: "identity")
    state = {"starts": 1, "runtime": {"container_id": "id", "started_at": "1", "restart_count": 0}}
    monkeypatch.setattr(v2, "attest", lambda *_: ("identity", state["runtime"]))
    monkeypatch.setattr(v2, "runtime_check", lambda *_: state["runtime"])

    def restart(*_):
        state["starts"] += 1
        state["runtime"] = dict(state["runtime"], started_at=str(state["starts"]))
        return state["runtime"]

    restart = Mock(side_effect=restart)
    monkeypatch.setattr(v2, "restart", restart)
    return items, restart, state


def _first(messages, schema, **kwargs):
    return Completion(json.dumps({"label": schema["properties"]["label"]["enum"][0]}), "stop")


def test_balanced_conditions_and_orientations():
    assert len(runner.ORDER) == 8
    assert all(
        sum(row[i] == arm for row in runner.ORDER) == 2 for arm in runner.ARMS for i in range(4)
    )
    probes = _items()
    for offset in (0, 8):
        group = probes[offset : offset + 8]
        assert len({p.ident for p in group}) == 8
        pair = [p.candidate_ids for p in group if p.arm == "contrastive"]
        assert pair[0] == pair[1][::-1]
        assert all(
            {p.positive, p.negative} == {q.candidate_ids[0] for q in group if q.arm == p.arm}
            for p in group
            if p.arm != "contrastive"
        )


def test_complete_run_replay_and_first_enum_collapse(tmp_path, monkeypatch):
    items, restart, _ = _install(tmp_path, monkeypatch)
    completion = Mock(side_effect=_first)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, None, tmp_path / "model", "mock")
    assert completion.call_count == len(items) == 16 and restart.call_count == 1
    summary = result["summary"]
    assert summary["complete"] and summary["valid_control_cases"] == 2
    assert summary["arms"]["baseline"]["positive_accepted"] == 2
    assert summary["arms"]["baseline"]["negative_rejected"] == 0
    assert summary["arms"]["enum_reverse"]["positive_accepted"] == 0
    assert summary["arms"]["enum_reverse"]["negative_rejected"] == 2
    assert summary["arms"]["contrastive"]["complete_control_correct"] == 0
    assert summary["arms"]["contrastive"]["orientation"]["A"]["correct"] == 2
    assert summary["arms"]["contrastive"]["orientation"]["B"]["correct"] == 0
    assert result == runner.replay(d, None, None, None)


@pytest.mark.parametrize("failure", [Completion("{}", "stop"), TransportError("timeout")])
def test_invalid_call_terminates_and_excludes_partial_case(tmp_path, monkeypatch, failure):
    items, restart, _ = _install(tmp_path, monkeypatch)
    first = _first(**{k: runner._view(items[0])[k] for k in ("messages", "schema")})
    completion = Mock(side_effect=[first, failure])
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 2 and restart.call_count == 0
    assert result["summary"]["valid_control_cases"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    assert result["summary"]["arms"]["baseline"]["balanced_candidate_accuracy"] is None
    assert result == runner.replay(d, None, None, None)


def test_runtime_change_preserves_raw_and_halts(tmp_path, monkeypatch):
    items, restart, state = _install(tmp_path, monkeypatch)

    def mutate(*args, **kwargs):
        state["runtime"] = dict(state["runtime"], started_at="changed")
        return _first(*args, **kwargs)

    completion = Mock(side_effect=mutate)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    with pytest.raises(ValueError, match="runtime changed after call"):
        runner.run(d, None, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 1 and restart.call_count == 0
    assert (d / f"{items[0].ident}.json").exists()
    assert not (d / "result.json").exists()


def test_prepare_failure_does_not_create_manifest(tmp_path, monkeypatch):
    p = tmp_path / "protocol.json"
    monkeypatch.setattr(runner, "PROTOCOL", p)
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
            "--enum-directory",
            str(tmp_path),
        ],
    )
    with pytest.raises(ValueError, match="invalid input"):
        runner.main()
    assert not p.exists()


@pytest.mark.parametrize(
    "field", ["candidate_scope_sha256", "input_state_sha256", "fixed_ends_sha256"]
)
def test_frozen_state_or_scope_rejected_before_call(field):
    item = _items(1)[0]
    proto = _protocol([item])
    proto[field][item.case["id"]] = "tampered"
    fetch = Mock()
    with pytest.raises(ValueError, match="frozen state or scope differs"):
        runner.process_call(item, fetch, proto)
    fetch.assert_not_called()


def test_replay_detects_request_tamper(tmp_path, monkeypatch):
    items, _, _ = _install(tmp_path, monkeypatch, cases=1)
    monkeypatch.setattr(runner, "post_json_completion", Mock(side_effect=_first))
    d = tmp_path / "raw"
    runner.run(d, None, None, None, tmp_path / "model", "mock")
    p = d / f"{items[0].ident}.json"
    evidence = json.loads(p.read_bytes())
    evidence["request_sha256"] = "tampered"
    p.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="request or evidence differs"):
        runner.replay(d, None, None, None)
