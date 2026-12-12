"""Run/replay tests for the fixed candidate-ID selection protocol (no model calls)."""

import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pytest

from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_negation_scope_ids as runner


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
    calls, attests, runtime_checks, identity_checks, token_checks, order = ([], [], [], [], [], [])

    def attest(container_arg, model_arg, alias, docker_arg):
        attests.append((container_arg, model_arg, alias, docker_arg))
        order.append("attest")
        return identity, state

    def runtime_check(container_arg, model_arg, docker_arg):
        runtime_checks.append((container_arg, model_arg, docker_arg))
        order.append("runtime")
        return state

    def model_identity(model_arg):
        identity_checks.append(model_arg)
        order.append("identity")
        return identity

    def preflight(messages):
        token_checks.append(messages)
        order.append("preflight")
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
                order.append("warmup")
                if warm_error is not None:
                    raise TransportError(warm_error)
                return Completion(content=warm, finish_reason=finish)
            order.append("attempt")
            outcome = next(remaining)
            if outcome is not None:
                raise TransportError(outcome)
            # Return a real allowed core ID if an inventory is nonempty, not a
            # hidden/unretained candidate. This exercises resolution in replay.
            inv = runner.inventories(runner.SELECTED)[plan[len(calls) - 2][0]["item_id"]]
            core_id = inv.core[0].id if inv.core else None
            raw = json.dumps({"core_id": core_id, "cues": []})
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
        "order": order,
        "configure": configure,
    }


def execute(rig):
    return runner.run(rig["directory"], rig["model"], rig["container"])


def _positions(candidates):
    return tuple((c.clause_index, c.start, c.end) for c in candidates)


def test_actual_frozen_coverage_has_six_combinations_and_same_id_sets():
    expected = {
        f"{mode}_w{width}" for mode in ("surface", "morphology", "union") for width in (5, 8)
    }
    cohort = runner.items()
    assert len(cohort) == 26
    assert Counter(i["scope"] for i in cohort) == {"fresh": 22, "historical_regression": 4}
    assert len({i["id"] for i in cohort}) == 26
    assert set(runner.CONFIGS) == expected
    assert runner.SELECTED == "morphology_w8"
    for config in sorted(expected):
        data = runner.inventories(config)
        assert set(data) == {i["id"] for i in cohort}
        for item in cohort:
            inv = data[item["id"]]
            assert inv.coordinate == tuple(item["coordinate"])
            assert inv.mode == runner.CONFIGS[config][0]
            assert inv.core == inv.generated_core[:32]
            assert inv.cues == inv.generated_cues[:80]
    assert runner.coverage_check() == runner.base.sha(runner.COVERAGE.read_bytes())


def test_actual_morphology_and_union_width8_have_identical_ranked_source_coordinates():
    # Do not equate inventory dataclasses (mode differs). Compare coordinates
    # and source identity for BOTH complete and retained role memberships.
    morphology = runner.inventories("morphology_w8")
    union = runner.inventories("union_w8")
    for iid, inv in morphology.items():
        other = union[iid]
        assert other.source_sha256 == inv.source_sha256
        assert other.coordinate == inv.coordinate
        for role in ("core", "cues", "generated_core", "generated_cues"):
            assert _positions(getattr(inv, role)) == _positions(getattr(other, role))


def test_only_26_id_requests_and_historical_baseline_rows_reused(plan, monkeypatch):
    cohort = runner.items()
    old = runner.old_result()
    assert runner.PREVIOUS_SHA == runner.base.sha(runner.PREVIOUS_RESULT.read_bytes())
    assert old["model_sha256"] == runner.base.MODELS["kanana"]
    assert len(old["rows"]) == 78
    baseline = [r for r in old["rows"] if r["arm"] == "baseline"]
    assert len(baseline) == 26
    assert {r["item_id"] for r in baseline} == {i["id"] for i in cohort}
    inventories = runner.inventories(runner.SELECTED)
    assert len(plan) == 26
    assert len({spec["request_sha256"] for spec, _, _ in plan}) == 26
    for item, (spec, messages, fmt) in zip(cohort, plan, strict=True):
        inv = inventories[item["id"]]
        assert spec == {
            "item_id": item["id"],
            "request_sha256": runner.base.digest([messages, fmt]),
            "inventory_sha256": runner.base.digest(asdict(inv)),
        }
        assert runner.ids.build_request(item["message"], item["coordinate"], inv) == (messages, fmt)
        assert "gold" not in json.dumps([messages, fmt], ensure_ascii=False).lower()

    def check_baseline(items, baseline_rows, scope_rows):
        assert items == cohort
        assert baseline_rows == baseline
        assert scope_rows == ["only-new-id-rows"]
        return "occurrence"

    def check_selection(items, invs, scope_rows):
        assert items == cohort
        assert invs == inventories
        assert scope_rows == ["only-new-id-rows"]
        return "selection"

    monkeypatch.setattr(runner, "summarize_id_occurrence", check_baseline)
    monkeypatch.setattr(runner, "selection_availability", check_selection)
    assert runner.summarize(["only-new-id-rows"]) == {
        "selection": "selection",
        "occurrence": "occurrence",
    }


@pytest.mark.parametrize(
    "outcomes,complete",
    [
        pytest.param(("timeout",), False, id="fatal-first-slot"),
        pytest.param(("http_error", None, "timeout"), False, id="continuable-then-fatal"),
        pytest.param(("http_error", *([None] * 25)), True, id="continuable-full-run"),
        pytest.param((*([None] * 25), "timeout"), False, id="fatal-final-slot"),
    ],
)
def test_real_runtime_wrapper_attempts_once_and_replays(rig, plan, outcomes, complete):
    remaining = rig["configure"](outcomes)
    result = execute(rig)
    n = len(outcomes)
    expected_plan = [spec for spec, *_ in plan[:n]]
    assert list(remaining) == []
    assert rig["calls"] == [rig["warm_sha"], *(spec["request_sha256"] for spec in expected_plan)]
    assert len(set(rig["calls"])) == n + 1
    assert result["planned_calls"] == 26
    assert result["attempted_calls"] == n
    assert result["runtime_final_attested"] is True
    assert result["complete"] is complete
    assert (result["summary"] is not None) is complete
    assert result["previous_result_sha256"] == runner.PREVIOUS_SHA
    assert result["coverage_sha256"] == runner.coverage_check()
    assert len(result["rows"]) == n
    assert Counter(row["status"] for row in result["rows"]) == Counter(
        "transport:" + outcome if outcome is not None else "ok" for outcome in outcomes
    )
    container, model, docker = rig["container"], rig["model"], rig["docker"]
    assert rig["attests"] == [(container, model, "kanana", docker)] * 2
    # Uses real v2 runtime wrapper: before and after preflight, then after
    # completion. An inference call cannot be substituted for a preflight.
    assert rig["identity_checks"] == [model] * (3 * n)
    assert rig["runtime_checks"] == [(container, model, docker)] * (3 * n)
    assert rig["token_checks"] == [messages for _, messages, _ in plan[:n]]
    one_slot_order = [
        "runtime",
        "identity",
        "preflight",
        "runtime",
        "identity",
        "attempt",
        "runtime",
        "identity",
    ]
    assert rig["order"] == ["attest", "warmup", *(one_slot_order * n), "attest"]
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
        assert all(row[k] == spec[k] for k in ("item_id", "request_sha256", "inventory_sha256"))
        assert row["input_tokens"] == 100 + i
        assert row["evidence_sha256"] == runner.base.sha(raw)
        assert evidence["transport_error"] == row["transport_error"] == outcome
        assert row["cues"] == []
        if outcome is None:
            inv = runner.inventories(runner.SELECTED)[spec["item_id"]]
            if inv.core:
                candidate = inv.core[0]
                assert row["core"] == {
                    "clause_index": candidate.clause_index,
                    "start": candidate.start,
                    "end": candidate.end,
                    "quote": candidate.quote,
                }
            else:
                assert row["core"] is None
        else:
            assert row["core"] is None
            assert row["finish_reason"] == "transport_error"
            assert evidence["raw"] is None
    assert runner.replay(directory) == result
    assert len(rig["calls"]) == n + 1


@pytest.mark.parametrize(
    "warm,finish,warm_error",
    [
        ("", "stop", None),
        ('{"ready":false}', "stop", None),
        ('{"ready":true,"extra":0}', "stop", None),
        ('{"ready":true}', "length", None),
        ('{"ready":true,"ready":true}', "stop", None),
        ("", "stop", "http_error"),
        ("", "stop", "timeout"),
    ],
)
def test_bad_warmup_stops_before_preflight_or_assessment(rig, warm, finish, warm_error):
    remaining = rig["configure"](warm=warm, finish=finish, warm_error=warm_error)
    with pytest.raises(ValueError, match="private warmup readiness differs"):
        execute(rig)
    assert list(remaining) == []
    assert rig["calls"] == [rig["warm_sha"]]
    assert rig["order"] == ["attest", "warmup"]
    directory = rig["directory"]
    assert {p.name for p in directory.iterdir()} == {"start.json", "warmup.json"}
    with pytest.raises(ValueError, match="private warmup readiness differs"):
        runner.replay(directory)
    assert rig["calls"] == [rig["warm_sha"]]


def test_replay_reads_and_hashes_same_slot_bytes_once(rig, monkeypatch):
    rig["configure"]((None, "timeout"))
    original = execute(rig)
    path = rig["directory"] / "001.json"
    first = path.read_bytes()
    tampered = json.loads(first)
    tampered["evidence"]["raw"] = '{"core_id":null,"cues":[]}'
    changed = runner.base.bytes_json(tampered)
    original_read = Path.read_bytes
    reads = Counter()

    def read_once(self):
        if self == path:
            reads[self] += 1
            return first if reads[self] == 1 else changed
        return original_read(self)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    replayed = runner.replay(rig["directory"])
    assert reads[path] == 1
    assert replayed == original
    assert replayed["rows"][0]["evidence_sha256"] == runner.base.sha(first)


@pytest.mark.parametrize(
    "kind", ("existing_result", "dangling_link", "inside_private", "missing_parent")
)
def test_cli_refuses_output_path_before_model_call(tmp_path, monkeypatch, kind):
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
        pytest.fail("unsafe output path must be rejected before inference")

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
            "fake",
            "--result",
            str(result),
        ],
    )
    with pytest.raises((ValueError, FileExistsError)):
        runner.main()
    assert not private.exists()
    if kind == "existing_result":
        assert result.read_text() == "untouched"
