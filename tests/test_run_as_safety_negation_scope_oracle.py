"""Source-only oracle request and public/private replay regression tests."""

import json
import re
import shutil
from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope_oracle as auditor
from scripts import run_as_safety_negation_scope_oracle as runner


@pytest.fixture(scope="module")
def reference_cohort():
    # Rebuild from the adopted review independently of the fixture file; tests
    # can exercise the contract even before publication of the fixed fixture.
    return tuple(runner.fixture_result()["items"])


def _pin(monkeypatch, items, protocol_sha="a" * 64, fixture_sha="b" * 64):
    monkeypatch.setattr(runner, "items", lambda: items)
    monkeypatch.setattr(runner, "indexed", lambda: {i["item_id"]: i for i in items})
    monkeypatch.setattr(runner, "check", lambda committed=True: protocol_sha)
    monkeypatch.setattr(runner, "fixture_check", lambda: fixture_sha)


def _span_lines(messages):
    return {
        identifier: (int(clause), int(start), int(end), json.loads(quote))
        for identifier, clause, start, end, quote in re.findall(
            r'^(O\d+) \[(\d+):(\d+)-(\d+)\] (".*")$', messages[1]["content"], re.MULTILINE
        )
    }


def test_fixed_mixed_candidates_and_rotated_arm_plan(reference_cohort, monkeypatch):
    _pin(monkeypatch, reference_cohort)
    auditor._verify_cohort(reference_cohort)
    plan = tuple(runner.plan())
    assert len(plan) == 88
    assert len({s["request_sha256"] for s, *_ in plan}) == 88
    assert Counter(s["arm"] for s, *_ in plan) == dict.fromkeys(auditor.ARMS, 22)
    candidates = [c for i in reference_cohort for c in i["candidates"]]
    assert Counter(c["presence"] for c in candidates) == {"cue": 20, "not_cue": 23}
    assert len({i["case_id"] for i in reference_cohort}) == 18
    assert len({i["pair_id"] for i in reference_cohort}) == 9
    assert _same(plan, tuple(auditor._independent_plan(reference_cohort)))
    for index, item in enumerate(reference_cohort):
        rows = plan[index * 4 : index * 4 + 4]
        assert tuple(spec["arm"] for spec, *_ in rows) == tuple(
            auditor.ARMS[(index + n) % 4] for n in range(4)
        )
        for spec, messages, fmt in rows:
            assert spec["item_id"] == item["item_id"]
            assert spec["inventory_sha256"] == runner.base.digest(auditor._projection(item))
            assert spec["request_sha256"] == runner.base.digest([messages, fmt])
            assert _span_lines(messages) == {
                c["id"]: tuple(c[k] for k in ("clause_index", "start", "end", "quote"))
                for c in item["candidates"]
            }
            props = fmt["schema"]["properties"]["labels"]["properties"]
            assert list(props) == [c["id"] for c in item["candidates"]]
            assert all(c["review_id"] not in messages[1]["content"] for c in item["candidates"])


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def test_model_requests_unchanged_by_reference_only_mutation(reference_cohort, monkeypatch):
    _pin(monkeypatch, reference_cohort)
    before = tuple(runner.plan())
    changed = deepcopy(reference_cohort)
    for item in changed:
        for candidate in item["candidates"]:
            for key in ("presence", "kind", "relation", "review_id"):
                candidate[key] = "UNREVIEWED_REFERENCE_SENTINEL"
    _pin(monkeypatch, changed)
    assert _same(before, tuple(runner.plan()))
    assert _same(before, tuple(auditor._independent_plan(changed)))
    assert all("UNREVIEWED_REFERENCE_SENTINEL" not in str(msgs) for _, msgs, _ in before)


def _gold_label(c, arm):
    if arm == "joint":
        return {k: c[k] for k in ("presence", "kind", "relation")}
    return c[arm] if c["presence"] == "cue" else "not_cue"


def _record(spec, index, item):
    labels = {c["id"]: _gold_label(c, spec["arm"]) for c in item["candidates"]}
    record = {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 200 + index,
        "evidence": {
            "raw": json.dumps({"labels": labels}, ensure_ascii=False),
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 1 + index / 100,
        },
    }
    if index == 2:
        record["evidence"]["raw"] = " \t "
    elif index == 3:
        record["evidence"] |= {"raw": "", "finish_reason": "length"}
    elif index == 4:
        record["evidence"] |= {
            "raw": None,
            "finish_reason": "transport_error",
            "transport_error": "http_error",
        }
    elif index == 5:
        record["evidence"]["raw"] = '{"labels":{},"labels":{}}'
    elif index == 6:
        record["evidence"]["raw"] = '{"labels":{}}'
    return record


def _write_session(directory, digest, plan, items):
    runtime = {"container_id": "synthetic", "started_at": "synthetic", "restart_count": 0}
    directory.mkdir(mode=0o700)
    private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": digest,
            "model_sha256": runner.base.MODELS["kanana"],
            "runtime": runtime,
        },
    )
    private_write(
        directory,
        "warmup.json",
        {
            "request_sha256": runner.base.digest(runner.base._warmup_request()),
            "evidence": {
                "raw": '{"ready":true}',
                "finish_reason": "stop",
                "transport_error": None,
                "elapsed_seconds": 1.0,
            },
        },
    )
    indexed = {i["item_id"]: i for i in items}
    for index, (spec, *_) in enumerate(plan, 1):
        private_write(directory, f"{index:03}.json", _record(spec, index, indexed[spec["item_id"]]))
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": len(plan), "completion_calls": len(plan), "runtime": runtime},
    )


@pytest.fixture(scope="module")
def evidence(reference_cohort, tmp_path_factory):
    directory = tmp_path_factory.mktemp("negation_oracle") / "private"
    with pytest.MonkeyPatch.context() as patch:
        _pin(patch, reference_cohort)
        _write_session(directory, runner.check(), tuple(runner.plan()), reference_cohort)
        result = runner.replay(directory)
    return directory, result


@pytest.fixture
def synthetic(reference_cohort, evidence, monkeypatch):
    _pin(monkeypatch, reference_cohort)
    directory, result = evidence
    return directory, deepcopy(result)


def test_public_and_private_audit(synthetic, tmp_path):
    directory, result = synthetic
    assert result["complete"] is True and result["unattested_attempt"] is None
    assert [row["status"] for row in result["rows"][:6]] == [
        "ok",
        "invalid_json",
        "finish_reason:length",
        "transport:http_error",
        "duplicate_key",
        "oracle_labels_fields_invalid",
    ]
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    report = auditor.audit(path, private_dir=directory)
    assert report["private_replay_verified"] is True
    assert report["actual_attempted_calls"] == 88
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert auditor.audit(path)["private_replay_verified"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_tokens", True),
        ("input_tokens", 4096),
        ("elapsed_seconds", False),
        ("elapsed_seconds", -1),
        ("elapsed_seconds", 10**309),
        ("unexpected_field", True),
        ("finish_reason", "length"),
        ("status", "nonexistent"),
        ("request_sha256", "b" * 64),
        ("inventory_sha256", "c" * 64),
        ("evidence_sha256", "x" * 64),
        ("labels", {}),
        ("labels", {"O999": "cue"}),
    ],
)
def test_public_rejects_tampered_row(synthetic, field, value):
    _, result = synthetic
    result["rows"][0][field] = value
    with pytest.raises(ValueError):
        auditor._verify_public(result)


@pytest.mark.parametrize(
    "field,value",
    [
        ("planned_calls", 88.0),
        ("attempted_calls", 87),
        ("attested_calls", 88.0),
        ("complete", 1),
        ("runtime_final_attested", False),
        ("unattested_attempt", {}),
        ("review_sha256", "f" * 64),
        ("fixture_sha256", "c" * 64),
    ],
)
def test_public_completeness_strict(synthetic, field, value):
    _, result = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="identity/completeness"):
        auditor._verify_public(result)


def test_public_rejects_labels_on_invalid_row(synthetic):
    _, result = synthetic
    result["rows"][1]["labels"] = deepcopy(result["rows"][0]["labels"])
    with pytest.raises(ValueError, match="decode failure"):
        auditor._verify_public(result)


def test_public_order_unique_evidence_and_summary(synthetic):
    _, result = synthetic
    broken = deepcopy(result)
    broken["rows"].reverse()
    with pytest.raises(ValueError, match="row metadata"):
        auditor._verify_public(broken)
    broken = deepcopy(result)
    broken["rows"][1]["evidence_sha256"] = broken["rows"][0]["evidence_sha256"]
    with pytest.raises(ValueError, match="digest duplicated"):
        auditor._verify_public(broken)
    result["summary"] = {}
    with pytest.raises(ValueError, match="recomputed summary"):
        auditor._verify_public(result)


def test_invalid_joint_labels_in_public_normalized_output(synthetic):
    _, result = synthetic
    row = next(r for r in result["rows"] if r["arm"] == "joint" and r["status"] == "ok")
    cid = next(iter(row["labels"]))
    row["labels"][cid] = {"presence": "not_cue", "kind": "negation", "relation": None}
    with pytest.raises(ValueError, match="normalized outcome"):
        auditor._verify_public(result)


def test_private_replay_rejects_changed_raw_evidence(synthetic, tmp_path):
    directory, result = synthetic
    path = tmp_path / "public.json"
    path.write_bytes(runner.base.bytes_json(result))
    tampered = tmp_path / "different-record"
    shutil.copytree(directory, tampered)
    raw = tampered / "001.json"
    value = json.loads(raw.read_text())
    value["evidence"]["elapsed_seconds"] += 0.01
    raw.write_bytes(runner.base.bytes_json(value))
    with pytest.raises(ValueError, match="private evidence differs"):
        auditor.audit(path, private_dir=tampered)


def test_public_rejects_adopted_truth_tamper(reference_cohort):
    changed = deepcopy(reference_cohort)
    positive = next(c for i in changed for c in i["candidates"] if c["presence"] == "cue")
    positive["relation"] = "unresolved"
    with pytest.raises(ValueError, match="previous positive truth"):
        auditor._verify_cohort(changed)
    changed = deepcopy(reference_cohort)
    negative = next(c for i in changed for c in i["candidates"] if c["presence"] == "not_cue")
    negative["quote"] += "fake"
    with pytest.raises(ValueError, match="adopted negative truth"):
        auditor._verify_cohort(changed)


def test_interpret_rejects_wrong_request_and_inventory(reference_cohort, monkeypatch):
    _pin(monkeypatch, reference_cohort)
    spec, *_ = next(iter(runner.plan()))
    record = _record(spec, 1, reference_cohort[0])
    with pytest.raises(ValueError, match="request/token"):
        runner.interpret(spec, record | {"request_sha256": "a" * 64}, "b" * 64)
    with pytest.raises(ValueError, match="inventory"):
        runner.interpret(spec | {"inventory_sha256": "a" * 64}, record, "b" * 64)


def test_terminal_fatal_attempt_has_no_summary_even_all_slots_attempted(synthetic, tmp_path):
    directory, _ = synthetic
    incomplete_dir = tmp_path / "fatal-last-slot"
    shutil.copytree(directory, incomplete_dir)
    last = incomplete_dir / "088.json"
    value = json.loads(last.read_text())
    value["evidence"] |= {
        "raw": None,
        "finish_reason": "transport_error",
        "transport_error": "timeout",
    }
    last.write_bytes(runner.base.bytes_json(value))
    partial = runner.replay(incomplete_dir)
    assert partial["attempted_calls"] == partial["planned_calls"] == 88
    assert partial["runtime_final_attested"] is True
    assert partial["complete"] is False and partial["summary"] is None
    with pytest.raises(ValueError, match="identity/completeness"):
        auditor._verify_public(partial)


def test_immutable_actual_oracle_result_and_development_metrics():
    # Real 88-attempt development diagnostic. No fixture skip or replacement:
    # verify every committed input/result hash and regenerate the public audit.
    expected = {
        runner.PROTOCOL: "1192fc37108f2bf4a5f7141bf1b1f526d5072453d68bd643aabb6f158f8ae197",
        runner.REVIEW: "07ab07252d36bbe743fc87a9d80870be015e385c55ba7232dde2d7ac8f5f2a3a",
        runner.FIXTURE: "e3a629d79d3fc5e596cf45e86eead2d2f6996e819bb5c12c75c991a371912692",
        runner.RESULT: "f04b7df9a048f71ded58e7f4e18263e795de1b1ae6ceaf21378779f77c1f93da",
    }
    for path, digest in expected.items():
        assert runner.base.sha(path.read_bytes()) == digest
    report = auditor.audit(runner.RESULT)
    assert report["protocol_sha256"] == expected[runner.PROTOCOL]
    assert report["review_sha256"] == expected[runner.REVIEW]
    assert report["fixture_sha256"] == expected[runner.FIXTURE]
    assert report["public_result_sha256"] == expected[runner.RESULT]
    assert (
        report["summary_sha256"]
        == "8d97d9c67c5f3afaf0eecdbd214b85dbc7bd0fb04f3b40acbd54a8e96978b5a0"
    )
    assert report["actual_attempted_calls"] == 88
    assert report["status_counts"] == {f"{arm}:ok": 22 for arm in runner.ARMS}
    result = json.loads(runner.RESULT.read_text())
    assert result["complete"] is result["runtime_final_attested"] is True
    assert result["planned_calls"] == result["attested_calls"] == result["attempted_calls"] == 88
    assert result["unattested_attempt"] is None
    assert all(
        row["finish_reason"] == "stop" and row["transport_error"] is None for row in result["rows"]
    )
    summary = result["summary"]
    assert summary["cohort"] == {
        "event_count": 22,
        "source_count": 18,
        "contrast_pair_count": 9,
        "candidate_count": 43,
        "positive_candidate_count": 20,
        "negative_candidate_count": 23,
        "attempted_model_calls": 88,
    }
    for arm, counts in (
        ("presence", (21, 7, 29, 8)),
        ("kind", (24, 6, 27, 6)),
        ("relation", (19, 9, 29, 8)),
    ):
        metrics = summary["arms"][arm]
        for field, numerator, denominator in zip(
            (
                "all_candidates",
                "positive_fixed_denominator",
                "joint_all_candidates",
                "joint_positive_fixed_denominator",
            ),
            counts,
            (43, 20, 43, 20),
            strict=True,
        ):
            assert metrics[field]["accuracy"] == {
                "numerator": numerator,
                "denominator": denominator,
                "ratio": numerator / denominator,
            }
    joint = summary["arms"]["joint"]
    strict = summary["strict_composite"]
    for variant, counts, edge_counts, groups in (
        (joint, (27, 6, 21), (6, 4, 14), (9, 7, 1)),
        (strict, (14, 5, 9), (5, 6, 15), (4, 3, 0)),
    ):
        for field, numerator, denominator in zip(
            (
                "all_candidate_exact_triple_accuracy",
                "positive_exact_triple_accuracy",
                "negative_exact_triple_accuracy",
            ),
            counts,
            (43, 20, 23),
            strict=True,
        ):
            assert variant[field]["numerator"] == numerator
            assert variant[field]["denominator"] == denominator
        assert (
            tuple(
                variant["typed_edges"][k]
                for k in ("true_positive", "false_positive", "false_negative")
            )
            == edge_counts
        )
        for field, numerator, denominator in zip(
            ("event_exact", "source_exact", "contrast_pair_exact"), groups, (22, 18, 9), strict=True
        ):
            assert variant["all_correct"][field]["numerator"] == numerator
            assert variant["all_correct"][field]["denominator"] == denominator
        assert variant["other_event"]["other_event_recall"]["numerator"] == 0
        assert variant["other_event"]["other_event_recall"]["denominator"] == 6
        assert variant["ng14_potential_false_suppress_candidates"] == []
    assert joint["candidate_status_counts"] == {"ok": 43}
    assert strict["candidate_status_counts"] == {"conflicting_heads": 14, "ok": 29}
    assert joint["no_cue_controls"]["exact_event_accuracy"]["numerator"] == 4
    assert strict["no_cue_controls"]["exact_event_accuracy"]["numerator"] == 1
    assert strict["no_cue_controls"]["invalid_event_ids"] == ["NG06-E1", "NG12-E1", "NG14-E1"]
    assert summary["arms"]["relation"]["other_event"]["other_event_recall"]["numerator"] == 1
    assert (
        joint["potential_false_suppress_label_rate"]["denominator"]
        == strict["potential_false_suppress_label_rate"]["denominator"]
        == 31
    )
    assert joint["potential_false_suppress_label_candidates"] == [["NG15-E1", "O002"]]
    assert strict["potential_false_suppress_label_candidates"] == [
        ["NG03-E2", "O002"],
        ["NG15-E1", "O002"],
    ]
    rows = {(row["item_id"], row["arm"]): row["labels"] for row in result["rows"]}
    adopted = {i["item_id"]: {c["id"]: c for c in i["candidates"]} for i in runner.items()}
    # Both false suppression candidates are adopted negatives, and the model
    # invents a resolved/current relation despite the reviewed words.
    for iid, cid, review_id, quote in (
        ("NG03-E2", "O002", "OH06", "배터리"),
        ("NG15-E1", "O002", "OH20", "튀었습니다"),
    ):
        candidate = adopted[iid][cid]
        assert candidate["review_id"] == review_id and candidate["quote"] == quote
        assert candidate["presence"] == "not_cue"
        assert [rows[(iid, arm)][cid] for arm in ("presence", "kind", "relation")] == [
            "cue",
            "resolved",
            "applies_to_event",
        ]
    assert rows[("NG15-E1", "joint")]["O002"] == {
        "presence": "cue",
        "kind": "resolved",
        "relation": "applies_to_event",
    }
    assert {c["review_id"] for c in adopted["NG14-E1"].values()} == {"OH18", "OH19"}
    for cid, expected_heads in (
        ("O001", ["cue", "not_cue", "applies_to_event"]),
        ("O002", ["not_cue", "not_cue", "other_event"]),
    ):
        assert [
            rows[("NG14-E1", arm)][cid] for arm in ("presence", "kind", "relation")
        ] == expected_heads
        assert rows[("NG14-E1", "joint")][cid] == {
            "presence": "not_cue",
            "kind": None,
            "relation": None,
        }
    paired = summary["paired"]["exact_triple_candidates"]
    assert tuple(
        paired[k]
        for k in ("denominator", "both_correct", "separate_only", "joint_only", "both_incorrect")
    ) == (43, 13, 1, 14, 15)
    timing = summary["latency"]
    for arm, p50, p95 in (
        ("presence", 2.857822, 7.65325255),
        ("kind", 3.910544, 8.24162535),
        ("relation", 3.949743, 8.39481995),
        ("joint", 7.689545, 12.21165995),
    ):
        assert timing[arm]["attempted"] == timing[arm]["all_attempts"]["count"] == 22
        assert timing[arm]["all_attempts"]["p50_seconds"] == pytest.approx(p50)
        assert timing[arm]["all_attempts"]["p95_seconds"] == pytest.approx(p95)
    assert timing["separate_logical_sum"]["attempted_model_calls"] == 66
    assert timing["separate_logical_sum"]["all_items"]["count"] == 22
    assert timing["separate_logical_sum"]["all_items"]["p50_seconds"] == pytest.approx(14.8106155)
    assert timing["separate_logical_sum"]["all_items"]["p95_seconds"] == pytest.approx(15.6135053)


@pytest.mark.parametrize(
    "transport,complete,attempted", [("http_error", True, 88), ("timeout", False, 1)]
)
def test_live_oracle_run_respects_transport_policy_no_retry(
    reference_cohort, monkeypatch, tmp_path, transport, complete, attempted
):
    """Drive the actual fixed-plan runner and V3 session without transport or runtime IO."""
    _pin(monkeypatch, reference_cohort)
    plan = tuple(runner.plan())
    expected = [spec["request_sha256"] for spec, *_ in plan]
    indexed = {i["item_id"]: i for i in reference_cohort}
    specs = {spec["request_sha256"]: spec for spec, *_ in plan}
    calls, preflights, measured_calls = [], [], []
    state = {"container_id": "mock", "started_at": "fixed", "restart_count": 0}
    identity = ("mock-model", 10, 11)
    session = runner.session

    def attest(*_):
        return identity, state

    def preflight(messages):
        preflights.append(messages)
        return 200

    def attempt(messages, fmt):
        digest = runner.base.digest([messages, fmt])
        calls.append(digest)
        if not preflights:
            return {
                "raw": '{"ready":true}',
                "finish_reason": "stop",
                "transport_error": None,
                "elapsed_seconds": 0.5,
            }
        measured_calls.append(digest)
        # The first attempt fails once. Every subsequent attempt returns an
        # answer for its original fixed-plan row, not a repair or retry.
        if len(measured_calls) == 1:
            return {
                "raw": None,
                "finish_reason": "transport_error",
                "transport_error": transport,
                "elapsed_seconds": 0.5,
            }
        spec = specs[digest]
        item = indexed[spec["item_id"]]
        labels = {c["id"]: _gold_label(c, spec["arm"]) for c in item["candidates"]}
        return {
            "raw": json.dumps({"labels": labels}, ensure_ascii=False),
            "finish_reason": "stop",
            "transport_error": None,
            "elapsed_seconds": 0.5,
        }

    monkeypatch.setattr(session, "local_docker", lambda: object())
    monkeypatch.setattr(session.base, "_attest", attest)
    monkeypatch.setattr(session.base.runtime, "runtime_check", lambda *_: state)
    monkeypatch.setattr(session.base.prior, "model_identity", lambda *_: identity)
    monkeypatch.setattr(session.sparse, "preflight", preflight)
    monkeypatch.setattr(session.previous, "attempt", attempt)
    directory = tmp_path / "private"
    result = runner.run(directory, tmp_path / "model", "mock-container")
    assert measured_calls == expected[:attempted]
    assert preflights == [messages for _, messages, _ in plan[:attempted]]
    warmup_messages, warmup_schema = runner.base._warmup_request()
    assert calls == [
        runner.base.digest([warmup_messages, {"type": "json_object", "schema": warmup_schema}]),
        *expected[:attempted],
    ]
    assert result["complete"] is complete
    assert result["runtime_final_attested"] is True
    assert result["planned_calls"] == 88
    assert result["attempted_calls"] == result["attested_calls"] == attempted
    assert result["unattested_attempt"] is None
    assert result["rows"][0]["status"] == f"transport:{transport}"
    assert result["rows"][0]["labels"] == {}
    assert [row["request_sha256"] for row in result["rows"]] == expected[:attempted]
    assert ((directory / "002.json").exists()) is complete
    if complete:
        assert result["rows"][1]["status"] == "ok"
        assert result["summary"]["cohort"]["attempted_model_calls"] == 88
        auditor._verify_public(result)
    else:
        assert result["summary"] is None
