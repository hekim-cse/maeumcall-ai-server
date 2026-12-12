"""Fixed 52-slot compact/grouped execution regressions with fake model transport."""

import json
import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pytest

from experiments.as_safety_v2.transport import Completion, TransportError
from scripts import run_as_safety_negation_scope_pruning as runner


@pytest.fixture(scope="module")
def plan():
    return tuple(runner.planned())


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
    monkeypatch.setattr(runner, "coverage_check", lambda: "b" * 64)
    monkeypatch.setattr(runner.session, "local_docker", lambda: docker)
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
            item_plan = runner.inventories(runner.SELECTED)[plan[len(calls) - 2][0]["item_id"]]
            core_id = item_plan.inventory.core[0].id if item_plan.inventory.core else None
            raw = json.dumps({"core_id": core_id, "cues": []})
            return Completion(content=raw, finish_reason="stop")

        monkeypatch.setattr(runner.session.previous, "post_json_completion", post)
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


def _rendered_candidates(messages):
    # Both arms render identical candidate ID, coordinate and quote lines.
    # Group headers can change ordering, not membership or source provenance.
    return {
        identifier: (int(clause), int(start), int(end), json.loads(quote))
        for identifier, clause, start, end, quote in re.findall(
            r'^([EC]\d+) \[(\d+):(\d+)-(\d+)\] (".*")$', messages[1]["content"], re.MULTILINE
        )
    }


def test_plan_alternates_52_calls_with_identical_compact_inventory(plan):
    cohort = runner.items()
    assert len(cohort) == 26 and len(plan) == 52
    assert Counter(i["scope"] for i in cohort) == {"fresh": 22, "historical_regression": 4}
    assert len({i["id"] for i in cohort}) == 26
    assert len({spec["request_sha256"] for spec, _, _ in plan}) == 52
    invs = runner.inventories(runner.SELECTED)
    for n, item in enumerate(cohort):
        pair = plan[n * 2 : n * 2 + 2]
        assert [spec["arm"] for spec, _, _ in pair] == list(
            runner.ARMS if n % 2 == 0 else reversed(runner.ARMS)
        )
        compact = invs[item["id"]]
        inventory = compact.inventory
        expected_lines = {
            c.id: (c.clause_index, c.start, c.end, c.quote)
            for c in (*inventory.core, *inventory.cues)
        }
        for spec, messages, fmt in pair:
            assert spec == {
                "item_id": item["id"],
                "arm": spec["arm"],
                "request_sha256": runner.base.digest([messages, fmt]),
                "inventory_sha256": runner.base.digest(asdict(compact)),
            }
            assert _rendered_candidates(messages) == expected_lines
            wire = fmt["schema"]["properties"]
            assert wire["core_id"]["anyOf"][0]["enum"] == [c.id for c in inventory.core]
            properties = wire["cues"]["items"]["properties"]
            assert properties["cue_id"]["enum"] == [c.id for c in inventory.cues]
            if spec["arm"] == "grouped":
                assert set(properties["group_id"]["enum"]) == set(compact.cue_groups.values())
            else:
                assert "group_id" not in properties


def test_coverage_selects_max_coverage_then_smallest_list_count():
    artifact = runner.coverage_result()
    expected = {"wide"} | {
        f"{s}_e{e}_c{c}"
        for s in ("original_rank", "cue_aware_grouping")
        for e, c in ((8, 16), (16, 32))
    }
    assert set(artifact["configurations"]) == expected
    assert artifact["selected_config"] == runner.SELECTED
    modes = artifact["summary"]["modes"]
    scores = {}
    for config in expected - {"wide"}:
        fresh = modes[config]["fresh"]
        counts = fresh["candidate_counts"]["per_event_request"]
        scores[config] = (
            fresh["group_feasibility"]["joint_retained_all_required_group_feasible"]["numerator"],
            fresh["all_required"]["event"]["retained_all_required"]["numerator"],
            -(counts["core"]["retained"]["total"] + counts["cues"]["retained"]["total"]),
        )
    assert scores[runner.SELECTED] == max(scores.values())
    assert runner.SELECTED == "cue_aware_grouping_e8_c16"
    assert set(artifact["inventory_sha256"][runner.SELECTED]) == {i["id"] for i in runner.items()}


def test_group_feasibility_wins_conflict_with_complete_retained_coverage(monkeypatch):
    # The actual cohort happens to tie these criteria for its winner; this
    # controlled comparison expressly puts them in opposition.
    preferred = "cue_aware_grouping_e8_c16"
    competitor = "original_rank_e8_c16"
    monkeypatch.setattr(
        runner, "CONFIGS", {name: runner.CONFIGS[name] for name in ("wide", preferred, competitor)}
    )

    def controlled_fresh(group_feasible, complete_retained):
        return {
            "group_feasibility": {
                "joint_retained_all_required_group_feasible": {"numerator": group_feasible}
            },
            "all_required": {"event": {"retained_all_required": {"numerator": complete_retained}}},
            "candidate_counts": {
                "per_event_request": {
                    "core": {"retained": {"total": 176}},
                    "cues": {"retained": {"total": 352}},
                }
            },
        }

    controlled = {
        "modes": {
            "wide": {},
            preferred: {"fresh": controlled_fresh(19, 19)},
            competitor: {"fresh": controlled_fresh(18, 20)},
        }
    }
    monkeypatch.setattr(runner, "summarize_pruning", lambda items, inventories: controlled)
    assert runner.coverage_result()["selected_config"] == preferred
    monkeypatch.setattr(runner, "SELECTED", competitor)
    with pytest.raises(ValueError, match="configuration selection differs"):
        runner.coverage_result()


def test_scalar_baselines_reused_without_completing_again(plan, monkeypatch):
    cohort = runner.items()
    prior = runner.wide.old_result()
    wide = runner.old_wide_result()
    assert runner.wide.PREVIOUS_SHA == runner.base.sha(runner.wide.PREVIOUS_RESULT.read_bytes())
    assert runner.WIDE_SHA == runner.base.sha(runner.WIDE_RESULT.read_bytes())
    assert len(prior["rows"]) == 78 and len(wide["rows"]) == 26
    baseline = [r for r in prior["rows"] if r["arm"] == "baseline"]
    assert len(baseline) == 26
    assert {r["item_id"] for r in baseline} == {i["id"] for i in cohort}
    fake_rows = [spec for spec, _, _ in plan]
    selection_calls, occurrence_calls = [], []

    def selection(items, inventories, rows, *, enforce_groups):
        assert items == cohort
        assert inventories == runner.inventories(runner.SELECTED)
        expected_arm = "grouped" if enforce_groups else "compact"
        assert rows == [r for r in fake_rows if r["arm"] == expected_arm]
        selection_calls.append(expected_arm)
        return expected_arm

    def occurrence(items, baseline_rows, rows):
        assert items == cohort
        assert baseline_rows == baseline
        assert len(rows) == 26
        occurrence_calls.append(rows[0]["arm"])
        return rows[0]["arm"]

    monkeypatch.setattr(runner, "summarize_selection_groups", selection)
    monkeypatch.setattr(runner, "summarize_id_occurrence", occurrence)
    assert runner.summarize(fake_rows) == {
        arm: {"selection_groups": arm, "occurrence": arm} for arm in runner.ARMS
    }
    assert selection_calls == occurrence_calls == list(runner.ARMS)


@pytest.mark.parametrize(
    "outcomes,complete",
    [
        pytest.param(("timeout",), False, id="fatal-first-slot"),
        pytest.param(("http_error", None, "timeout"), False, id="continuable-then-fatal"),
        pytest.param(("http_error", *([None] * 51)), True, id="continuable-full-run"),
        pytest.param((*([None] * 51), "timeout"), False, id="fatal-final-slot"),
    ],
)
def test_shared_evidence_session_real_runtime_wrapper_attempts_once(rig, plan, outcomes, complete):
    remaining = rig["configure"](outcomes)
    result = execute(rig)
    n = len(outcomes)
    expected_plan = [spec for spec, *_ in plan[:n]]
    assert list(remaining) == []
    assert rig["calls"] == [rig["warm_sha"], *(spec["request_sha256"] for spec in expected_plan)]
    assert result["planned_calls"] == 52
    assert result["attempted_calls"] == n
    assert result["runtime_final_attested"] is True
    assert result["complete"] is complete
    assert (result["summary"] is not None) is complete
    assert result["previous_wide_result_sha256"] == runner.WIDE_SHA
    assert result["previous_scalar_result_sha256"] == runner.wide.PREVIOUS_SHA
    assert result["coverage_sha256"] == "b" * 64
    assert len(result["rows"]) == n
    assert Counter(row["status"] for row in result["rows"]) == Counter(
        "transport:" + outcome if outcome is not None else "ok" for outcome in outcomes
    )
    container, model, docker = rig["container"], rig["model"], rig["docker"]
    assert rig["attests"] == [(container, model, "kanana", docker)] * 2
    assert rig["identity_checks"] == [model] * (3 * n)
    assert rig["runtime_checks"] == [(container, model, docker)] * (3 * n)
    assert rig["token_checks"] == [messages for _, messages, _ in plan[:n]]
    slot_order = [
        "runtime",
        "identity",
        "preflight",
        "runtime",
        "identity",
        "attempt",
        "runtime",
        "identity",
    ]
    assert rig["order"] == ["attest", "warmup", *(slot_order * n), "attest"]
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
        assert all(
            row[k] == spec[k] for k in ("item_id", "arm", "request_sha256", "inventory_sha256")
        )
        assert row["input_tokens"] == 100 + i
        assert row["evidence_sha256"] == runner.base.sha(raw)
        assert evidence["transport_error"] == row["transport_error"] == outcome
        assert row["cues"] == []
        if outcome is None:
            assert row["group_status"] == "ok"
            inv = runner.inventories(runner.SELECTED)[spec["item_id"]].inventory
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
            assert row["core"] is None and row["group_status"] == "not_evaluated"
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
def test_strict_warmup_before_any_assessment(rig, warm, finish, warm_error):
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


def test_preflight_failure_stops_without_assessed_attempt_or_finish(rig, monkeypatch):
    rig["configure"]()

    def fail(messages):
        rig["token_checks"].append(messages)
        raise ValueError("token context mismatch")

    monkeypatch.setattr(runner.sparse, "preflight", fail)
    with pytest.raises(ValueError, match="context mismatch"):
        execute(rig)
    assert len(rig["token_checks"]) == 1
    assert rig["calls"] == [rig["warm_sha"]]
    assert {p.name for p in rig["directory"].iterdir()} == {"start.json", "warmup.json"}
    # Incomplete evidence is replayable for diagnosis but not scored.
    result = runner.replay(rig["directory"])
    assert result["complete"] is False and result["summary"] is None
    assert result["attempted_calls"] == 0 and result["runtime_final_attested"] is False


def test_replay_reads_hashes_and_parses_same_slot_buffer_once(rig, monkeypatch):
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
