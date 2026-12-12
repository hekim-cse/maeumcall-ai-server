"""Future hierarchy evidence-root and cross-phase runtime integration tests."""

import json

import pytest

from experiments.as_safety_v2.staged_evidence_v2 import private_write
from scripts import as_safety_fixed_evidence_session_v3 as session
from scripts import as_safety_hierarchy_execution_v2 as adapter

STATE = {"container_id": "same", "started_at": "same", "restart_count": 0}
SELECTION_PROTOCOL = "a" * 64
LABEL_PROTOCOL = "b" * 64
IDENTITY = ("synthetic", 10, 20)


def _spec(iid, arm, parent=None):
    messages = [{"role": "user", "content": f"{iid}:{arm}"}]
    fmt = {"type": "json_object"}
    spec = {"item_id": iid, "arm": arm, "request_sha256": adapter.base.digest([messages, fmt])}
    if parent is not None:
        spec["selection_sha256"] = adapter.base.digest(parent)
    return spec, messages, fmt


def _evidence(raw):
    return {"raw": raw, "finish_reason": "stop", "transport_error": None, "elapsed_seconds": 1.0}


def _record(spec, raw):
    return {
        "request_sha256": spec["request_sha256"],
        "input_tokens": 50,
        "evidence": _evidence(raw),
    }


def _selection_interpret(spec, record, digest):
    raw = record["evidence"]["raw"]
    selection = (
        {"status": "invalid_json", "core_id": None, "cue_ids": []}
        if not raw
        else {"status": "ok", **json.loads(raw)}
    )
    return {
        **spec,
        **selection,
        "evidence_sha256": digest,
        "elapsed_seconds": 1.0,
        "transport_error": None,
    }


def _selection_evidence(directory, plan, *, empty=False):
    directory.mkdir(mode=0o700)
    private_write(
        directory,
        "start.json",
        {
            "protocol_sha256": SELECTION_PROTOCOL,
            "model_sha256": adapter.base.MODELS["kanana"],
            "runtime": STATE,
        },
    )
    private_write(
        directory,
        "warmup.json",
        {
            "request_sha256": adapter.base.digest(adapter.base._warmup_request()),
            "evidence": _evidence('{"ready":true}'),
        },
    )
    raw = json.dumps({"core_id": "E001", "cue_ids": [] if empty else ["C001"]})
    raw_rows = (raw, "", '{"core_id":"E001","cue_ids":[]}')
    for n, ((spec, *_), value) in enumerate(zip(plan, raw_rows, strict=True), 1):
        private_write(directory, f"{n:03}.json", _record(spec, value))
    private_write(
        directory,
        "finish.json",
        {"attempted_slots": len(plan), "completion_calls": len(plan), "runtime": STATE},
    )


def _prepare_labels(selection_result):
    return LABEL_PROTOCOL, tuple(
        _spec(row["item_id"], arm, row)
        for row in selection_result["rows"]
        if row["status"] == "ok" and row["cue_ids"]
        for arm in ("kind", "relation")
    )


def _label_interpret(spec, record, digest, selection):
    parent = next(row for row in selection["rows"] if row["item_id"] == spec["item_id"])
    assert adapter.base.digest(parent) == spec["selection_sha256"]
    evidence = record["evidence"]
    return {
        **spec,
        "status": "ok",
        "labels": json.loads(evidence["raw"]),
        "evidence_sha256": digest,
        "elapsed_seconds": evidence["elapsed_seconds"],
        "transport_error": evidence["transport_error"],
    }


def _result(selection, labels):
    return {
        "complete": labels["complete"],
        "summary": {"eligible": labels["planned_calls"] // 2} if labels["complete"] else None,
        "selection": selection,
        "labels": labels,
    }


@pytest.fixture
def rig(tmp_path, monkeypatch):
    directory = tmp_path / "selection"
    plan = tuple(_spec(iid, "selection") for iid in ("positive", "invalid", "empty"))
    _selection_evidence(directory, plan)
    selection = {
        "protocol_sha256": SELECTION_PROTOCOL,
        **session.replay(directory, SELECTION_PROTOCOL, plan, _selection_interpret),
    }
    model_calls = []
    attested = []

    def attest(*_):
        attested.append(STATE)
        return IDENTITY, STATE

    def warmup(*_):
        model_calls.append("warmup")
        return _evidence('{"ready":true}')

    def attempt(messages, fmt, *, state, **_):
        assert state == STATE
        model_calls.append(messages[0]["content"])
        value = "negation" if messages[0]["content"].endswith("kind") else "applies_to_event"
        return 50, _evidence(json.dumps({"C001": value}))

    monkeypatch.setattr(session, "local_docker", lambda: object())
    monkeypatch.setattr(session.base, "_attest", attest)
    monkeypatch.setattr(session.previous, "attempt", warmup)
    monkeypatch.setattr(session, "preflight_and_attempt", attempt)
    args = {
        "selection_dir": directory,
        "label_dir": tmp_path / "labels",
        "result_path": tmp_path / "result.json",
        "selection_protocol": SELECTION_PROTOCOL,
        "selection_plan": plan,
        "selection_interpret": _selection_interpret,
        "selection_result": selection,
        "prepare_labels": _prepare_labels,
        "label_interpret": _label_interpret,
        "build_result": _result,
        "model_path": tmp_path / "unused-model",
        "container": "synthetic",
    }
    return args, model_calls, attested


def test_valid_disjoint_roots_and_external_result(rig):
    args, _, _ = rig
    paths = adapter.guard_label_paths(args["selection_dir"], args["label_dir"], args["result_path"])
    assert (paths.selection, paths.labels, paths.result) == tuple(
        args[key].resolve() for key in ("selection_dir", "label_dir", "result_path")
    )


@pytest.mark.parametrize("location", ["equal", "inside_selection", "selection_inside_labels"])
def test_private_directory_overlap_rejected_in_both_directions(rig, location):
    args, calls, attested = rig
    selection = args["selection_dir"]
    args["label_dir"] = {
        "equal": selection,
        "inside_selection": selection / "labels",
        "selection_inside_labels": selection.parent,
    }[location]
    with pytest.raises(ValueError, match="overlap"):
        adapter.run_labels(**args)
    assert not calls and not attested and not args["result_path"].exists()


@pytest.mark.parametrize("root", ["selection_dir", "label_dir"])
def test_result_inside_either_private_tree_rejected_before_replay(rig, monkeypatch, root):
    args, calls, attested = rig
    args["result_path"] = args[root] / "result.json"

    def unexpected_replay(*_, **__):
        pytest.fail("path guard must run before replay")

    monkeypatch.setattr(session, "replay", unexpected_replay)
    with pytest.raises(ValueError, match="outside private evidence"):
        adapter.run_labels(**args)
    assert not calls and not attested and not args["result_path"].exists()


def test_ancestor_symlink_aliases_cannot_bypass_overlap_or_result_guard(rig, tmp_path):
    args, calls, attested = rig
    alias = tmp_path / "alias"
    alias.symlink_to(args["selection_dir"], target_is_directory=True)
    with pytest.raises(ValueError, match="overlap"):
        adapter.run_labels(**(args | {"label_dir": alias / "nested"}))
    with pytest.raises(ValueError, match="outside private evidence"):
        adapter.run_labels(**(args | {"result_path": alias / "result.json"}))
    with pytest.raises(ValueError, match="cannot be a symlink"):
        adapter.run_labels(**(args | {"label_dir": alias}))
    assert not (args["selection_dir"] / "nested").exists() and not calls and not attested


@pytest.mark.parametrize("field", ["selection_dir", "label_dir", "result_path"])
def test_dangling_path_symlink_rejected(rig, tmp_path, field):
    args, calls, attested = rig
    alias = tmp_path / "dangling"
    alias.symlink_to(tmp_path / "missing")
    with pytest.raises((ValueError, FileExistsError)):
        adapter.run_labels(**(args | {field: alias}))
    assert not calls and not attested and not args["result_path"].exists()


def test_actual_v3_session_uses_attested_parent_runtime_and_no_invalid_children(rig):
    args, calls, attested = rig
    before = {p.name: p.read_bytes() for p in args["selection_dir"].iterdir()}
    result = adapter.run_labels(**args)
    assert result["complete"] is True
    assert result["labels"]["attempted_calls"] == 2
    assert calls == ["warmup", "positive:kind", "positive:relation"]
    assert len(attested) == 2
    assert json.loads((args["label_dir"] / "start.json").read_text())["runtime"] == STATE
    assert json.loads(args["result_path"].read_text()) == result
    assert {p.name: p.read_bytes() for p in args["selection_dir"].iterdir()} == before


def test_runtime_changes_at_internal_label_attestation_no_requests_or_publication(rig, monkeypatch):
    args, calls, _ = rig
    changed = STATE | {"container_id": "replacement"}
    monkeypatch.setattr(session.base, "_attest", lambda *_: (IDENTITY, changed))
    with pytest.raises(ValueError, match="captured runtime differs from prior phase"):
        adapter.run_labels(**args)
    assert not calls
    assert not args["label_dir"].exists()
    assert not args["result_path"].exists()


@pytest.mark.parametrize("mode", ["incomplete", "not_same_replay"])
def test_selection_must_be_complete_exact_private_replay(rig, mode):
    args, calls, attested = rig
    if mode == "incomplete":
        args["selection_result"] = args["selection_result"] | {"complete": False}
    else:
        args["selection_result"] = args["selection_result"] | {"attempted_calls": 100}
    with pytest.raises(ValueError, match="selection"):
        adapter.run_labels(**args)
    assert not calls and not attested and not args["result_path"].exists()
    assert not args["label_dir"].exists()


@pytest.mark.parametrize("mode", ["invalid_child", "empty_child", "missing_head", "parent_digest"])
def test_prepared_label_plan_must_match_eligible_parents(rig, mode):
    args, calls, attested = rig

    def prepare(selection):
        protocol, plan = _prepare_labels(selection)
        if mode == "missing_head":
            return protocol, plan[:1]
        if mode == "parent_digest":
            old, messages, fmt = plan[0]
            return protocol, ((old | {"selection_sha256": "f" * 64}, messages, fmt), plan[1])
        target_id = "invalid" if mode == "invalid_child" else "empty"
        parent = next(row for row in selection["rows"] if row["item_id"] == target_id)
        return protocol, (*plan, _spec(target_id, "kind", parent))

    args["prepare_labels"] = prepare
    with pytest.raises(ValueError, match="label"):
        adapter.run_labels(**args)
    assert not calls and not attested and not args["label_dir"].exists()


def test_result_rechecked_after_execution_and_scoring_alias_change(rig, tmp_path):
    args, calls, _ = rig
    other = tmp_path / "other"
    other.mkdir()
    alias = tmp_path / "result_parent"
    alias.symlink_to(other, target_is_directory=True)
    args["result_path"] = alias / "result.json"

    def swap_result_parent(selection, labels):
        alias.unlink()
        alias.symlink_to(args["selection_dir"], target_is_directory=True)
        return _result(selection, labels)

    args["build_result"] = swap_result_parent
    with pytest.raises(ValueError, match="outside private evidence"):
        adapter.run_labels(**args)
    assert calls == ["warmup", "positive:kind", "positive:relation"]
    assert not (other / "result.json").exists()
    assert not (args["selection_dir"] / "result.json").exists()
    assert (args["label_dir"] / "finish.json").exists()


def test_guard_rechecks_after_prepare_before_first_live_call(rig, tmp_path):
    args, calls, attested = rig
    other = tmp_path / "other"
    other.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(other, target_is_directory=True)
    args["label_dir"] = alias / "labels"

    def swap_label_parent(selection):
        alias.unlink()
        alias.symlink_to(args["selection_dir"], target_is_directory=True)
        return _prepare_labels(selection)

    args["prepare_labels"] = swap_label_parent
    with pytest.raises(ValueError, match="overlap"):
        adapter.run_labels(**args)
    assert not calls and not attested and not (other / "labels").exists()


def test_replay_only_enforces_same_runtime_and_does_not_call_model(rig, tmp_path):
    args, calls, attested = rig
    original = adapter.run_labels(**args)
    prior_calls, prior_attested = list(calls), list(attested)
    replay_path = tmp_path / "replay.json"
    result = adapter.run_labels(**(args | {"replay_only": True, "result_path": replay_path}))
    assert result == original
    assert calls == prior_calls and attested == prior_attested
    # Both historical finish and start could be self-consistent yet disagree
    # with the verified selection session; replay still must reject.
    for path in (args["label_dir"] / "start.json", args["label_dir"] / "finish.json"):
        data = json.loads(path.read_text())
        data["runtime"]["container_id"] = "unrelated"
        path.write_text(json.dumps(data))
    refused = tmp_path / "refused.json"
    with pytest.raises(ValueError, match="captured runtime differs from prior phase"):
        adapter.run_labels(**(args | {"replay_only": True, "result_path": refused}))
    assert not refused.exists() and calls == prior_calls and attested == prior_attested


def test_no_eligible_selection_performs_no_model_or_runtime_calls(rig, tmp_path):
    args, calls, attested = rig
    selection_dir = tmp_path / "empty_selection"
    _selection_evidence(selection_dir, args["selection_plan"], empty=True)
    selection = {
        "protocol_sha256": SELECTION_PROTOCOL,
        **session.replay(
            selection_dir, SELECTION_PROTOCOL, args["selection_plan"], _selection_interpret
        ),
    }
    args |= {"selection_dir": selection_dir, "selection_result": selection}
    result = adapter.run_labels(**args)
    assert result["labels"]["complete"] is True
    assert result["labels"]["planned_calls"] == 0
    assert result["labels"]["runtime_final_attested"] is False
    assert not calls and not attested and not args["label_dir"].exists()
    assert args["result_path"].exists()


def test_incomplete_label_scoring_refused(rig, monkeypatch):
    args, _, _ = rig

    def failed(*_, **__):
        from scripts.as_safety_negation_scope_runtime_v3 import PostAttemptAttestationError

        raise PostAttemptAttestationError(50, _evidence('{"untrusted":"private"}'))

    monkeypatch.setattr(session, "preflight_and_attempt", failed)
    args["build_result"] = lambda sel, labels: _result(sel, labels) | {"summary": {"score": 1}}
    with pytest.raises(ValueError, match="completion/scoring"):
        adapter.run_labels(**args)
    assert not args["result_path"].exists()
    assert not (args["label_dir"] / "finish.json").exists()
