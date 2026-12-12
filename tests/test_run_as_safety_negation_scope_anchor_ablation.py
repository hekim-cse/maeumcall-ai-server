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
