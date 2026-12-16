import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_cross_sentence_runner as runner
from experiments.release_schema_constraint.multiturn_reconfirm_runner import seed_dialogue
from experiments.release_schema_constraint.reservation_state_metrics import _equivalent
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


def test_frozen_schedule_and_native_seeds_for_all_four_scenarios(chat_client, cases):
    assert set(cases[0]) == {"id", "scenario", "initial", "seed_utterance", "user_messages"}
    for block in range(4):
        schedule = runner.scheduled_dialogues(cases, block)
        assert len(schedule) == 24
        assert sum(len(case["user_messages"]) for _, case in schedule) == 28
        for index in range(6):
            rows = schedule[index * 4 : index * 4 + 4]
            rotation = (block * 6 + index) % 4
            assert tuple(arm for arm, _ in rows) == runner.ARMS[rotation:] + runner.ARMS[:rotation]
            assert all(case is rows[0][1] for _, case in rows)
    for case in cases:
        body = seed_dialogue(chat_client, case)["response"]
        assert body["conversationState"] == case["initial"]["conversation_state"]
        assert {field: body["scenarioState"][field] for field in case["initial"]["fields"]} == case[
            "initial"
        ]["fields"]


@pytest.mark.parametrize("arm", runner.ARMS)
def test_existing_xr_contract_recovery_is_present_in_all_arms(chat_client, cases, arm):
    case = cases[0]
    seed = seed_dialogue(chat_client, case)
    raw = _completion(case, "change_date", date="2037-01-26")
    row = next(runner.run_dialogue(chat_client, lambda _: raw, arm, case, seed))

    assert row["http_status"] == 200
    assert row["recovery_reason"] == "unsupported_correction"
    assert row["response"]["scenarioState"]["date"] == "2037-01-26"
    assert len(row["model_calls"]) == 1


@pytest.mark.parametrize(
    ("case_id", "field", "expected"),
    [
        ("CS03", "date", "2037-01-26"),
        ("CS09", "party_size", "7명"),
        ("CS15", "designer", "선오"),
        ("CS21", "duration", "105분"),
    ],
)
@pytest.mark.parametrize("arm", runner.ARMS)
def test_linked_reference_survives_only_when_reference_enabled(
    chat_client, cases, case_id, field, expected, arm
):
    case = next(case for case in cases if case["id"] == case_id)
    seed = seed_dialogue(chat_client, case)
    raw = _completion(case)
    row = next(runner.run_dialogue(chat_client, lambda _: raw, arm, case, seed))

    assert row["http_status"] == 200
    linked = arm in {"reference", "both"}
    assert row["reference_statuses"] == ({field: "linked"} if linked else {})
    assert row["evidence_statuses"] == {}
    expected_value = expected if linked else case["initial"]["fields"][field]
    assert _equivalent(field, row["response"]["scenarioState"][field], expected_value)


@pytest.mark.parametrize("arm", runner.ARMS)
def test_evidence_omits_unrelated_time_independently_of_reference(chat_client, cases, arm):
    case = cases[1]
    seed = seed_dialogue(chat_client, case)
    raw = _completion(case, "continue_collecting", date="2037-01-26", time="오전 11시")
    row = next(runner.run_dialogue(chat_client, lambda _: raw, arm, case, seed))

    assert row["http_status"] == 200
    filtered = arm in {"evidence", "both"}
    assert row["response"]["scenarioState"]["date"] == "2037-01-26"
    assert row["response"]["scenarioState"]["time"] == (None if filtered else "오전 11시")
    assert row["evidence_statuses"] == ({"time": "ungrounded_role"} if filtered else {})
    assert row["reference_statuses"] == {}


def test_cross_sentence_fallback_runs_after_common_recovery_and_before_evidence(monkeypatch):
    from experiments.release_schema_constraint import reservation_cross_sentence_policy as policy

    record = {
        "request": {
            "conversationState": "asking_time",
            "userMessage": "앞에서 말한 날짜로 바꿔 주세요.",
            "scenarioState": {"date": "2037-01-11"},
        }
    }
    calls = []

    def validate(delta):
        calls.append(("native", delta["step"]))
        if delta["step"] == 0:
            raise ValueError("native contract failure")
        return delta

    def recover_xr(operation, state, utterance, raw, error):
        calls.append(("xr_recovery", raw["step"]))
        assert str(error) == "native contract failure"
        return None

    def recover_reference(operation, state, utterance, raw, error):
        calls.append(("reference_recovery", raw["step"]))
        return {"step": 1}, "referenced_correction"

    def span(operation, state, utterance, native):
        calls.append(("span", native["step"]))
        return {"step": 2}, {"date": "boundary_repair"}

    def reference(operation, state, utterance, native):
        calls.append(("reference", native["step"]))
        return {"step": 3}, {"date": "linked"}

    def evidence(operation, state, utterance, prior, native, links):
        calls.append(("evidence", native["step"]))
        assert links == {"date": "linked"}
        return {"step": 4}, {"time": "ungrounded_role"}

    monkeypatch.setattr(runner, "recover_contract_delta", recover_xr)
    monkeypatch.setattr(runner, "select_grounded_spans", span)
    monkeypatch.setattr(policy, "recover_referenced_correction", recover_reference)
    monkeypatch.setattr(policy, "apply_cross_sentence_reference", reference)
    monkeypatch.setattr(policy, "apply_context_field_evidence", evidence)
    module = SimpleNamespace(complete_validated_json=complete_validated_json)

    out = runner._validator_hook(module, "both", record)(
        [], completion=lambda _: '{"step":0}', validator=validate, operation="hospital_extraction"
    )

    assert out == {"step": 4}
    assert calls == [
        ("native", 0),
        ("xr_recovery", 0),
        ("reference_recovery", 0),
        ("native", 1),
        ("span", 1),
        ("native", 2),
        ("reference", 2),
        ("native", 3),
        ("evidence", 3),
        ("native", 4),
    ]
    assert record["recovery_reason"] == "referenced_correction"
    assert record["span_statuses"] == {"date": "boundary_repair"}
    assert record["reference_statuses"] == {"date": "linked"}
    assert record["evidence_statuses"] == {"time": "ungrounded_role"}


@pytest.mark.parametrize("arm", runner.ARMS)
@pytest.mark.parametrize(
    ("raw_override", "fields", "error_fragment"),
    [
        ("{}", {}, "response keys mismatch"),
        (" \t\n", {}, "response must not be empty"),
        (None, {"action": "change_unknown_field"}, "user_action must be one of"),
        (None, {"action": " \t"}, "user_action must be one of"),
        (None, {"unexpected_field": "값"}, "unexpected=['unexpected_field']"),
    ],
    ids=["missing-keys", "blank-completion", "illegal-enum", "blank-action", "extra-key"],
)
def test_malformed_output_is_never_salvaged_and_followup_is_unattempted(
    chat_client, cases, arm, raw_override, fields, error_fragment
):
    case = cases[4]
    seed = seed_dialogue(chat_client, case)
    raw = raw_override if raw_override is not None else _completion(case, **fields)
    prompts = []

    def provider(messages):
        prompts.append(messages[-1]["content"])
        return raw

    first, second = runner.run_dialogue(chat_client, provider, arm, case, seed)
    assert first["http_status"] == 502
    assert first["response"]["error"]["code"] == "AI_RESPONSE_VALIDATION_FAILED"
    assert len(first["model_calls"]) == 2
    assert len(prompts) == 2
    assert error_fragment in prompts[1]
    assert second["skip_reason"] == "prior_turn_failed"
    assert second["request"] is second["http_status"] is second["elapsed_seconds"] is None
    for row in (first, second):
        assert row["recovery_reason"] is None
        assert row["span_statuses"] == row["reference_statuses"] == row["evidence_statuses"] == {}


@pytest.mark.parametrize("arm", ("reference", "both"))
def test_referenced_correction_treats_blank_selected_time_as_native_null(chat_client, cases, arm):
    case = cases[2]
    seed = seed_dialogue(chat_client, case)
    result = []
    for selected_time in (None, " \t\n"):
        raw = _completion(case, "change_date", date="2037-01-26", selected_time=selected_time)
        result.append(
            next(runner.run_dialogue(chat_client, lambda _, raw=raw: raw, arm, case, seed))
        )

    null, blank = result
    assert null["http_status"] == blank["http_status"] == 200
    assert null["response"] == blank["response"]
    assert null["recovery_reason"] == blank["recovery_reason"] == "referenced_correction"
    assert null["reference_statuses"] == blank["reference_statuses"] == {"date": "linked"}
    assert null["span_statuses"] == blank["span_statuses"]
    assert null["evidence_statuses"] == blank["evidence_statuses"] == {}
    assert len(null["model_calls"]) == len(blank["model_calls"]) == 1
    state = blank["response"]["scenarioState"]
    assert state["selected_time"] is None
    assert _equivalent("date", state["date"], "2037-01-26")


def test_ambiguous_reference_holds_and_followup_uses_same_arm_actual_state(chat_client, cases):
    case = cases[4]
    seed = seed_dialogue(chat_client, case)
    for arm, first_date in (("baseline", "2037-01-26"), ("reference", "2037-01-11")):
        raw = iter(
            _completion(case, "continue_collecting", date=date)
            for date in ("2037-01-26", "2037-01-29")
        )
        first, second = runner.run_dialogue(
            chat_client, lambda _, raw=raw: next(raw), arm, case, seed
        )
        assert [first["http_status"], second["http_status"]] == [200, 200]
        assert first["response"]["scenarioState"]["date"] == first_date
        assert first["reference_statuses"] == ({"date": "ambiguous"} if arm == "reference" else {})
        assert second["request"]["scenarioState"] == first["response"]["scenarioState"]
        assert second["request"]["history"][-1]["text"] == first["response"]["response"]
        assert second["response"]["scenarioState"]["date"] == "2037-01-29"
