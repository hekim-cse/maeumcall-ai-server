import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_contract_recovery_runner as runner
from experiments.release_schema_constraint import reservation_transition_runner as shared
from experiments.release_schema_constraint.multiturn_reconfirm_runner import seed_dialogue
from llm.structured_output import complete_validated_json


@pytest.fixture
def cases():
    raw = runner.REVIEWED.read_bytes()
    return runner.validate_inputs(json.loads(raw), raw, json.loads(runner.PROTOCOL.read_bytes()))


@pytest.fixture
def chat_client():
    client = TestClient(main.app, raise_server_exceptions=False)
    try:
        yield client
    finally:
        client.close()


def _completion(case, action="unknown", **fields):
    return json.dumps(
        {
            **dict.fromkeys(case["initial"]["fields"]),
            "intent": "reservation",
            "user_action": action,
            "selected_time": None,
            **fields,
        },
        ensure_ascii=False,
    )


def test_schedule_is_balanced_and_keeps_gold_out_of_requests(cases):
    assert set(cases[0]) == {"id", "scenario", "initial", "seed_utterance", "user_messages"}
    for block in range(4):
        schedule = runner.scheduled_dialogues(cases, block)
        assert sum(len(case["user_messages"]) for _, case in schedule) == 20
        for offset in range(4):
            assert {schedule[4 * case + offset][0] for case in range(4)} == set(runner.ARMS)
    with pytest.raises(ValueError, match="case block"):
        runner.scheduled_dialogues(cases, 4)


def test_all_approved_initial_states_reachable_in_native_chat(chat_client, cases):
    for case in cases:
        seed = seed_dialogue(chat_client, case)
        state = seed["response"]["scenarioState"]
        prior = case["initial"]
        assert seed["response"]["conversationState"] == prior["conversation_state"]
        assert {key: state[key] for key in prior["fields"]} == prior["fields"]


@pytest.mark.parametrize(
    ("case_id", "field", "value"),
    [
        ("XR01", "user_name", "황보예린"),
        ("XR05", "time", "오후 7시 25분"),
        ("XR09", "service_type", "턱선 길이 레이어드 커트"),
        ("XR13", "duration", "95분"),
    ],
)
@pytest.mark.parametrize("arm", runner.ARMS)
def test_real_chat_isolates_explicit_wrong_state_recovery(
    chat_client, cases, case_id, field, value, arm
):
    case = next(case for case in cases if case["id"] == case_id)
    seed = seed_dialogue(chat_client, case)
    raw = _completion(case, f"change_{field}", **{field: value})
    row = next(runner.run_dialogue(chat_client, lambda _: raw, arm, case, seed))
    if arm in {"recovery", "both"}:
        assert row["http_status"] == 200
        assert row["recovery_reason"] == "unsupported_correction"
        prior = case["initial"]
        state = row["response"]["scenarioState"]
        assert state["conversation_state"] == prior["conversation_state"]
        assert {key: state[key] for key in prior["fields"]} == {**prior["fields"], field: value}
        assert len(row["model_calls"]) == 1
    else:
        assert row["http_status"] == 502
        assert row["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
        assert row["recovery_reason"] is None
        assert row["span_statuses"] == {}
        assert len(row["model_calls"]) == 2


def test_span_repairs_native_valid_draft_without_recovering_contract(chat_client, cases):
    case = cases[2]
    seed = seed_dialogue(chat_client, case)
    raw = _completion(case, "continue_collecting", user_name="예린")
    baseline = next(runner.run_dialogue(chat_client, lambda _: raw, "current", case, seed))
    repaired = next(runner.run_dialogue(chat_client, lambda _: raw, "span", case, seed))
    assert baseline["response"]["scenarioState"]["user_name"] == "예린"
    assert repaired["response"]["scenarioState"]["user_name"] == "황보예린"
    assert repaired["recovery_reason"] is None
    assert repaired["span_statuses"] == {"user_name": "boundary_repair"}
    assert len(repaired["model_calls"]) == len(baseline["model_calls"]) == 1


def test_combined_validation_runs_native_repair_then_span(monkeypatch):
    from experiments.release_schema_constraint import reservation_contract_recovery_policy as policy

    record = {
        "request": {
            "conversationState": "asking_time",
            "userMessage": "이번 예약을 정정해 주세요.",
            "scenarioState": {"user_name": "문시완"},
        }
    }
    calls = []

    def validate(draft):
        calls.append(("native", draft["step"]))
        if draft["step"] == 0:
            raise ValueError("native contract failure")
        return draft

    def repair(operation, state, utterance, raw, error):
        calls.append(("recovery", raw["step"]))
        assert str(error) == "native contract failure"
        return {"step": 1}, "unsupported_correction"

    def span(operation, state, utterance, native):
        calls.append(("span", native["step"]))
        return {"step": 2}, {"user_name": "boundary_repair"}

    monkeypatch.setattr(policy, "recover_contract_delta", repair)
    monkeypatch.setattr(policy, "select_grounded_spans", span)
    module = SimpleNamespace(complete_validated_json=complete_validated_json)
    hook = runner._validator_hook(module, "both", record)
    result = hook(
        [], completion=lambda _: '{"step":0}', validator=validate, operation="hospital_extraction"
    )

    assert calls == [("native", 0), ("recovery", 0), ("native", 1), ("span", 1), ("native", 2)]
    assert result == {"step": 2}
    assert record["recovery_reason"] == "unsupported_correction"
    assert record["span_statuses"] == {"user_name": "boundary_repair"}


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize("malformed", ("missing_fields", "invalid_action", "extra_key", "blank"))
def test_invalid_contract_leaves_followup_unattempted(chat_client, cases, arm, malformed):
    case = cases[1]
    seed = seed_dialogue(chat_client, case)
    raw = {
        "missing_fields": "{}",
        "invalid_action": _completion(case, "not_an_action"),
        "extra_key": _completion(case, unexpected="불필요한 값"),
        "blank": "   ",
    }[malformed]
    first, second = runner.run_dialogue(chat_client, lambda _: raw, arm, case, seed)
    assert first["http_status"] == 502
    assert first["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
    assert len(first["model_calls"]) == 2
    assert first["recovery_reason"] is None
    assert not first["span_statuses"]
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["request"] is second["http_status"] is second["elapsed_seconds"] is None
    assert second["recovery_reason"] is None
    assert not second["span_statuses"]


def test_frozen_block_reuses_native_receipts_without_model(monkeypatch, tmp_path, cases):
    checkout = "a" * 40
    protocol = json.loads(runner.PROTOCOL.read_bytes())

    def provider(_):
        return _completion(cases[0])

    monkeypatch.setattr(shared, "_clean_checkout", lambda: checkout)
    monkeypatch.setattr(shared, "committed_source_paths", lambda _: frozenset({"main.py"}))
    monkeypatch.setattr(
        shared,
        "_prepare_runtime",
        lambda _: (
            provider,
            protocol["model_artifact_sha256"],
            protocol["software"],
            protocol["runtime"],
        ),
    )
    tmp_path.chmod(0o700)
    output = tmp_path / "block-0"
    runner.run(output, 0, expected_checkout=checkout)

    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line) for line in (output / "raw.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    receipt = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert manifest["checkout"] == checkout
    assert manifest["source_provenance_version"] == shared.SOURCE_PROVENANCE_VERSION
    assert manifest["source_sha256"] == {"main.py": shared._hash(shared.ROOT / "main.py")}
    assert manifest["arms"] == list(runner.ARMS)
    assert manifest["schedule"] == [[row["arm"], row["case_id"], row["turn"]] for row in rows]
    assert all(row["http_status"] == 200 and row["followup_field"] is None for row in rows)
    assert all(row["recovery_reason"] is None and row["span_statuses"] == {} for row in rows)
    assert receipt["requests"] == receipt["model_calls"] == 20
    assert receipt["raw_sha256"] == shared._hash(output / "raw.jsonl")
