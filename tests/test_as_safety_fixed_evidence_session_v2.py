"""Attempt accounting and progress regressions; all runtime calls mocked."""

import json
from pathlib import Path

import pytest

from scripts import as_safety_fixed_evidence_session_v2 as session

PROTOCOL = "a" * 64
STATE = {"container_id": "fixed", "started_at": "fixed", "restart_count": 0}
IDENTITY = ("attested", 10, 11)
RESTARTED = {"container_id": "fixed", "started_at": "changed", "restart_count": 1}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    directory, model, container = tmp_path / "private", tmp_path / "model", "test"
    config = {"fail_at": None, "fail_kind": "runtime", "final_error": False, "transport": {}}
    attempts, preflights, attests, interpreted, checks = [], [], [], [], []
    evidence = {
        "raw": '{"private":"untrusted response"}',
        "finish_reason": "stop",
        "transport_error": None,
        "elapsed_seconds": 0.5,
    }
    plan = []
    for i in range(1, 4):
        messages, fmt = [{"role": "user", "content": f"request {i}"}], {"type": "json_object"}
        plan.append(
            (
                {
                    "item_id": f"T{i}",
                    "arm": "compact",
                    "request_sha256": session.base.digest([messages, fmt]),
                },
                messages,
                fmt,
            )
        )

    def attest(*_):
        attests.append(1)
        if len(attests) > 1 and config["final_error"]:
            raise OSError("final inspect failed")
        return IDENTITY, STATE

    def runtime(*_):
        checks.append("runtime")
        if attempts and len(attempts) == config["fail_at"]:
            if config["fail_kind"] == "exception":
                raise OSError("private runtime detail")
            if config["fail_kind"] == "runtime":
                return RESTARTED
        return STATE

    def model_identity(*_):
        checks.append("identity")
        if attempts and len(attempts) == config["fail_at"] and config["fail_kind"] == "model":
            return ("changed", 10, 11)
        return IDENTITY

    def preflight(messages):
        preflights.append(messages)
        return 40 + len(preflights)

    def attempt(messages, fmt):
        if not preflights:
            return {**evidence, "raw": '{"ready":true}'}
        attempts.append(session.base.digest([messages, fmt]))
        transport = config["transport"].get(len(attempts))
        if transport:
            return {
                **evidence,
                "raw": None,
                "finish_reason": "transport_error",
                "transport_error": transport,
            }
        return dict(evidence)

    def interpret(spec, record, digest):
        assert spec["request_sha256"] == record["request_sha256"]
        assert set(record) == {"request_sha256", "input_tokens", "evidence"}
        interpreted.append(spec["item_id"])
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
    monkeypatch.setattr(session.base.prior, "model_identity", model_identity)
    monkeypatch.setattr(session.sparse, "preflight", preflight)
    monkeypatch.setattr(session.previous, "attempt", attempt)
    plan = tuple(plan)
    return {
        "config": config,
        "directory": directory,
        "plan": plan,
        "attempts": attempts,
        "preflights": preflights,
        "attests": attests,
        "interpreted": interpreted,
        "checks": checks,
        "run": lambda: session.execute(directory, model, container, PROTOCOL, plan, interpret),
        "replay": lambda: session.replay(directory, PROTOCOL, plan, interpret),
    }


def test_broken_pipe_disables_progress_but_finishes_every_slot(rig, monkeypatch):
    progress = []

    def broken_pipe(row, count):
        progress.append((row["item_id"], count))
        raise BrokenPipeError("consumer closed")

    monkeypatch.setattr(session, "_progress", broken_pipe)
    rig["run"]()
    assert progress == [("T1", 1)]
    assert rig["attempts"] == [spec["request_sha256"] for spec, _, _ in rig["plan"]]
    assert rig["checks"] == ["runtime", "identity"] * 9
    assert len(rig["attests"]) == 2
    result = rig["replay"]()
    assert result["complete"] and result["runtime_final_attested"]
    assert result["attested_calls"] == result["attempted_calls"] == 3
    assert result["unattested_attempt"] is None
    assert json.loads((rig["directory"] / "finish.json").read_bytes()) == {
        "attempted_slots": 3,
        "completion_calls": 3,
        "runtime": STATE,
    }


def test_nonbroken_progress_error_propagates(rig, monkeypatch):
    def fail(*_):
        raise ValueError("progress error")

    monkeypatch.setattr(session, "_progress", fail)
    with pytest.raises(ValueError, match="progress error"):
        rig["run"]()
    assert len(rig["attempts"]) == 1
    assert not (rig["directory"] / "finish.json").exists()
    assert not rig["replay"]()["complete"]


@pytest.mark.parametrize("slot,kind", [(1, "runtime"), (2, "model"), (3, "exception")])
def test_post_response_failure_counts_attempt_but_never_interprets_it(rig, slot, kind):
    rig["config"].update(fail_at=slot, fail_kind=kind)
    rig["run"]()
    assert len(rig["attempts"]) == slot
    assert len(rig["attests"]) == 1
    assert rig["interpreted"] == [f"T{i}" for i in range(1, slot)]
    assert not (rig["directory"] / "finish.json").exists()
    raw = (rig["directory"] / f"{slot:03}.json").read_bytes()
    record = json.loads(raw)
    assert record["attempt_attestation"] == "failed_after_completion"
    assert record["evidence"]["raw"]
    result = rig["replay"]()
    assert result["attempted_calls"] == slot and result["attested_calls"] == slot - 1
    assert len(result["rows"]) == slot - 1
    assert rig["interpreted"] == [f"T{i}" for i in range(1, slot)] * 2
    assert not result["complete"] and not result["runtime_final_attested"]
    assert result["unattested_attempt"] == {
        "index": slot,
        "item_id": f"T{slot}",
        "arm": "compact",
        "request_sha256": rig["plan"][slot - 1][0]["request_sha256"],
        "input_tokens": 40 + slot,
        "evidence_sha256": session.base.sha(raw),
        "status": "post_attempt_attestation_failed",
    }
    assert "private runtime detail" not in json.dumps(result)
    assert "untrusted response" not in json.dumps(result)


@pytest.mark.parametrize(
    "mutation",
    ["bad_marker", "wrong_request", "token_bool", "extra", "evidence", "finish", "later_slot"],
)
def test_replay_rejects_tampered_terminal_record(rig, mutation):
    rig["config"]["fail_at"] = 1
    rig["run"]()
    directory = rig["directory"]
    path = directory / "001.json"
    record = json.loads(path.read_bytes())
    if mutation == "bad_marker":
        record["attempt_attestation"] = "success"
    elif mutation == "wrong_request":
        record["request_sha256"] = "f" * 64
    elif mutation == "token_bool":
        record["input_tokens"] = True
    elif mutation == "extra":
        record["extra"] = "unexpected"
    elif mutation == "evidence":
        record["evidence"]["finish_reason"] = "unexpected"
    elif mutation == "finish":
        session.private_write(
            directory,
            "finish.json",
            {"attempted_slots": 1, "completion_calls": 1, "runtime": STATE},
        )
    else:
        session.private_write(directory, "002.json", record)
    if mutation not in {"finish", "later_slot"}:
        path.write_bytes(session.base.bytes_json(record))
    with pytest.raises(ValueError):
        rig["replay"]()
    assert rig["interpreted"] == []


def test_unattested_replay_reads_marker_once(rig, monkeypatch):
    rig["config"]["fail_at"] = 1
    rig["run"]()
    path = rig["directory"] / "001.json"
    original, read_bytes = path.read_bytes(), Path.read_bytes
    reads = []

    def read_once(self):
        if self == path:
            reads.append(self)
            return original if len(reads) == 1 else b"{}"
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    result = rig["replay"]()
    assert reads == [path]
    assert result["unattested_attempt"]["evidence_sha256"] == session.base.sha(original)
    assert result["rows"] == [] and not result["complete"]


def test_final_attestation_error_propagates(rig):
    rig["config"]["final_error"] = True
    with pytest.raises(OSError, match="final inspect"):
        rig["run"]()
    assert len(rig["attempts"]) == 3
    assert not (rig["directory"] / "finish.json").exists()
    result = rig["replay"]()
    assert result["attempted_calls"] == result["attested_calls"] == 3
    assert not result["complete"] and not result["runtime_final_attested"]
    assert result["unattested_attempt"] is None


def test_failure_between_preflight_and_attempt_does_not_create_marker(rig, monkeypatch):
    def change_during_preflight(messages):
        rig["preflights"].append(messages)
        monkeypatch.setattr(session.base.runtime, "runtime_check", lambda *_: RESTARTED)
        return 45

    monkeypatch.setattr(session.sparse, "preflight", change_during_preflight)
    with pytest.raises(ValueError, match="after preflight before completion"):
        rig["run"]()
    assert not rig["attempts"] and not rig["interpreted"]
    result = rig["replay"]()
    assert result["attempted_calls"] == result["attested_calls"] == 0
    assert result["unattested_attempt"] is None and not result["complete"]


@pytest.mark.parametrize(
    "transport,slot,complete",
    [("http_error", 1, True), ("timeout", 1, False), ("timeout", 3, False)],
)
def test_attested_transport_failure_policy_unchanged(rig, transport, slot, complete):
    rig["config"]["transport"] = {slot: transport}
    rig["run"]()
    result = rig["replay"]()
    expected = 3 if complete else slot
    assert len(rig["attempts"]) == result["attempted_calls"] == result["attested_calls"] == expected
    assert result["rows"][slot - 1]["transport_error"] == transport
    assert result["unattested_attempt"] is None and result["complete"] is complete
    assert result["runtime_final_attested"] is True
