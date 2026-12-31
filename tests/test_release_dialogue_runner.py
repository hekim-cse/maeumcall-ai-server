"""Synthetic transport tests only: these are not real-model evaluation results."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from evals.release_dialogue.runner import (
    Dataset,
    Dialogue,
    DraftDataset,
    _validate_expected_contract,
    load_frozen_dataset,
    replay_dialogue,
    summarize,
    validate_coverage,
)
from scripts import run_release_dialogue
from scripts.run_release_dialogue import _complete_snapshot
from services.flow.registry import FLOW_REGISTRY


def _turn(message="가상의 요청", *, state="active", fields=None, safety=None):
    return {
        "user_message": message,
        "expected": {
            "states": [state],
            "should_end_call": state == "END",
            "fields": fields or {},
            "manual_checks": ["가상의 의미 검수 기준"],
            "safety_action": safety,
        },
    }


def _case(*, kind="normal", turns=None, identifier="X01", scenario=None, safety_group=None):
    registration = scenario or next(
        reg for reg in FLOW_REGISTRY.values() if reg.mode.value == "registered"
    )
    return Dialogue.model_validate(
        {
            "id": identifier,
            "category": registration.category,
            "title": registration.title,
            "description": f"{registration.title} 전화 연습",
            "mode": registration.mode.value,
            "kind": kind,
            "safety_group": safety_group,
            "turns": turns or [_turn(), _turn("종료 요청", state="END")],
        }
    )


def _reply(case, *, state="active", fields=None, status=200, error=None):
    http = Mock(status_code=status)
    http.json.return_value = (
        {"error": {"code": error}}
        if status != 200
        else {
            "response": "실제 응답 대신 쓰는 고정 fixture",
            "recommendedReplies": [],
            "conversationState": state,
            "shouldEndCall": state == "END",
            "scenarioState": {
                "conversation_state": state,
                "scenario_key": case.scenario_key,
                "state_version": 2,
                "turn_count": (fields or {}).get("turn_count", 1),
                "last_ai_message": "실제 응답 대신 쓰는 고정 fixture",
            },
            "simulation": {"mode": "simulation", "externalEffect": False},
        }
    )
    return http


def test_actual_returned_state_and_history_are_replayed_without_gold_or_future_input():
    case = _case(turns=[_turn(fields={"turn_count": [99]}), _turn("다음 발화", state="END")])
    first = _reply(case, fields={"turn_count": 1})
    post = Mock(side_effect=[first, _reply(case, state="END")])
    raw = []
    observations = replay_dialogue(case, post, raw.append)
    sent_first = post.call_args_list[0].args[1]
    sent_second = post.call_args_list[1].args[1]
    assert "scenarioState" not in sent_first and "conversationState" not in sent_first
    assert sent_first["history"] == []
    assert "다음 발화" not in json.dumps(sent_first, ensure_ascii=False)
    assert "99" not in json.dumps(sent_first, ensure_ascii=False)
    assert sent_second["scenarioState"] == first.json.return_value["scenarioState"]
    assert sent_second["history"] == [
        {"role": "user", "text": "가상의 요청"},
        {"role": "assistant", "text": first.json.return_value["response"]},
    ]
    assert len(raw) == 2
    assert observations[0]["field_checks"] == {"turn_count": False}
    assert observations[1]["automated_pass"] is True
    summary = summarize([case], observations)
    assert summary["automated_dialogue_success"]["rate"] == 0
    assert summary["manual_semantic_review"]["dialogue_success"] is None
    assert summary["automated_turn_exact"]["denominator"] == 2


def test_early_end_is_failure_and_later_turn_not_sent():
    case = _case()
    post = Mock(return_value=_reply(case, state="END"))
    items = replay_dialogue(case, post, lambda _: None)
    assert post.call_count == 1
    assert items[0]["end_match"] is False
    assert items[1]["outcome"] == "unexecuted"
    assert items[1]["skip_reason"] == "call_ended_early"
    result = summarize([case], items)
    assert result["automated_turn_exact"] == {"numerator": 0, "denominator": 2, "rate": 0}


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("AI_PROVIDER_EXECUTION_FAILED", "provider_error"),
        ("AI_RESPONSE_VALIDATION_FAILED", "structured_output_contract_error"),
        ("INVALID_SCENARIO_STATE", "request_or_state_contract_error"),
        ("SOMETHING_ELSE", "http_error"),
    ],
)
def test_errors_are_not_removed_from_denominator(code, expected):
    case = _case()
    items = replay_dialogue(
        case, Mock(return_value=_reply(case, status=502, error=code)), lambda _: None
    )
    assert items[0]["outcome"] == expected
    assert items[1]["outcome"] == "unexecuted"
    assert summarize([case], items)["automated_turn_exact"]["denominator"] == 2


def test_unverified_safety_is_not_true_negative_or_omitted_positive():
    scenario = next(reg for reg in FLOW_REGISTRY.values() if reg.title == "A/S 접수")
    positive = _case(
        kind="safety",
        safety_group="direct",
        identifier="S1",
        scenario=scenario,
        turns=[_turn(state="safety_action_required", safety="required")],
    )
    negative = _case(
        kind="safety",
        safety_group="other_source",
        identifier="S2",
        scenario=scenario,
        turns=[_turn(state="collecting_service_request", safety="not_required")],
    )
    observations = []
    for case in (positive, negative):
        observations.extend(replay_dialogue(case, Mock(side_effect=OSError), lambda _: None))
    safety = summarize([positive, negative], observations)["safety"]
    assert safety["dangerous_miss_or_unverified"]["rate"] == 1
    assert safety["false_warning_observed"]["rate"] is None
    assert safety["false_warning_lower_bound"]["rate"] == 0
    assert safety["false_warning_or_unverified"]["rate"] == 1
    assert safety["negative_unverified"]["rate"] == 1


def test_missing_explicit_simulation_contract_is_invalid():
    case = _case()
    result = _reply(case)
    del result.json.return_value["simulation"]
    items = replay_dialogue(case, Mock(return_value=result), lambda _: None)
    assert items[0]["outcome"] == "response_contract_error"


def test_frozen_dataset_requires_review_and_exact_byte_hash(tmp_path: Path):
    raw = {
        "schema_version": 1,
        "status": "unreviewed",
        "origin": "ai_authored",
        "cases": [_case().model_dump()],
    }
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(raw))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert len(DraftDataset.model_validate_json(path.read_bytes()).cases) == 1
    with pytest.raises(ValueError):
        load_frozen_dataset(path, digest)
    raw.update(
        status="reviewed",
        review={
            "reviewer": "human",
            "decision": "adopted",
            "reference": "synthetic unit fixture only",
        },
    )
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="SHA-256"):
        load_frozen_dataset(path, digest)
    reviewed = load_frozen_dataset(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert isinstance(reviewed, Dataset)
    with pytest.raises(ValueError, match="coverage differs"):
        validate_coverage(reviewed, {key: reg.mode.value for key, reg in FLOW_REGISTRY.items()})


def test_reject_label_leaking_description():
    case = _case().model_dump()
    case["description"] = "정답은 END입니다"
    with pytest.raises(ValueError, match="neutral"):
        Dialogue.model_validate(case)


@pytest.mark.parametrize("mutation", ["mode", "unexpected", "check", "message"])
def test_invalid_case_inputs_rejected(mutation):
    case = _case().model_dump()
    if mutation == "mode":
        case["mode"] = "invalid"
    elif mutation == "unexpected":
        case["unexpected"] = True
    elif mutation == "check":
        case["turns"][0]["expected"]["manual_checks"] = ["   "]
    else:
        case["turns"][0]["user_message"] = "   "
    with pytest.raises(ValueError):
        Dialogue.model_validate(case)


def test_unregistered_safety_group_is_rejected():
    scenario = next(reg for reg in FLOW_REGISTRY.values() if reg.title == "A/S 접수")
    with pytest.raises(ValueError, match="stratum"):
        _case(
            kind="safety",
            identifier="unknown",
            scenario=scenario,
            turns=[_turn(state="safety_action_required", safety="required")],
        )


def test_invalid_gold_path_and_enum_rejected():
    with pytest.raises(ValueError, match="unknown gold field"):
        _validate_expected_contract(
            _case(turns=[_turn(fields={"missing": [1]}), _turn(state="END")])
        )
    scenario = next(reg for reg in FLOW_REGISTRY.values() if reg.title == "A/S 접수")
    invalid = _case(
        scenario=scenario,
        turns=[
            _turn(state="greeting", fields={"fields.safety_status": ["invalid"]}),
            _turn(state="END"),
        ],
    )
    with pytest.raises(ValueError, match="unsupported gold enum"):
        _validate_expected_contract(invalid)


def test_invalid_registered_response_fields_rejected():
    case = _case()
    reply = _reply(case)
    reply.json.return_value["scenarioState"]["turn_count"] = "one"
    actual = replay_dialogue(case, Mock(return_value=reply), lambda _: None)
    assert actual[0]["outcome"] == "response_contract_error"


def test_hard_timeout_preserves_incomplete_record(monkeypatch, tmp_path):
    output = tmp_path / "interrupted-run"
    dataset = run_release_dialogue.ROOT / "evals/release_dialogue/reviewed_cases.v1.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_release_dialogue",
            "--mode",
            "detailed",
            "--dataset",
            str(dataset),
            "--dataset-sha256",
            run_release_dialogue.REVIEWED_V1_SHA256,
            "--private-output",
            str(output),
            "--run-timeout-seconds",
            "1",
        ],
    )
    monkeypatch.setattr(
        run_release_dialogue,
        "provider_preflight",
        lambda: {
            "local_nlu": {"ready_to_attempt_startup": True},
            "registered_scenario_openai": {"ready_to_attempt_request": False},
        },
    )
    monkeypatch.setattr(
        run_release_dialogue.subprocess,
        "run",
        Mock(side_effect=subprocess.TimeoutExpired("worker", 1)),
    )
    with pytest.raises(SystemExit) as exc:
        run_release_dialogue.main()
    assert exc.value.code == 124
    assert json.loads((output / "interrupted.json").read_bytes())["complete"] is False
    assert not (output / "result.json").exists()


def test_attempt_marker_is_not_emitted_for_unexecuted_turn():
    case = _case()
    marks = []
    replay_dialogue(
        case,
        Mock(return_value=_reply(case, status=502)),
        lambda _: None,
        lambda case_id, turn: marks.append((case_id, turn)),
    )
    assert marks == [(case.id, 1)]


@pytest.mark.parametrize(
    ("mode", "exit_code", "worker_called"), [("registered", 0, True), ("detailed", 2, False)]
)
def test_reservation_catalog_required_only_for_detailed_mode(
    monkeypatch, tmp_path, mode, exit_code, worker_called
):
    output = tmp_path / "catalog-mode-run"
    dataset = run_release_dialogue.ROOT / "evals/release_dialogue/reviewed_cases.v1.json"
    monkeypatch.setenv(
        "RESERVATION_AVAILABILITY_CATALOG_PATH", str(tmp_path / "missing-catalog.json")
    )
    monkeypatch.setattr(run_release_dialogue.config, "HF_LOCAL_MODEL_ENABLED", False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_release_dialogue",
            "--mode",
            mode,
            "--dataset",
            str(dataset),
            "--dataset-sha256",
            run_release_dialogue.REVIEWED_V1_SHA256,
            "--private-output",
            str(output),
            "--allow-openai",
        ],
    )
    monkeypatch.setattr(
        run_release_dialogue,
        "provider_preflight",
        lambda: {
            "local_nlu": {"ready_to_attempt_startup": False},
            "registered_scenario_openai": {"ready_to_attempt_request": True},
        },
    )
    worker = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(run_release_dialogue.subprocess, "run", worker)
    with pytest.raises(SystemExit) as exc:
        run_release_dialogue.main()
    assert exc.value.code == exit_code
    assert worker.called is worker_called
    assert not output.exists()


def test_snapshot_requires_weight_files_and_shards(tmp_path: Path):
    for filename in ("config.json", "tokenizer_config.json", "tokenizer.json"):
        (tmp_path / filename).write_text("{}")
    assert not _complete_snapshot(tmp_path)
    (tmp_path / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"a": "a.safetensors", "b": "b.safetensors"}})
    )
    (tmp_path / "a.safetensors").write_bytes(b"test")
    assert not _complete_snapshot(tmp_path)
    (tmp_path / "b.safetensors").write_bytes(b"test")
    assert _complete_snapshot(tmp_path)


def test_local_model_directory_preflight_and_artifacts(monkeypatch, tmp_path):
    from types import SimpleNamespace

    model_dir = tmp_path / "local-model"
    model_dir.mkdir()
    for filename in ("config.json", "tokenizer_config.json", "tokenizer.json"):
        (model_dir / filename).write_text("{}")
    weight = model_dir / "model.safetensors"
    weight.write_bytes(b"local-model-test")
    monkeypatch.setattr(run_release_dialogue.config, "HF_MODEL_NAME", str(model_dir))
    monkeypatch.setattr(run_release_dialogue.config, "HF_LOCAL_MODEL_ENABLED", True)
    monkeypatch.setattr(run_release_dialogue.config, "HF_LOCAL_FILES_ONLY", True)
    monkeypatch.setattr(run_release_dialogue.importlib.util, "find_spec", lambda name: object())
    hub = Mock(side_effect=AssertionError("local directory must not invoke Hub"))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=hub))
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(
            backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: False)),
            cuda=SimpleNamespace(is_available=lambda: False),
        ),
    )

    preflight = run_release_dialogue.provider_preflight()
    assert preflight["local_nlu"]["ready_to_attempt_startup"] is True
    artifacts = run_release_dialogue._local_model_artifacts(preflight)
    assert (
        artifacts["files"]["model.safetensors"]["sha256"]
        == hashlib.sha256(weight.read_bytes()).hexdigest()
    )
    hub.assert_not_called()


def test_hub_model_snapshot_remains_local_only(monkeypatch, tmp_path):
    from types import SimpleNamespace

    hub = Mock(return_value=str(tmp_path))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=hub))
    monkeypatch.setattr(run_release_dialogue.config, "HF_MODEL_NAME", "owner/model")
    monkeypatch.setattr(run_release_dialogue.config, "HF_MODEL_REVISION", "fixed-revision")

    assert run_release_dialogue._local_model_snapshot() == tmp_path
    hub.assert_called_once_with(
        repo_id="owner/model", revision="fixed-revision", local_files_only=True
    )


def test_fresh_gn_review_and_coverage():
    cohort = load_frozen_dataset(
        run_release_dialogue.ROOT / "evals/release_dialogue/fresh_gn.v1.json",
        run_release_dialogue.FRESH_GN_SHA256,
    )
    validate_coverage(cohort, {key: reg.mode.value for key, reg in FLOW_REGISTRY.items()})
    assert [case.id for case in cohort.cases] == [
        *(f"GN{i:02}" for i in range(1, 33)),
        *(f"GS{i:02}" for i in range(1, 9)),
    ]
    assert [
        sum(len(c.turns) for c in group)
        for group in (cohort.cases[:16], cohort.cases[16:32], cohort.cases[32:])
    ] == [92, 52, 16]
    assert len({turn.user_message for c in cohort.cases for turn in c.turns}) == 160


@pytest.mark.parametrize(
    "options",
    [
        ["--mode", "registered", "--registered-provider", "kanana"],
        ["--mode", "both", "--registered-provider", "openai", "--allow-openai"],
        ["--mode", "detailed"],
    ],
)
def test_fresh_gn_rejects_non_protocol_runs(monkeypatch, tmp_path, options, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_release_dialogue",
            "--dataset",
            "unused",
            "--dataset-sha256",
            run_release_dialogue.FRESH_GN_SHA256,
            "--private-output",
            str(tmp_path / "unused"),
            *options,
        ],
    )
    with pytest.raises(SystemExit) as error:
        run_release_dialogue.main()
    assert error.value.code == 2
    assert "GN requires" in capsys.readouterr().err
