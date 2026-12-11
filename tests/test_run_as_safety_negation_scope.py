"""Run/replay regressions using the actual frozen source-only comparison plan."""

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_negation_scope as runner


@pytest.fixture(scope="module")
def plan():
    return list(runner.planned())


@pytest.fixture
def rig(monkeypatch, plan, tmp_path):
    state = {"container_id": "id", "started_at": "now", "restart_count": 0}
    identity = ("mock-model",)
    docker = object()
    model = tmp_path / "unused-model"
    container = "fake-container"
    directory = tmp_path / "private"
    calls, attests, runtime_checks, identity_checks, token_checks = [], [], [], [], []

    def attest(container_arg, model_arg, alias, docker_arg):
        attests.append((container_arg, model_arg, alias, docker_arg))
        return identity, state

    def runtime_check(container_arg, model_arg, docker_arg):
        runtime_checks.append((container_arg, model_arg, docker_arg))
        return state

    def model_identity(model_arg):
        identity_checks.append(model_arg)
        return identity

    def preflight(messages):
        token_checks.append(messages)
        return 100 + len(token_checks)

    monkeypatch.setattr(runner, "check", lambda: "a" * 64)
    monkeypatch.setattr(runner, "local_docker", lambda: docker)
    monkeypatch.setattr(runner.base, "_attest", attest)
    monkeypatch.setattr(runner.base.runtime, "runtime_check", runtime_check)
    monkeypatch.setattr(runner.base.prior, "model_identity", model_identity)
    monkeypatch.setattr(runner.sparse, "preflight", preflight)

    warm_messages, warm_schema = runner.base._warmup_request()
    warm_sha = runner.base.digest([warm_messages, {"type": "json_object", "schema": warm_schema}])

    def configure(outcomes=(), *, warm='{"ready":true}', finish="stop", warm_error=None):
        remaining = iter(outcomes)

        def post(messages, fmt, *, policy):
            assert policy == runner.base.POLICY
            calls.append(runner.base.digest([messages, fmt]))
            if len(calls) == 1:
                if warm_error is not None:
                    raise TransportError(warm_error)
                return Completion(content=warm, finish_reason=finish)
            outcome = next(remaining)
            if outcome is not None:
                raise TransportError(outcome)
            spec = plan[len(calls) - 2][0]
            raw = {
                "scope": '{"core":null,"cues":[]}',
                "gate": '{"decision":"no"}',
                "baseline": '{"decision":"observed"}',
            }[spec["arm"]]
            return Completion(content=raw, finish_reason="stop")

        monkeypatch.setattr(runner.previous, "post_json_completion", post)
        return remaining

    return {
        "state": state,
        "model": model,
        "container": container,
        "docker": docker,
        "directory": directory,
        "calls": calls,
        "warm_sha": warm_sha,
        "attests": attests,
        "runtime_checks": runtime_checks,
        "identity_checks": identity_checks,
        "token_checks": token_checks,
        "configure": configure,
    }


def execute(rig):
    return runner.run(rig["directory"], rig["model"], rig["container"])


def test_actual_plan_rotates_in_order_without_label_leak(plan):
    assert len(plan) == 78
    assert len({spec["request_sha256"] for spec, _, _ in plan}) == 78
    fresh = runner.cohort()
    regression = runner.regression_cohort()
    assert len(fresh) == 22
    assert len(regression) == 4
    for i, item in enumerate((*fresh, *regression)):
        rows = plan[i * 3 : i * 3 + 3]
        rotation = i % 3
        assert [spec["arm"] for spec, _, _ in rows] == list(
            runner.ARMS[rotation:] + runner.ARMS[:rotation]
        )
        for spec, messages, fmt in rows:
            assert spec == {
                "item_id": item["id"],
                "arm": spec["arm"],
                "request_sha256": runner.base.digest([messages, fmt]),
            }
            # Alter every truth-only field but not the fixed source or coordinate.
            changed = dict(item)
            for key in (
                "id",
                "core_expected",
                "cues_expected",
                "case_id",
                "pair_id",
                "occurrence_expected",
                "product_relation",
                "scope",
            ):
                changed[key] = "GOLD_MUST_NOT_LEAK"
            assert runner.request(spec["arm"], changed) == (messages, fmt)
            assert "GOLD_MUST_NOT_LEAK" not in json.dumps([messages, fmt])


@pytest.mark.parametrize(
    "outcomes,complete",
    [
        pytest.param(("timeout",), False, id="fatal-first-slot"),
        pytest.param(("http_error", None, "timeout"), False, id="continuable-then-fatal"),
        pytest.param(("http_error", *([None] * 77)), True, id="continuable-full-run"),
        pytest.param((*([None] * 77), "timeout"), False, id="fatal-final-slot"),
    ],
)
def test_real_loop_counts_and_preserves_each_attempt_once(rig, plan, outcomes, complete):
    remaining = rig["configure"](outcomes)
    result = execute(rig)
    n = len(outcomes)
    expected_plan = [spec for spec, *_ in plan[:n]]
    assert list(remaining) == []
    assert rig["calls"] == [rig["warm_sha"], *(spec["request_sha256"] for spec in expected_plan)]
    assert len(set(rig["calls"])) == n + 1
    assert result["planned_calls"] == 78
    assert result["attempted_calls"] == n
    assert result["runtime_final_attested"] is True
    assert result["complete"] is complete
    assert (result["summary"] is not None) is complete
    assert len(result["rows"]) == n
    assert Counter(row["status"] for row in result["rows"]) == Counter(
        "transport:" + outcome if outcome is not None else "ok" for outcome in outcomes
    )
    container, model, docker = rig["container"], rig["model"], rig["docker"]
    assert rig["attests"] == [(container, model, "kanana", docker)] * 2
    assert rig["identity_checks"] == [model] * (2 * n)
    assert rig["runtime_checks"] == [(container, model, docker)] * (2 * n)
    assert rig["token_checks"] == [messages for _, messages, _ in plan[:n]]
    directory = rig["directory"]
    assert {p.name for p in directory.iterdir()} == {
        "start.json",
        "warmup.json",
        "finish.json",
        *(f"{i:03}.json" for i in range(1, n + 1)),
    }
    assert json.loads((directory / "finish.json").read_bytes()) == {
        "attempted_slots": n,
        "completion_calls": n,
        "runtime": rig["state"],
    }
    for i, (row, outcome, spec) in enumerate(
        zip(result["rows"], outcomes, expected_plan, strict=True), 1
    ):
        raw = (directory / f"{i:03}.json").read_bytes()
        evidence = json.loads(raw)["evidence"]
        assert all(row[k] == spec[k] for k in ("item_id", "arm", "request_sha256"))
        assert row["input_tokens"] == 100 + i
        assert row["evidence_sha256"] == runner.base.sha(raw)
        assert evidence["transport_error"] == row["transport_error"] == outcome
        if outcome is None:
            assert row["status"] == "ok"
            if spec["arm"] == "scope":
                assert row["core"] is None and row["cues"] == []
            else:
                assert row["decision"] == ("observed" if spec["arm"] == "baseline" else "no")
        else:
            assert row["status"] == f"transport:{outcome}"
            if spec["arm"] == "scope":
                assert row["core"] is None and row["cues"] == []
            else:
                assert row["decision"] is None
            assert row["finish_reason"] == "transport_error"
            assert evidence["raw"] is None
    assert runner.replay(directory) == result
    assert len(rig["calls"]) == n + 1


@pytest.mark.parametrize(
    "warm,finish,warm_error",
    [
        ("", "stop", None),
        ("  ", "stop", None),
        ('{"ready":false}', "stop", None),
        ('{"ready":1}', "stop", None),
        ('{"ready":true,"extra":0}', "stop", None),
        ('{"ready":true}', "length", None),
        ('{"ready":true,"ready":true}', "stop", None),
        ("", "stop", "http_error"),
        ("", "stop", "timeout"),
    ],
)
def test_bad_warmup_never_reaches_assessment(rig, warm, finish, warm_error):
    remaining = rig["configure"](warm=warm, finish=finish, warm_error=warm_error)
    with pytest.raises(ValueError, match="private warmup readiness differs"):
        execute(rig)
    assert list(remaining) == []
    assert rig["calls"] == [rig["warm_sha"]]
    assert not rig["runtime_checks"] and not rig["token_checks"]
    directory = rig["directory"]
    assert {p.name for p in directory.iterdir()} == {"start.json", "warmup.json"}
    with pytest.raises(ValueError, match="private warmup readiness differs"):
        runner.replay(directory)
    assert rig["calls"] == [rig["warm_sha"]]


def test_replay_reads_hashes_and_parses_each_slot_from_same_buffer(rig, monkeypatch):
    rig["configure"]((None, "timeout"))
    original = execute(rig)
    path = rig["directory"] / "001.json"
    first = path.read_bytes()
    tampered = json.loads(first)
    tampered["evidence"]["raw"] = '{"decision":"nonoccurring"}'
    changed = runner.base.bytes_json(tampered)
    original_read = Path.read_bytes
    reads = Counter()

    def read_once(self):
        if self == path:
            reads[self] += 1
            # Any accidental second read would pair 'observed' bytes with a new decision.
            return first if reads[self] == 1 else changed
        return original_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    replayed = runner.replay(rig["directory"])
    assert reads[path] == 1
    assert replayed == original
    assert replayed["rows"][0]["decision"] == "observed"
    assert replayed["rows"][0]["evidence_sha256"] == runner.base.sha(first)


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("wrong_attempted", "finish attestation differs"),
        ("wrong_completion", "finish attestation differs"),
        ("bool_counter", "finish attestation differs"),
        ("runtime", "finish attestation differs"),
        ("extra_slot", "evidence sequence differs"),
        ("wrong_request_hash", "record request/token differs"),
        ("token_bool", "record request/token differs"),
        ("token_over_limit", "record request/token differs"),
    ],
)
def test_replay_fails_closed_on_accounting_or_request_mutation(rig, mutation, error):
    rig["configure"](("timeout",))
    execute(rig)
    directory = rig["directory"]
    finish = directory / "finish.json"
    record = directory / "001.json"
    if mutation == "extra_slot":
        runner.private_write(directory, "002.json", json.loads(record.read_bytes()))
    else:
        path = (
            finish
            if mutation in {"wrong_attempted", "wrong_completion", "bool_counter", "runtime"}
            else record
        )
        value = json.loads(path.read_bytes())
        if mutation == "wrong_attempted":
            value["attempted_slots"] = 2
        elif mutation == "wrong_completion":
            value["completion_calls"] = 0
        elif mutation == "bool_counter":
            value["attempted_slots"] = True
        elif mutation == "runtime":
            value["runtime"]["container_id"] = "changed"
        elif mutation == "wrong_request_hash":
            value["request_sha256"] = "b" * 64
        elif mutation == "token_bool":
            value["input_tokens"] = True
        else:
            value["input_tokens"] = 4096 - runner.base.POLICY.max_tokens + 1
        path.write_bytes(runner.base.bytes_json(value))
    with pytest.raises(ValueError, match=error):
        runner.replay(directory)


def test_pin_requires_exact_manifest_and_committed_bytes(tmp_path, monkeypatch):
    protocol = tmp_path / "protocol.json"
    manifest = {"plan": [{"request_sha256": "a" * 64}]}
    raw = runner.base.bytes_json(manifest)
    protocol.write_bytes(raw)
    monkeypatch.setattr(runner, "PROTOCOL", protocol)
    monkeypatch.setattr(runner, "manifest", lambda: manifest)
    monkeypatch.setattr(runner.base, "ROOT", tmp_path)
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *_, **__: raw)
    assert runner.check() == runner.base.sha(raw)
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *_, **__: b"different")
    with pytest.raises(ValueError, match="protocol must be committed"):
        runner.check()
    assert runner.check(False) == runner.base.sha(raw)
    protocol.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="fixed negation scope protocol differs"):
        runner.check(False)
    path = tmp_path / "link.json"
    protocol.write_bytes(raw)
    path.symlink_to(protocol)
    monkeypatch.setattr(runner, "PROTOCOL", path)
    with pytest.raises(ValueError, match="fixed negation scope protocol differs"):
        runner.check(False)


@pytest.mark.parametrize(
    "kind", ("existing_result", "dangling_link", "inside_private", "missing_parent")
)
def test_cli_refuses_unsafe_result_before_model_call(tmp_path, monkeypatch, kind):
    private = tmp_path / "private"
    result = tmp_path / "result.json"
    if kind == "existing_result":
        result.write_text("untouched")
    elif kind == "dangling_link":
        result.symlink_to(tmp_path / "missing")
    elif kind == "inside_private":
        result = private / "result.json"
    else:
        result = tmp_path / "missing-parent" / "result.json"

    def must_not_run(*_):
        pytest.fail("unsafe output must be rejected before inference")

    monkeypatch.setattr(runner, "run", must_not_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "runner",
            "--run",
            "--private-dir",
            str(private),
            "--model-path",
            str(tmp_path / "model.gguf"),
            "--container",
            "test",
            "--result",
            str(result),
        ],
    )
    with pytest.raises((FileExistsError, ValueError)):
        runner.main()
    assert not private.exists()
    if kind == "existing_result":
        assert result.read_text() == "untouched"


def test_cli_checks_output_again_after_execution(tmp_path, monkeypatch):
    result = tmp_path / "result.json"
    private = tmp_path / "private"

    def simulate_competing_result(*_):
        result.write_text("already present")
        return {"complete": True}

    monkeypatch.setattr(runner, "run", simulate_competing_result)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "runner",
            "--run",
            "--private-dir",
            str(private),
            "--model-path",
            str(tmp_path / "model.gguf"),
            "--container",
            "test",
            "--result",
            str(result),
        ],
    )
    with pytest.raises(FileExistsError):
        runner.main()
    assert result.read_text() == "already present"
