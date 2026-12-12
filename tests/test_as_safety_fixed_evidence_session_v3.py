"""Cross-phase runtime pinning regressions; no model or Docker calls."""

import json
from pathlib import Path

import pytest

from scripts import as_safety_fixed_evidence_session_v2 as v2
from scripts import as_safety_fixed_evidence_session_v3 as session

PROTOCOL = "a" * 64
STATE = {"container_id": "fixed", "started_at": "initial", "restart_count": 0}
REPLACED = {"container_id": "different", "started_at": "replaced", "restart_count": 0}
IDENTITY = ("attested-model", 10, 11)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    directory, model, container = tmp_path / "private", tmp_path / "model", "same-container-name"
    config = {"capture": STATE, "final": STATE, "fail_slot": None, "transport": None}
    calls, attests, preflights, model_calls, interpretations = [], [], [], [], []
    evidence = {
        "raw": '{"private":"untrusted response"}',
        "finish_reason": "stop",
        "transport_error": None,
        "elapsed_seconds": 0.5,
    }
    plan = []
    for i in range(2):
        messages, fmt = [{"role": "user", "content": f"request {i}"}], {"type": "json_object"}
        spec = {
            "item_id": f"T{i}",
            "arm": "relation",
            "request_sha256": session.base.digest([messages, fmt]),
        }
        plan.append((spec, messages, fmt))
    plan = tuple(plan)

    def attest(*_):
        attests.append(config["capture"] if not attests else config["final"])
        return IDENTITY, attests[-1]

    def runtime(*_):
        if model_calls and len(model_calls) == config["fail_slot"]:
            return REPLACED
        return config["capture"]

    def preflight(messages):
        preflights.append(messages)
        return 100

    def attempt(messages, fmt):
        calls.append(messages)
        if not preflights:
            return {**evidence, "raw": '{"ready":true}'}
        model_calls.append(session.base.digest([messages, fmt]))
        if config["transport"] and len(model_calls) == 1:
            return {
                **evidence,
                "raw": None,
                "finish_reason": "transport_error",
                "transport_error": config["transport"],
            }
        return dict(evidence)

    def interpret(spec, record, digest):
        assert spec["request_sha256"] == record["request_sha256"]
        interpretations.append(spec["item_id"])
        outcome = record["evidence"]
        return {
            **spec,
            "status": session.sparse.evidence_status(outcome),
            "elapsed_seconds": outcome["elapsed_seconds"],
            "transport_error": outcome["transport_error"],
            "evidence_sha256": digest,
        }

    monkeypatch.setattr(session, "local_docker", lambda: object())
    monkeypatch.setattr(session.base, "_attest", attest)
    monkeypatch.setattr(session.base.runtime, "runtime_check", runtime)
    monkeypatch.setattr(session.base.prior, "model_identity", lambda *_: IDENTITY)
    monkeypatch.setattr(session.sparse, "preflight", preflight)
    monkeypatch.setattr(session.previous, "attempt", attempt)
    return {
        "config": config,
        "directory": directory,
        "calls": calls,
        "attests": attests,
        "preflights": preflights,
        "model_calls": model_calls,
        "interpretations": interpretations,
        "run": lambda expected=STATE: session.execute(
            directory, model, container, PROTOCOL, plan, interpret, expected_runtime=expected
        ),
        "replay": lambda expected=STATE: session.replay(
            directory, PROTOCOL, plan, interpret, expected_runtime=expected
        ),
        "replay_v2": lambda: v2.replay(directory, PROTOCOL, plan, interpret),
    }


@pytest.mark.parametrize("capture", [REPLACED, STATE | {"started_at": "changed"}])
def test_capture_rejects_replaced_runtime_before_directory_or_any_request(rig, capture):
    # Simulate replacement after a caller had checked STATE. V3 must compare
    # against this *internally captured* runtime, not trust the old check.
    rig["config"]["capture"] = capture
    with pytest.raises(ValueError, match="captured runtime differs from prior phase"):
        rig["run"]()
    assert rig["attests"] == [capture]
    assert rig["calls"] == rig["preflights"] == rig["model_calls"] == []
    assert not rig["directory"].exists()


@pytest.mark.parametrize(
    "expected", [False, {}, STATE | {"restart_count": False}, STATE | {"extra": 0}]
)
def test_bad_expected_runtime_rejected_before_attestation(rig, expected):
    with pytest.raises(ValueError, match="expected runtime"):
        rig["run"](expected)
    assert not rig["attests"] and not rig["calls"] and not rig["directory"].exists()


def test_non_native_captured_state_never_accepted_as_expected(rig):
    rig["config"]["capture"] = STATE | {"restart_count": False}
    with pytest.raises(ValueError, match="captured runtime state"):
        rig["run"]()
    assert not rig["calls"] and not rig["directory"].exists()


def test_expected_snapshot_cannot_be_mutated_by_attestation(rig, monkeypatch):
    expected = dict(STATE)

    def replaced(*_):
        expected.update(REPLACED)
        return IDENTITY, expected

    monkeypatch.setattr(session.base, "_attest", replaced)
    with pytest.raises(ValueError, match="captured runtime differs from prior phase"):
        rig["run"](expected)
    assert not rig["calls"] and not rig["directory"].exists()


def test_valid_expected_runtime_preserves_v2_evidence_layout(rig):
    rig["run"]()
    result = rig["replay"]()
    assert result == rig["replay_v2"]()
    assert result["complete"] and result["runtime_final_attested"]
    assert result["attempted_calls"] == result["attested_calls"] == 2
    assert len(rig["calls"]) == 3  # warmup + 2 measured completions
    for file in ("start.json", "finish.json"):
        assert json.loads((rig["directory"] / file).read_bytes())["runtime"] == STATE


def test_selection_phase_can_capture_unconstrained_initial_runtime(rig):
    rig["run"](None)
    assert rig["replay"](None)["complete"]


def test_replay_requires_matching_recorded_runtime_before_interpretation(rig):
    rig["run"]()
    before = list(rig["interpretations"])
    with pytest.raises(ValueError, match="captured runtime differs from prior phase"):
        rig["replay"](REPLACED)
    assert rig["interpretations"] == before


def test_replay_reads_expected_runtime_start_once(rig, monkeypatch):
    rig["run"]()
    path = rig["directory"] / "start.json"
    before, read = path.read_bytes(), Path.read_bytes
    reads = []

    def read_once(self):
        if self == path:
            reads.append(self)
            return before if len(reads) == 1 else b"{}"
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    assert rig["replay"]()["complete"]
    assert reads == [path]


def test_broken_pipe_progress_remains_best_effort(rig, monkeypatch):
    progress = []

    def broken_pipe(*_):
        progress.append(1)
        raise BrokenPipeError("closed")

    monkeypatch.setattr(v2, "_progress", broken_pipe)
    rig["run"]()
    assert progress == [1]
    assert rig["replay"]()["complete"]


def test_post_attempt_runtime_change_retains_unscored_attempt_marker(rig):
    rig["config"]["fail_slot"] = 1
    rig["run"]()
    result = rig["replay"]()
    assert result == rig["replay_v2"]()
    assert result["attempted_calls"] == 1 and result["attested_calls"] == 0
    assert result["unattested_attempt"]["status"] == "post_attempt_attestation_failed"
    assert not result["complete"] and result["rows"] == []
    assert rig["interpretations"] == []
    assert not (rig["directory"] / "finish.json").exists()


def test_final_runtime_mismatch_keeps_incomplete_evidence(rig):
    rig["config"]["final"] = REPLACED
    with pytest.raises(ValueError, match="final runtime differs"):
        rig["run"]()
    result = rig["replay"]()
    assert result["attempted_calls"] == result["attested_calls"] == 2
    assert not result["complete"] and not (rig["directory"] / "finish.json").exists()


@pytest.mark.parametrize(
    "transport,complete,attempted", [("http_error", True, 2), ("timeout", False, 1)]
)
def test_transport_failure_policy_preserved(rig, transport, complete, attempted):
    rig["config"]["transport"] = transport
    rig["run"]()
    result = rig["replay"]()
    assert result == rig["replay_v2"]()
    assert result["complete"] is complete and result["attempted_calls"] == attempted
