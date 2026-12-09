import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from experiments.as_safety_grouped_event_selection import group_event_candidates
from experiments.as_safety_inventory_selection import _make_lattice
from experiments.as_safety_span_pointwise import candidate_scope
from experiments.as_safety_span_refinement import derive_ends
from experiments.as_safety_staged_event_selection import validate_stage_response
from experiments.as_safety_v2.quotes import split_clauses
from scripts import run_as_safety_cross_encoder as runner


def _probes():
    return [
        SimpleNamespace(
            case={"id": f"ES{index + 1:02}"},
            candidate_ids=(pid,),
            positive="P1",
            negative="P2",
            negative_kind="truncated",
        )
        for index in range(8)
        for pid in ("P1", "P2")
    ]


def _pair(probe):
    return {"query": probe.case["id"], "document": probe.candidate_ids[0]}


def _install(monkeypatch, infer):
    probes = _probes()
    monkeypatch.setattr(runner, "items_for", lambda *_: probes)
    monkeypatch.setattr(runner, "_history", lambda *_: {"historical": "comparison"})
    monkeypatch.setattr(runner, "_pair", _pair)
    monkeypatch.setattr(runner, "_verify_model", lambda *_: {})
    protocol = {
        "order": [runner._ident(p) for p in probes],
        "inputs_sha256": {runner._ident(p): runner._digest(_pair(p)) for p in probes},
    }
    monkeypatch.setattr(runner, "committed_protocol", lambda *_: (protocol, "proto"))
    monkeypatch.setattr(runner, "_load", lambda *_: infer)
    return probes


def test_replay_all_16_without_model(tmp_path, monkeypatch):
    infer = Mock(side_effect=lambda pair: (0.1 if pair["document"] == "P1" else -1.0, 32))
    _install(monkeypatch, infer)
    evidence = tmp_path / "evidence"
    result = runner.run(evidence, None, None, None, tmp_path / "model")
    assert infer.call_count == 16
    assert result["complete"]
    assert result["cross_encoder"]["accuracy"] == 1
    assert result["cross_encoder"]["ranking"]["correct"] == 8
    assert result["cross_encoder"]["latency"]["measurement"] == "local_CPU_tokenization_and_forward"
    assert len(list(evidence.iterdir())) == 17
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in evidence.iterdir())
    monkeypatch.setattr(runner, "_load", Mock(side_effect=AssertionError("model called in replay")))
    assert runner.replay(evidence, None, None, None) == result


@pytest.mark.parametrize("failure", [(float("nan"), 1), (1.0, 8193), (1.0, 0), (True, 1)])
def test_record_invalid_then_stop(tmp_path, monkeypatch, failure):
    infer = Mock(side_effect=[(1.0, 3), failure])
    _install(monkeypatch, infer)
    evidence = tmp_path / "evidence"
    result = runner.run(evidence, None, None, None, tmp_path / "model")
    assert infer.call_count == 2
    assert not result["complete"]
    assert result["cross_encoder"] is None
    assert result["historical_comparators"] is None
    assert result["rows"][-1]["error"] == "inference_failure"
    assert runner.replay(evidence, None, None, None) == result


def test_tampered_evidence_fails_replay(tmp_path, monkeypatch):
    _install(monkeypatch, lambda _: (1.0, 1))
    evidence = tmp_path / "evidence"
    runner.run(evidence, None, None, None, tmp_path / "model")
    target = evidence / "ES01-P1.json"
    target.write_text("{}")
    with pytest.raises(ValueError, match="pinned evidence differs"):
        runner.replay(evidence, None, None, None)


def test_changed_result_fails_replay(tmp_path, monkeypatch):
    _install(monkeypatch, lambda _: (1.0, 1))
    evidence = tmp_path / "evidence"
    runner.run(evidence, None, None, None, tmp_path / "model")
    target = evidence / "result.json"
    data = json.loads(target.read_text())
    data["cross_encoder"]["accuracy"] = 1.0
    target.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="replay differs"):
        runner.replay(evidence, None, None, None)


def test_model_assets_exact_and_no_unexpected_files(tmp_path, monkeypatch):
    asset = tmp_path / "weights.safetensors"
    asset.write_bytes(b"weights")
    digest = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(runner, "MODEL_FILES", {asset.name: digest})
    assert set(runner._verify_model(tmp_path)) == {asset.name}
    extra = tmp_path / "remote_code.py"
    extra.write_text("x")
    with pytest.raises(ValueError, match="inventory"):
        runner._verify_model(tmp_path)
    extra.unlink()
    asset.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="asset"):
        runner._verify_model(tmp_path)


def test_history_checks_identity_while_recomputing_metrics(monkeypatch):
    probes = _probes()
    monkeypatch.setattr(runner, "_pair", _pair)
    monkeypatch.setattr(runner.prior, "sha", lambda _: runner.REFERENCE_PROTOCOL_SHA)
    monkeypatch.setattr(runner.historic, "_payload", lambda p, arm: {**_pair(p), "arm": arm})
    rows = [
        {
            "id": p.case["id"],
            "candidate_id": p.candidate_ids[0],
            "arm": arm,
            "is_positive": runner._is_positive(p),
            "request_sha256": runner._digest(runner.historic._payload(p, arm)),
            "contract_valid": p.candidate_ids[0] == "P1",
            "label": "exact" if p.candidate_ids[0] == "P1" else None,
            "latency_ms": 1.0,
        }
        for p in probes
        for arm in runner.historic.ARMS
    ]
    history = {
        "protocol_sha256": runner.REFERENCE_PROTOCOL_SHA,
        "complete": True,
        "matched_complete_cases": 8,
        "attempted_generation_calls": 64,
        "models": {
            model: {
                "model_sha256": digest,
                "protocol_sha256": runner.REFERENCE_PROTOCOL_SHA,
                "summary": {"complete": True},
                "rows": rows,
            }
            for model, digest in runner.historic.MODEL_SHA.items()
        },
    }
    monkeypatch.setattr(runner.v1, "_pinned_json", lambda *_: history)
    result = runner._history(probes)
    assert result["kanana"]["constrained"]["accuracy"] == 0.5
    assert result["kanana"]["constrained"]["invalid_negative"] == 8
    rows[0]["request_sha256"] = "not_same_input"
    with pytest.raises(ValueError, match="candidate or request differs"):
        runner._history(probes)


@pytest.fixture
def actual_probe():
    """Build a real candidate from source offsets and stage state, not a mock pair."""
    message = "기기를 접수하고, 배터리가 부풀었어요."
    clauses = split_clauses(message)
    quotes = ("기기를 접수하고, 배터리가 부풀었어요", "배터리가 부풀었어요")
    positions = [(1, clauses[0].index(q), clauses[0].index(q) + len(q)) for q in quotes]
    lattice = _make_lattice(message, clauses, positions)
    labels = {"C001": "hazard_mention"}
    groups = group_event_candidates(lattice)
    state = validate_stage_response(
        1, json.dumps({g.id: "hazard" for g in groups}), message, lattice, labels, {}
    )
    state = validate_stage_response(
        2, json.dumps({g.id: g.id for g in groups}), message, lattice, labels, state
    )
    args = (message, lattice, labels, state)
    fixed_ends = derive_ends(*args, {g.id: g.candidates[0].id for g in groups})
    scope = candidate_scope("pointwise", *args, fixed_ends)
    candidates = {c.id: c.quote for c in lattice.candidates}
    pids = next(iter(scope.values()))
    positive = next(pid for pid in pids if candidates[pid] == quotes[1])
    negative = next(pid for pid in pids if candidates[pid] == quotes[0])
    return SimpleNamespace(
        case={"id": "ES-test", "user_message": message},
        candidate_ids=(positive,),
        positive=positive,
        negative=negative,
        negative_kind="overbroad",
        lattice=lattice,
        record={"labels": labels},
        state=state,
        fixed_ends=fixed_ends,
    )


def _valid_evidence(probe):
    return {
        "input_sha256": runner._digest(runner._pair(probe)),
        "score": 1.0,
        "token_count": 27,
        "latency_ms": 0.5,
        "error": None,
    }


@pytest.mark.parametrize("unexpected", ["unknown", "missing"])
def test_row_rejects_extra_or_missing_evidence_field(actual_probe, unexpected):
    evidence = _valid_evidence(actual_probe)
    if unexpected == "unknown":
        evidence["extra"] = "unexpected"
    else:
        evidence.pop("score")
    with pytest.raises(ValueError, match="evidence fields differ"):
        runner._row(actual_probe, evidence, "sha")


@pytest.mark.parametrize(
    "score, token_count, error",
    [
        (0.1, None, "inference_failure"),
        (None, 27, "inference_failure"),
        (None, None, "unexpected_error"),
    ],
)
def test_row_rejects_inconsistent_failure_evidence(actual_probe, score, token_count, error):
    evidence = {
        **_valid_evidence(actual_probe),
        "score": score,
        "token_count": token_count,
        "error": error,
    }
    with pytest.raises(ValueError, match="invalid failure evidence"):
        runner._row(actual_probe, evidence, "sha")


def test_row_rejects_hash_from_another_real_candidate(actual_probe):
    evidence = _valid_evidence(actual_probe)
    row = runner._row(actual_probe, evidence, "sha")
    assert row["contract_valid"] and row["label"] == "exact"
    negative = SimpleNamespace(**{**vars(actual_probe), "candidate_ids": (actual_probe.negative,)})
    assert runner._pair(actual_probe)["query"] == runner._pair(negative)["query"]
    assert runner._pair(actual_probe)["document"] != runner._pair(negative)["document"]
    # Same original message and cluster, wrong candidate hash: fail before classification.
    evidence["input_sha256"] = runner._digest(runner._pair(negative))
    with pytest.raises(ValueError, match="evidence input differs"):
        runner._row(actual_probe, evidence, "sha")


@pytest.fixture
def archived_protocol(tmp_path, monkeypatch):
    """The reviewed code changed, but exact frozen proof remains replayable."""
    old_blobs = {"experiment.py": b"old experiment", "runner.py": b"old runner"}
    old_sha = {name: hashlib.sha256(blob).hexdigest() for name, blob in old_blobs.items()}
    old_manifest = {"source_manifest": {**old_sha, "stable.py": "same"}, "order": ["ES01-P1"]}
    current_manifest = {
        **old_manifest,
        "source_manifest": {**old_manifest["source_manifest"], "runner.py": "reviewed_hash"},
    }
    protocol = {**old_manifest, "runtime": {"threads": 2}}
    path = tmp_path / "archived-protocol.json"
    path.write_text(json.dumps(protocol))
    monkeypatch.setattr(runner, "PROTOCOL", path)
    monkeypatch.setattr(runner, "FROZEN_PROTOCOL_SHA", runner.prior.sha(path))
    monkeypatch.setattr(runner, "FROZEN_SOURCE_COMMIT", "frozen")
    monkeypatch.setattr(runner, "FROZEN_SOURCES", old_sha)
    monkeypatch.setattr(runner.prior, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "_static_manifest", lambda _: current_manifest)

    def git_show(args, *, cwd):
        assert cwd == tmp_path
        assert args[:2] == ("git", "show")
        revision, filename = args[2].split(":", 1)
        if revision == "HEAD":
            assert filename == path.name
            return path.read_bytes()
        assert revision == "frozen"
        return old_blobs[filename]

    git = Mock(side_effect=git_show)
    monkeypatch.setattr(runner.subprocess, "check_output", git)
    return path, old_blobs, git


def test_archived_fallback_replays_only_exact_frozen_sources(archived_protocol, tmp_path):
    path, _, git = archived_protocol
    protocol, digest = runner.committed_protocol([])
    assert protocol == json.loads(path.read_text())
    assert digest == runner.FROZEN_PROTOCOL_SHA
    assert git.call_count == 3
    # A new inference run may not use the archived source fallback.
    git.reset_mock()
    with pytest.raises(ValueError, match="protocol differs"):
        runner.committed_protocol([], model_directory=tmp_path / "model")
    assert git.call_count == 0


def test_archived_fallback_rejects_changed_blob(archived_protocol):
    _, old_blobs, _ = archived_protocol
    old_blobs["runner.py"] = b"tampered"
    with pytest.raises(ValueError, match="historical source differs"):
        runner.committed_protocol([])


def test_archived_fallback_rejects_other_protocol_hash(archived_protocol):
    path, _, git = archived_protocol
    # Even a semantically identical manifest with changed bytes is not the frozen proof.
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="protocol differs"):
        runner.committed_protocol([])
    assert git.call_count == 0
