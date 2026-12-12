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
