import hashlib
import json
import sys
from unittest.mock import Mock

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_hazard_presence_gate import numbered_clauses
from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_filtered_event_pair as v1
from scripts import run_as_safety_filtered_event_pair_v2 as v2
from scripts import run_as_safety_inventory_selection as prior
from scripts import run_as_safety_span_ranking_boundary as runner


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
        json.dumps(
            {
                key: "NONE" if key.endswith(("_R2", "_R3")) else prop["enum"][1]
                for key, prop in schema["properties"].items()
            }
        ),
        "stop",
    )


def test_order_balanced():
    assert len(runner.ORDER) == 20
    for i in range(3):
        for arm in runner.ARMS:
            assert sum(o[i] == arm for o in runner.ORDER) in (6, 7)


def test_complete_none_run_skips_boundary_start_and_replays(tmp_path, monkeypatch):
    _, restart, _ = _install(tmp_path, monkeypatch)
    completion = Mock(side_effect=_none)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 6
    assert restart.call_count == 1
    assert result["summary"]["valid_triplets"] == 2
    assert result["summary"]["physical_calls"] == 6
    assert all(
        [step["called"] for step in row["stages"]] == [True, False]
        for row in result["rows"]
        if row["arm"] == "boundary"
    )
    assert result == runner.replay(d, None, None)
    p = d / "ES01-rank-step1.json"
    evidence = json.loads(p.read_bytes())
    evidence["state_before_sha256"] = "tampered"
    p.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="dynamic request or evidence differs"):
        runner.replay(d, None, None)


def test_complete_four_call_run_and_replay(tmp_path, monkeypatch):
    _, restart, _ = _install(tmp_path, monkeypatch, cases=1)
    completion = Mock(side_effect=_first)
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 4
    assert restart.call_count == 0
    assert result["summary"]["physical_calls"] == 4
    assert result["summary"]["valid_triplets"] == 1
    assert all(r["selected"] == 1 for r in result["rows"])
    assert result == runner.replay(d, None, None)


@pytest.mark.parametrize("failure", [Completion("{}", "stop"), TransportError("timeout")])
def test_invalid_second_arm_stops_before_third_and_replays(tmp_path, monkeypatch, failure):
    items, restart, _ = _install(tmp_path, monkeypatch)
    first = _none(**{key: runner._initial_view(*items[0])[key] for key in ("messages", "schema")})
    completion = Mock(side_effect=[first, failure])
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 2
    assert restart.call_count == 0
    assert result["summary"]["valid_triplets"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    assert result == runner.replay(d, None, None)


def test_runtime_failure_after_call_preserves_raw_stops(tmp_path, monkeypatch):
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
    assert (d / "ES01-direct-step1.json").exists()
    assert not (d / "result.json").exists()


def test_score_top3_and_boundary_end_diagnostics(monkeypatch):
    case, _, lattice, rec, state = _items(monkeypatch, cases=1)[0]
    gold = {span for span, _ in prior.gold_items(case, "events")}
    group = next(
        g
        for g in group_event_candidates(lattice)
        if any(prior.candidate_key(c) in gold for c in g.candidates)
    )
    candidate = next(c for c in group.candidates if prior.candidate_key(c) in gold)
    other = next(c for c in group.candidates if c.id != candidate.id)
    rep = next(iter(state["clusters"]))
    rank = runner.score(
        case,
        "rank",
        lattice,
        rec,
        state,
        {"spans": {rep: other.id}, "ranks": {rep: [other.id, candidate.id]}},
    )
    assert rank["span_correct"] == 0 and rank["rank_top3_gold"] == 1
    boundary = runner.score(
        case,
        "boundary",
        lattice,
        rec,
        state,
        {"spans": {rep: candidate.id}, "ends": {rep: group.id}},
    )
    assert (
        boundary["span_correct"]
        == boundary["boundary_end_gold"]
        == boundary["boundary_start_correct"]
        == 1
    )


def test_score_boundary_partition_and_wrong_end(monkeypatch):
    case, _, lattice, rec, state = _items(monkeypatch, cases=1)[0]
    gold = {span for span, _ in prior.gold_items(case, "events")}
    assert len(gold) == 1
    expected = next(iter(gold))
    rep = next(iter(state["clusters"]))
    examples = {}
    for c in lattice.candidates:
        k = prior.candidate_key(c)
        if k == expected:
            name = "gold_exact"
        elif (k[0], k[2]) != (expected[0], expected[2]):
            name = "gold_wrong_end"
        elif k[1] < expected[1]:
            name = "gold_same_end_overreach"
        else:
            name = "gold_same_end_underreach"
        examples.setdefault(name, c.id)
    examples["gold_missing_span"] = "NONE"
    examples = {
        k: v
        for k, v in examples.items()
        if v == "NONE"
        or any(
            v == c.id
            for g in group_event_candidates(lattice)
            if g.id in state["clusters"]
            for c in g.candidates
        )
    }
    assert {"gold_exact", "gold_wrong_end", "gold_missing_span"} <= set(examples)
    for name, pid in examples.items():
        row = runner.score(case, "direct", lattice, rec, state, {"spans": {rep: pid}})
        assert row[name] == 1
        assert sum(row[k] for k in runner.BOUNDARY_ERRORS[:-1]) == 1
        assert row["gold_end_correct"] == int(name in runner.BOUNDARY_ERRORS[:3])


def test_published_span_comparison_matches_frozen_run():
    path = (
        prior.ROOT
        / "evals/structured_nlu/results/as-safety-span-ranking-boundary-development.v1.json"
    )
    assert prior.sha(path) == "355b732a7e9e153a66d120e3ff4d573c2bf89db936df6ad97ccb86623c87ca30"
    result = json.loads(path.read_bytes())
    assert result["protocol_sha256"] == prior.sha(runner.PROTOCOL)
    assert result["scope"] == "exposed_ES_frozen_recorded_S1_S2_span_only_not_live_end_to_end"
    summary = runner.summarize(result["coverage"], result["rows"])
    assert summary == result["summary"]
    assert summary["complete"] and summary["valid_triplets"] == 20
    assert summary["physical_calls"] == 80 and len(result["runtime_checkpoints"]) == 40
    for arm, correct, wrong in (("direct", 2, 24), ("rank", 3, 23), ("boundary", 1, 25)):
        metrics = summary["arms"][arm]["valid_triplet_metrics"]
        assert metrics["expected"] == 22 and metrics["included"] == 18
        assert metrics["span_correct"] == correct
        assert metrics["wrong_span_selections"] == wrong
        assert metrics["overlap_conflicts"] == 6
    assert summary["arms"]["rank"]["valid_triplet_metrics"]["rank_top3_gold"] == 5
    assert summary["arms"]["boundary"]["valid_triplet_metrics"]["boundary_end_gold"] == 17


@pytest.mark.parametrize("failure", [Completion("{}", "stop"), TransportError("timeout")])
def test_boundary_start_failure_stops_after_successful_end_and_replays(
    tmp_path, monkeypatch, failure
):
    items, restart, _ = _install(tmp_path, monkeypatch)
    successful = [
        _first(**{key: runner._initial_view(*item)[key] for key in ("messages", "schema")})
        for item in items[:3]
    ]
    completion = Mock(side_effect=[*successful, failure])
    monkeypatch.setattr(runner, "post_json_completion", completion)
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert completion.call_count == 4 and restart.call_count == 0
    assert result["summary"]["valid_triplets"] == 0
    assert result["summary"]["failed_contract_calls"] == 1
    failed = result["rows"][-1]
    assert failed["arm"] == "boundary" and not failed["contract_valid"]
    assert len(failed["stages"]) == 2
    assert "state_after_sha256" in failed["stages"][0]
    assert failed["stages"][1]["raw_sha256"] == prior.sha(d / "ES01-boundary-step2.json")
    assert result == runner.replay(d, None, None)


def test_result_uses_protocol_snapshot_even_if_file_changes_during_run(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, cases=1)
    original = prior.sha(runner.PROTOCOL)

    def mutate(*args, **kwargs):
        runner.PROTOCOL.write_text('{"changed":true}')
        return _none(*args, **kwargs)

    monkeypatch.setattr(runner, "post_json_completion", mutate)
    result = runner.run(tmp_path / "raw", None, None, tmp_path / "model", "mock")
    assert result["protocol_sha256"] == original
    assert prior.sha(runner.PROTOCOL) != original


def test_utf8_evidence_writer_is_exclusive_and_private(tmp_path):
    path = tmp_path / "raw.json"
    runner._save_new(path, {"raw": "설명"})
    original = path.read_bytes()
    assert "설명".encode() in original
    assert json.loads(original) == {"raw": "설명"}
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        runner._save_new(path, {"raw": "다른 설명"})
    assert path.read_bytes() == original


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


@pytest.mark.parametrize("raw", ["", " ", "\t\r\n"])
def test_replay_rejects_blank_raw_even_for_length(tmp_path, monkeypatch, raw):
    _install(tmp_path, monkeypatch, cases=1)
    monkeypatch.setattr(
        runner, "post_json_completion", Mock(return_value=Completion("{", "length"))
    )
    d = tmp_path / "raw"
    result = runner.run(d, None, None, tmp_path / "model", "mock")
    assert result == runner.replay(d, None, None)
    p = d / "ES01-direct-step1.json"
    evidence = json.loads(p.read_bytes())
    evidence["raw"] = raw
    p.write_text(json.dumps(evidence))
    with pytest.raises(ValueError, match="dynamic request or evidence differs"):
        runner.replay(d, None, None)


def test_historical_protocol_is_replay_only_and_other_hashes_still_match(monkeypatch):
    raw = runner.PROTOCOL.read_bytes()
    frozen = json.loads(raw)
    assert hashlib.sha256(raw).hexdigest() == runner.FROZEN_PROTOCOL_SHA
    expected = {
        **frozen,
        "source_manifest": {
            **frozen["source_manifest"],
            runner.RUNNER_SOURCE: "different current implementation",
        },
    }
    monkeypatch.setattr(runner, "manifest", lambda *_: expected)
    with pytest.raises(ValueError, match="frozen inputs differ"):
        runner.committed_protocol(None, None)
    assert runner.committed_protocol(None, None, historical_replay=True) == (
        frozen,
        runner.FROZEN_PROTOCOL_SHA,
    )
    other = next(k for k in expected["source_manifest"] if k != runner.RUNNER_SOURCE)
    expected["source_manifest"][other] = "unexpected source alteration"
    with pytest.raises(ValueError, match="frozen inputs differ"):
        runner.committed_protocol(None, None, historical_replay=True)
