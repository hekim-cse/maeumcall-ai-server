"""Paired source-only anchor deletion and offline evidence replay tests."""

import json
import re
import shutil
from collections import Counter
from copy import deepcopy

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import audit_as_safety_negation_scope_anchor_ablation as auditor
from scripts import run_as_safety_negation_scope_anchor_ablation as runner
from scripts import run_as_safety_negation_scope_oracle as oracle


@pytest.fixture(scope="module")
def reference_cohort():
    # The existing immutable, adopted Oracle fixture is the experiment input.
    return tuple(oracle.items())


def _pin(monkeypatch, items, protocol_sha="a" * 64):
    monkeypatch.setattr(runner, "items", lambda: items)
    monkeypatch.setattr(runner, "indexed", lambda: {i["item_id"]: i for i in items})
    monkeypatch.setattr(runner, "check", lambda committed=True: protocol_sha)


def _same(left, right):
    return runner.base.bytes_json(left) == runner.base.bytes_json(right)


def _span_lines(messages):
    return [
        (identifier, int(clause), int(start), int(end), json.loads(quote))
        for identifier, clause, start, end, quote in re.findall(
            r'^(O\d+) \[(\d+):(\d+)-(\d+)\] (".*")$', messages[1]["content"], re.MULTILINE
        )
    ]


def test_exact_fixed_cohort_paired_plan_and_only_anchor_deletion(reference_cohort, monkeypatch):
    _pin(monkeypatch, reference_cohort)
    auditor._verify_cohort(reference_cohort)
    plan = tuple(runner.plan())
    assert len(plan) == 44
    assert len({s["request_sha256"] for s, *_ in plan}) == 44
    assert Counter(s["arm"] for s, *_ in plan) == dict.fromkeys(auditor.ARMS, 22)
    candidates = [c for i in reference_cohort for c in i["candidates"]]
    assert Counter(c["presence"] for c in candidates) == {"cue": 20, "not_cue": 23}
    assert Counter(c["relation"] for c in candidates if c["presence"] == "cue") == {
        "applies_to_event": 14,
        "other_event": 6,
    }
    assert len({i["case_id"] for i in reference_cohort}) == 18
    assert len({i["pair_id"] for i in reference_cohort}) == 9
    assert _same(plan, tuple(auditor._independent_plan(reference_cohort)))
    for index, item in enumerate(reference_cohort):
        rows = plan[index * 2 : index * 2 + 2]
        assert tuple(spec["arm"] for spec, *_ in rows) == tuple(
            auditor.ARMS[(index + n) % 2] for n in range(2)
        )
        pair = {spec["arm"]: (messages, fmt) for spec, messages, fmt in rows}
        present, present_fmt = pair["anchor_present"]
        absent, absent_fmt = pair["anchor_absent"]
        assert present[0] == absent[0]
        assert present_fmt == absent_fmt
        assert "고정 원문 후보 [문장 " in present[1]["content"]
        assert "지정된 사건 핵심 [문장:시작-끝] 구절:" in present[1]["content"]
        assert "고정 원문 후보 [문장 " not in absent[1]["content"]
        assert "지정된 사건 핵심 [문장:시작-끝] 구절:" not in absent[1]["content"]
        for spec, messages, fmt in rows:
            assert spec["item_id"] == item["item_id"]
            assert spec["inventory_sha256"] == runner.base.digest(auditor._projection(item))
            assert spec["request_sha256"] == runner.base.digest([messages, fmt])
            assert _span_lines(messages) == [
                (c["id"], *(c[k] for k in ("clause_index", "start", "end", "quote")))
                for c in item["candidates"]
            ]
            props = fmt["schema"]["properties"]["labels"]["properties"]
            assert list(props) == [c["id"] for c in item["candidates"]]
            assert all(c["review_id"] not in messages[1]["content"] for c in item["candidates"])


def test_reference_label_and_provenance_mutations_do_not_change_wire(reference_cohort, monkeypatch):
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


def _record(spec, index, item):
    labels = {c["id"]: c["presence"] for c in item["candidates"]}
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
    directory = tmp_path_factory.mktemp("negation_anchor_ablation") / "private"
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


def test_public_private_audit_and_fixed_denominators(synthetic, tmp_path):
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
    assert report["actual_attempted_calls"] == 44
    assert report["public_result_sha256"] == runner.base.sha(path.read_bytes())
    assert report["summary_sha256"] == runner.base.sha(runner.base.bytes_json(result["summary"]))
    assert auditor.audit(path)["private_replay_verified"] is False
    assert result["summary"]["cohort"] == {
        "event_count": 22,
        "source_count": 18,
        "contrast_pair_count": 9,
        "candidate_count": 43,
        "positive_candidate_count": 20,
        "negative_candidate_count": 23,
        "attempted_model_calls": 44,
    }
    for arm in auditor.ARMS:
        counts = result["summary"]["arms"][arm]["counts"]
        assert counts["tp"] + counts["fn"] == 20
        assert counts["tn"] + counts["fp"] + counts["invalid_negative"] == 23
        assert result["summary"]["arms"][arm]["other_event"]["reference"] == 6
        assert result["summary"]["arms"][arm]["applies_to_event"]["reference"] == 14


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
        ("planned_calls", 44.0),
        ("attempted_calls", 43),
        ("attested_calls", 44.0),
        ("complete", 1),
        ("runtime_final_attested", False),
        ("unattested_attempt", {}),
        ("oracle_fixture_sha256", "f" * 64),
        ("oracle_result_sha256", "c" * 64),
        ("unexpected_field", True),
    ],
)
def test_public_completeness_strict(synthetic, field, value):
    _, result = synthetic
    result[field] = value
    with pytest.raises(ValueError, match="identity/completeness"):
        auditor._verify_public(result)


def test_public_rejects_labels_on_invalid_row_and_unknown_value(synthetic):
    _, result = synthetic
    broken = deepcopy(result)
    broken["rows"][1]["labels"] = deepcopy(result["rows"][0]["labels"])
    with pytest.raises(ValueError, match="decode failure"):
        auditor._verify_public(broken)
    cid = next(iter(result["rows"][0]["labels"]))
    result["rows"][0]["labels"][cid] = "cue "
    with pytest.raises(ValueError, match="normalized outcome"):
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


def test_audit_rejects_noncontrolled_runner_prompt(synthetic, monkeypatch):
    _, result = synthetic
    plan = list(runner.plan())
    spec, messages, fmt = deepcopy(plan[1])
    messages[1]["content"] += " 다른 지시를 따르세요."
    spec["request_sha256"] = runner.base.digest([messages, fmt])
    plan[1] = spec, messages, fmt
    result["rows"][1]["request_sha256"] = spec["request_sha256"]
    monkeypatch.setattr(runner, "plan", lambda: iter(plan))
    with pytest.raises(ValueError, match="independently regenerated anchor plan"):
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


def test_public_rejects_adopted_truth_and_order_tamper(reference_cohort):
    changed = deepcopy(reference_cohort)
    positive = next(c for i in changed for c in i["candidates"] if c["presence"] == "cue")
    positive["relation"] = "unresolved"
    with pytest.raises(ValueError, match="fixed candidate cohort"):
        auditor._verify_cohort(changed)
    changed = deepcopy(reference_cohort)
    changed[0]["candidates"].reverse()
    with pytest.raises(ValueError, match="fixed candidate cohort"):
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
    last = incomplete_dir / "044.json"
    value = json.loads(last.read_text())
    value["evidence"] |= {
        "raw": None,
        "finish_reason": "transport_error",
        "transport_error": "timeout",
    }
    last.write_bytes(runner.base.bytes_json(value))
    partial = runner.replay(incomplete_dir)
    assert partial["attempted_calls"] == partial["planned_calls"] == 44
    assert partial["runtime_final_attested"] is True
    assert partial["complete"] is False and partial["summary"] is None
    with pytest.raises(ValueError, match="identity/completeness"):
        auditor._verify_public(partial)


@pytest.mark.parametrize(
    "transport,complete,attempted", [("http_error", True, 44), ("timeout", False, 1)]
)
def test_live_anchor_run_respects_transport_policy_no_retry(
    reference_cohort, monkeypatch, tmp_path, transport, complete, attempted
):
    # Synthetic transport + runtime; no Docker or model IO.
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
        if len(measured_calls) == 1:
            return {
                "raw": None,
                "finish_reason": "transport_error",
                "transport_error": transport,
                "elapsed_seconds": 0.5,
            }
        spec = specs[digest]
        item = indexed[spec["item_id"]]
        return {
            "raw": json.dumps({"labels": {c["id"]: c["presence"] for c in item["candidates"]}}),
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
    assert result["planned_calls"] == 44
    assert result["attempted_calls"] == result["attested_calls"] == attempted
    assert result["unattested_attempt"] is None
    assert result["rows"][0]["status"] == f"transport:{transport}"
    assert result["rows"][0]["labels"] == {}
    assert [row["request_sha256"] for row in result["rows"]] == expected[:attempted]
    assert ((directory / "002.json").exists()) is complete
    if complete:
        assert result["rows"][1]["status"] == "ok"
        assert result["summary"]["cohort"]["attempted_model_calls"] == 44
        auditor._verify_public(result)
    else:
        assert result["summary"] is None


def test_immutable_actual_anchor_ablation_result_and_development_metrics():
    """Public real-model result is mandatory and independently replayable offline."""
    expected = {
        runner.PROTOCOL: "bf4277d39c041730ba1cf370e03215cc14639fb5044f88fb7e24c87bb37bee1f",
        oracle.FIXTURE: "e3a629d79d3fc5e596cf45e86eead2d2f6996e819bb5c12c75c991a371912692",
        oracle.PROTOCOL: "1192fc37108f2bf4a5f7141bf1b1f526d5072453d68bd643aabb6f158f8ae197",
        oracle.RESULT: "f04b7df9a048f71ded58e7f4e18263e795de1b1ae6ceaf21378779f77c1f93da",
        runner.RESULT: "3909e80d4efe6917f8ac584143ec4c1ab35eb26a67ebf66cfa1a2d0e59322a46",
    }
    for path, digest in expected.items():
        assert not path.is_symlink()
        assert runner.base.sha(path.read_bytes()) == digest
    report = auditor.audit(runner.RESULT)
    assert report["protocol_sha256"] == expected[runner.PROTOCOL]
    assert report["oracle_fixture_sha256"] == expected[oracle.FIXTURE]
    assert report["oracle_result_sha256"] == expected[oracle.RESULT]
    assert report["public_result_sha256"] == expected[runner.RESULT]
    assert (
        report["summary_sha256"]
        == "388edd2347b56fd51a02e64ce748bcd736714a7c68121eb5641b395efd60b5b8"
    )
    assert report["actual_attempted_calls"] == 44
    assert report["status_counts"] == {f"{arm}:ok": 22 for arm in runner.ARMS}
    result = json.loads(runner.RESULT.read_text())
    assert result["complete"] is result["runtime_final_attested"] is True
    assert result["planned_calls"] == result["attested_calls"] == result["attempted_calls"] == 44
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
        "attempted_model_calls": 44,
    }
    references = {"negation": 14, "hypothetical": 3, "uncertainty": 2, "resolved": 1}
    for arm, counts, relation, kinds, events in (
        ("anchor_present", (7, 9, 13, 14), (7, 0), (3, 2, 2, 0), (8, 6, 2)),
        ("anchor_absent", (11, 10, 9, 13), (8, 3), (7, 2, 1, 1), (9, 6, 1)),
    ):
        tp, fp, fn, tn = counts
        metrics = summary["arms"][arm]
        assert metrics["counts"] == {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "tn": tn,
            "invalid_positive": 0,
            "invalid_negative": 0,
        }
        presence = metrics["presence"]
        assert presence["accuracy"]["ratio"] == (tp + tn) / 43
        cue = presence["per_label"]["cue"]
        assert cue["precision"]["ratio"] == tp / (tp + fp)
        assert cue["recall"]["ratio"] == tp / 20
        assert cue["f1"]["ratio"] == 2 * tp / (2 * tp + fp + fn)
        for key, detected, support in zip(
            ("applies_to_event", "other_event"), relation, (14, 6), strict=True
        ):
            metric = metrics[key]
            assert metric["detected_count"] == detected and metric["reference"] == support
            assert metric["miss_rate"]["ratio"] == (support - detected) / support
        for kind, detected in zip(references, kinds, strict=True):
            metric = metrics["by_kind"][kind]
            assert metric["reference"] == references[kind]
            assert metric["detected_count"] == detected
        assert metrics["negative_false_approval_rate"]["ratio"] == fp / 23
        assert metrics["negative_incorrect_rate"]["ratio"] == fp / 23
        for key, count, support in zip(
            ("event_exact", "source_exact", "contrast_pair_exact"), events, (22, 18, 9), strict=True
        ):
            assert metrics["all_correct"][key]["numerator"] == count
            assert metrics["all_correct"][key]["denominator"] == support
        assert metrics["ng14"]["false_approval_candidates"] == [["NG14-E1", "O001"]]
        assert metrics["ng14"]["negative_false_approval_rate"]["ratio"] == 1 / 2
    present, absent = (summary["arms"][a] for a in runner.ARMS)
    assert present["no_cue_controls"]["exact_event_ids"] == ["NG06-E1", "NG10-E1"]
    assert absent["no_cue_controls"]["exact_event_ids"] == []
    assert absent["no_cue_controls"]["false_cue_event_ids"] == [
        "NG06-E1",
        "NG10-E1",
        "NG12-E1",
        "NG14-E1",
    ]
    assert absent["other_event"]["detected_candidates"] == [
        ["NG01-E2", "O002"],
        ["NG02-E1", "O001"],
        ["NG16-E1", "O002"],
    ]
    for group, counts in (
        ("all_candidates", (43, 14, 7, 10, 12)),
        ("positive_candidates", (20, 5, 2, 6, 7)),
        ("negative_candidates", (23, 9, 5, 4, 5)),
        ("applies_to_event", (14, 5, 2, 3, 4)),
        ("other_event", (6, 0, 0, 3, 3)),
        ("exact_events", (22, 4, 4, 5, 9)),
    ):
        paired = summary["paired"][group]
        assert (
            tuple(
                paired[k]
                for k in (
                    "denominator",
                    "both_correct",
                    "anchor_present_only",
                    "anchor_absent_only",
                    "both_incorrect",
                )
            )
            == counts
        )
        assert paired["net_correct_change"] == counts[3] - counts[2]
    old = json.loads(oracle.RESULT.read_text())
    assert {r["item_id"]: r["labels"] for r in result["rows"] if r["arm"] == "anchor_present"} == {
        r["item_id"]: r["labels"] for r in old["rows"] if r["arm"] == "presence"
    }
    timing = summary["latency"]
    for arm, p50, p95, tokens in (
        ("anchor_present", 7.1080905, 7.75243805, (430, 485)),
        ("anchor_absent", 5.655245, 6.26924075, (362, 404)),
    ):
        assert timing[arm]["attempted"] == timing[arm]["all_attempts"]["count"] == 22
        assert timing[arm]["all_attempts"]["p50_seconds"] == pytest.approx(p50)
        assert timing[arm]["all_attempts"]["p95_seconds"] == pytest.approx(p95)
        measured_tokens = [r["input_tokens"] for r in result["rows"] if r["arm"] == arm]
        assert (min(measured_tokens), max(measured_tokens)) == tokens
    delta = timing["paired_delta_seconds"]
    assert delta["all_items"]["count"] == delta["both_valid_items"]["count"] == 22
    assert delta["all_items"]["p50_seconds"] == pytest.approx(-1.5445165)
    assert delta["all_items"]["p95_seconds"] == pytest.approx(-0.6989494)
    assert all(v < 0 for v in delta["per_item"].values())
