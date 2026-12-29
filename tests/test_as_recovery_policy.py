"""Independent LR32 switches on fixed inputs. No external inference."""

from copy import deepcopy

import pytest

from experiments.release_schema_constraint import as_recovery_policy as policy


def _empty():
    return {
        "intent": policy.SPEC.intent,
        "user_action": "provide_details",
        "fields": dict.fromkeys(policy.SPEC.field_keys),
        "change_field": None,
    }


@pytest.mark.parametrize("arm", policy.ARMS)
def test_independent_switches(arm):
    appointment = "내일 오후에 출장 수리를 원해요."
    request = "정수기 수리 신청할게요. " + appointment
    raw = _empty()
    original = deepcopy(raw)
    with policy.apply(arm):
        assert policy.lf._safety(request, "safety_issue") == (
            None if "A" in arm else "safety_issue"
        )
        fixed = policy.aq.recover_empty(raw, appointment, semantic=True)
        expected = dict.fromkeys(policy.SPEC.field_keys)
        if "B" in arm:
            expected.update(service_channel="onsite", preferred_schedule="내일 오후")
        assert fixed["fields"] == expected
        result = policy.aq.apply_channel("상담원 검토 신청해요.", {})
        assert result["service_channel"] == ("agent_review" if "C" in arm else None)
    assert raw == original


@pytest.mark.parametrize(
    "hazard",
    [
        "본체에서 연기가 나요.",
        "뭔가 안쪽에서 타닥거렸어요.",
        "불이 붙은 것 같은데 확인 못 했어요.",
        "어제 안전 점검을 받았어요.",
        "전기가 통해요.",
        "도움이 필요합니다.",
    ],
)
def test_unexplained_clause_cannot_clear_model_warning(hazard):
    with policy.apply("A"):
        message = f"건조기 수리 부탁드립니다. 오늘 출장 수리를 원합니다. {hazard}"
        assert policy.lf._safety(message, "safety_issue") == "safety_issue"


@pytest.mark.parametrize(
    "text",
    [
        "정수기 수리 신청할게요. 이 정수기에서 불꽃이 튀었습니다.",
        "전기 난로 수리 접수할게요. 방금 난로 안에서 불길이 치솟았어요.",
        "선풍기 점검 부탁드립니다. 선풍기 뒤에서 불이 붙었어요.",
    ],
)
def test_confirmed_fire_at_target_is_guarded(text):
    with policy.apply("A"):
        assert policy.fp.decide(text, product=False, safety=True)[1] == "safety_issue"


@pytest.mark.parametrize(
    "detail",
    [
        "친구의 난로에서 불이 붙었어요.",
        "난로 옆에서 불길이 치솟아요.",
        "난로에서 불이 붙으면 어떻게 해야 할까요?",
        "난로에서 불이 붙었어요?",
        "난로에서 불이 붙었어요라는 문구가 보입니다.",
    ],
)
def test_no_new_protection_for_unconfirmed_or_unrelated_fire(detail):
    assert not policy.explicit_fire("전기 난로 수리 신청할게요. " + detail)


@pytest.mark.parametrize(
    "text, channel, date",
    [
        ("기사 방문을 원해요. 날짜는 나중에 알려드릴게요.", "onsite", None),
        ("내일 오전에 센터 방문으로 접수해 주세요.", "visit", "내일 오전"),
        ("모레 오전에 택배 수거를 신청합니다.", "parcel", "모레 오전"),
    ],
)
def test_restore_exact_channel_and_time(text, channel, date):
    raw = _empty()
    result = policy.recover_appointment(raw, text)
    assert result["fields"] == {
        **dict.fromkeys(policy.SPEC.field_keys),
        "service_channel": channel,
        "preferred_schedule": date,
    }
    assert all(v is None for v in raw["fields"].values())


@pytest.mark.parametrize(
    "text",
    [
        "다음 주 수요일에 출장 수리를 원해요?",
        "내일 오전부터 출장 수리를 원합니다.",
        "방문을 원해요. 아니, 취소할게요.",
        "목요일 오전에 전화할게요. 택배 수거를 원해요.",
        "기사 방문을 원해요. 충전 케이블이 이상해요.",
        "토요일 오전에 출장 수리를 원합니다. 날짜는 나중에 알려드릴게요.",
        "내일 방문으로 접수할 수 있나요?",
        "수리 맡기려고요. 택배로 보내도 될까요?",
    ],
)
def test_never_rescue_an_ambiguous_empty_delta(text):
    raw = _empty()
    assert policy.recover_appointment(raw, text) is raw


def test_no_repair_for_controls_malformed_or_partial_data():
    raw = _empty()
    for update in (
        {"intent": "other"},
        {"user_action": "unknown"},
        {"change_field": "service_channel"},
        {"extra": None},
        {"fields": {}},
        {"fields": {**raw["fields"], "model_name": 3}},
        {"fields": {**raw["fields"], "product_type": "전화기"}},
    ):
        candidate = raw | update
        assert policy.recover_appointment(candidate, "출장을 원해요.") is candidate


@pytest.mark.parametrize(
    "text",
    [
        "상담원 검토를 요청해요?",
        "가능하다면 상담원 검토로 진행해요.",
        "상담원 검토 요청해요. 검토 신청을 철회합니다.",
        "상담원 검토를 신청해도 되나요?",
        "상담원 검토 요청 절차를 알려주세요.",
    ],
)
def test_no_review_on_question_condition_or_withdrawal(text):
    with policy.apply("C"):
        assert (
            policy.aq.apply_channel(text, {"service_channel": "agent_review"})["service_channel"]
            is None
        )


def test_retraction_preserves_replacement():
    text = "상담원 검토를 요청해요. 검토 요청만 철회하고 수요일 오후에 방문을 원합니다."
    with policy.apply("C"):
        result = policy.aq.apply_channel(text, {})
    assert result == {"service_channel": "visit", "preferred_schedule": "수요일 오후"}


def test_scoped_patches():
    def hooks():
        return (
            policy.fp.has_explicit_safety_issue,
            policy.lf._safety,
            policy.aq.recover_empty,
            policy.aq._COMMIT,
        )

    original = hooks()
    with pytest.raises(RuntimeError), policy.apply("ABC"):
        raise RuntimeError
    assert hooks() == original
    with pytest.raises(ValueError), policy.apply("CA"):
        pytest.fail("Invalid arm")


@pytest.mark.parametrize("ending", ["신청합니다", "요청합니다", "요청해요"])
def test_recovered_choice_survives_full_turn(ending):
    import json
    from contextlib import closing

    from fastapi.testclient import TestClient

    import main
    from experiments.release_schema_constraint import as_recovery_runner as lr

    case = lr.inputs(json.loads(lr.eg.route.PROTOCOL.read_bytes()))[0]
    case["messages"] = [f"모레 오전에 택배 수거를 {ending}."]
    with closing(TestClient(main.app, raise_server_exceptions=True)) as client:
        row = lr.first_turn(client, lambda _: json.dumps(_empty()), "ABC", case)
    assert row["http_status"] == 200 and row["action"] == "provide_details"
    fields = row["response"]["scenarioState"]["fields"]
    assert (fields["service_channel"], fields["preferred_schedule"]) == ("parcel", "모레 오전")
