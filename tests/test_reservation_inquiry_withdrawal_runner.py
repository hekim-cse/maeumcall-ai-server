import json

import pytest
from fastapi.testclient import TestClient

import main
from experiments.release_schema_constraint import reservation_hospital_502_runner as hz
from experiments.release_schema_constraint import reservation_inquiry_withdrawal_runner as hw
from experiments.release_schema_constraint.reservation_time_contract_runner import seed_rt_dialogue
from services.flow.reservation.hospital.llm_structured import DEFAULT_HOSPITAL_STRUCTURED_RESULT


@pytest.fixture
def cases():
    encoded = hz.REVIEWED.read_bytes()
    return {
        case["id"]: case
        for case in hz.validate_inputs(
            json.loads(encoded), encoded, json.loads(hz.PROTOCOL.read_bytes())
        )
    }


@pytest.fixture
def client():
    with TestClient(main.app, raise_server_exceptions=False) as app_client:
        yield app_client


def _run(client, case, overrides=None):
    seed = seed_rt_dialogue(client, case)
    raw = json.dumps(
        {
            **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
            "intent": "reservation_unavailable",
            "user_action": "ask_other_time",
            **(overrides or {}),
        },
        ensure_ascii=False,
    )

    def provide(_messages):
        return raw

    return [next(hw.run_dialogue(client, provide, arm, case, seed)) for arm in hw.ARMS]


def test_withdrawn_inquiry_that_model_selects_off_list_stays_on_unavailable(client, cases):
    baseline, treatment = _run(
        client,
        cases["HZ03"],
        {"user_action": "select_alternative_time", "selected_time": "오전 9시 20분"},
    )
    assert baseline["request"] == treatment["request"]
    assert baseline["http_status"] == treatment["http_status"] == 200
    assert baseline["recovery_reason"] == "alternative_off_list"
    assert treatment["recovery_reason"] == "inquiry_withdrawal_preserved"
    assert baseline["response"]["conversationState"] == "suggest_alternative"
    assert treatment["response"]["conversationState"] == "reservation_unavailable"
    actual = treatment["response"]["scenarioState"]
    assert actual["user_action"] == "unknown"
    before = treatment["request"]["scenarioState"]
    for field in ("time", "alternative_times", "availability_status", "availability_reason"):
        assert actual.get(field) == before.get(field), field


@pytest.mark.parametrize(
    ("case_id", "selected_time"),
    [
        ("HZ02", "오후 1시 15분"),
        ("HZ05", "오전 10시 40분"),
        ("HZ07", None),
        ("HZ11", None),
    ],
)
def test_withdrawal_guard_does_not_repair_unrelated_contract_errors(
    client, cases, case_id, selected_time
):
    baseline, treatment = _run(client, cases[case_id], {"selected_time": selected_time})
    assert baseline["http_status"] == treatment["http_status"] == 502
    assert treatment["recovery_reason"] is None


@pytest.mark.parametrize(
    "withdrawal",
    [
        "그 시간은 더 알아보지 않으셔도 돼요.",
        "그 시간은 확인 안 해 주셔도 돼요.",
        "그 시간은 확인하지 말아 주세요.",
    ],
)
@pytest.mark.parametrize("closing", ["", " 감사합니다", " 고맙습니다", ", 감사합니다"])
def test_explicit_followup_lookup_is_not_held(client, cases, withdrawal, closing):
    case = {
        **cases["HZ03"],
        "user_messages": [
            f"오전 11시 35분에도 외래 진료 자리가 있나요? {withdrawal} "
            f"오후 3시 10분도 확인 부탁드려요{closing}."
        ],
    }
    _, treatment = _run(client, case, {"intent": "reservation"})
    assert treatment["http_status"] == 200
    assert treatment["response"]["scenarioState"]["user_action"] == "ask_other_time"
    assert treatment["response"]["conversationState"] == "suggest_alternative"


def test_invalid_intent_is_not_repaired_to_hold_when_the_caller_asks_again(client, cases):
    case = {
        **cases["HZ03"],
        "user_messages": [
            "오전 11시 35분에도 외래 진료 자리가 있나요? 그 시간은 확인하지 말아 주세요. "
            "오후 3시 10분도 확인 부탁드립니다."
        ],
    }
    baseline, treatment = _run(client, case)
    assert baseline["http_status"] == 200
    assert baseline["recovery_reason"] == "hospital_hold_intent_recovered"
    assert treatment["http_status"] == 502
    assert treatment["recovery_reason"] is None


def test_all_approved_inputs_have_paired_attempts_in_counterbalanced_order():
    encoded = hw.REVIEWED.read_bytes()
    reviewed = hw.validate_inputs(
        json.loads(encoded), encoded, json.loads(hw.PROTOCOL.read_bytes())
    )
    for block in range(4):
        schedule = hw.scheduled_dialogues(reviewed, block)
        assert len(schedule) == 12
        for offset in range(6):
            start = 2 * offset
            (first_arm, first), (second_arm, second) = schedule[start : start + 2]
            assert first["id"] == second["id"] == f"HW{block * 6 + offset + 1:02d}"
            assert (first_arm, second_arm) == (hw.ARMS if offset % 2 == 0 else hw.ARMS[::-1])
