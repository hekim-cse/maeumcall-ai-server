import pytest

from experiments.release_schema_constraint.reservation_transition_policy import (
    validate_field_evidence,
)


@pytest.mark.parametrize(
    ("operation", "state", "field", "previous", "candidate", "utterance", "expected"),
    [
        (
            "hospital_extraction",
            "asking_time",
            "date",
            "2036-01-12",
            "2036-01-17",
            "진료 날짜를 2036년 1월 17일로 변경해 주세요.",
            None,
        ),
        (
            "hospital_extraction",
            "asking_time",
            "date",
            "2036-01-12",
            "2036-01-17",
            "제출 마감일이 2036년 1월 17일입니다. 진료 기록도 받을 수 있나요?",
            "ungrounded_role",
        ),
        (
            "restaurant_extraction",
            "collecting_reservation_info",
            "user_name",
            "문가현",
            "정한별",
            "식당 예약은 정한별 이름으로 바꿔 주세요.",
            None,
        ),
        (
            "restaurant_extraction",
            "collecting_reservation_info",
            "user_name",
            "문가현",
            "정한별",
            "예약자 이름이 정한별이에요?",
            "unconfirmed",
        ),
        (
            "hair_salon_extraction",
            "collecting_reservation_info",
            "service_type",
            "염색",
            "볼륨 매직",
            "이번 예약은 볼륨 매직으로 바꿔 주세요.",
            None,
        ),
        (
            "hair_salon_extraction",
            "collecting_reservation_info",
            "service_type",
            "염색",
            "볼륨 매직",
            "미용실에 문의할 제품에는 볼륨 매직이라고 쓰여 있어요.",
            "ungrounded_role",
        ),
        (
            "study_room_extraction",
            "collecting_reservation_info",
            "party_size",
            "4명",
            "7명",
            "스터디룸 이용 인원을 일곱 명으로 수정해 주세요.",
            None,
        ),
        (
            "study_room_extraction",
            "collecting_reservation_info",
            "party_size",
            "4명",
            "7명",
            "스터디룸 이용 인원을 일곱 명으로 바꿀 수도 있어서 확인 중입니다.",
            "unconfirmed",
        ),
    ],
)
def test_evidence_controls_single_field_without_mutating_input(
    operation, state, field, previous, candidate, utterance, expected
):
    prior = {field: previous}
    delta = {"user_action": "continue_collecting", field: candidate, "selected_time": None}
    masked, withheld = validate_field_evidence(operation, state, utterance, prior, delta)
    assert withheld == ({field: expected} if expected else {})
    assert masked == ({**delta, "user_action": "unknown", field: None} if expected else delta)
    assert delta[field] == candidate and prior[field] == previous


def test_unconfirmed_date_does_not_withhold_explicit_time_update():
    masked, withheld = validate_field_evidence(
        "hospital_extraction",
        "asking_time",
        "진료 날짜는 2036년 1월 17일로 바꿀 수도 있어요. 진료 시각은 오후 2시로 확정해 주세요.",
        {"date": "2036-01-12", "time": None},
        {"user_action": "continue_collecting", "date": "2036-01-17", "time": "14:00"},
    )
    assert masked == {"user_action": "continue_collecting", "date": None, "time": "14:00"}
    assert withheld == {"date": "unconfirmed"}


def test_native_change_without_confirmed_evidence_does_not_clear_existing_value():
    masked, withheld = validate_field_evidence(
        "restaurant_extraction",
        "confirming_info",
        "일행이 정한별에게 물어보라고 했어요.",
        {"user_name": "문가현"},
        {"user_action": "change_user_name", "user_name": None},
    )
    assert masked == {"user_action": "unknown", "user_name": None}
    assert withheld == {"user_name": "missing_proposal"}


def test_bare_answer_updates_only_unfilled_requested_slot():
    delta = {"user_action": "continue_collecting", "user_name": None, "time": "14:00"}
    masked, withheld = validate_field_evidence(
        "hospital_extraction", "asking_time", "오후 2시요.", {"time": None}, delta
    )
    assert masked == delta
    assert withheld == {}


def test_alternative_time_selection_is_outside_field_mask():
    delta = {"user_action": "select_alternative_time", "selected_time": "14:00"}
    assert validate_field_evidence(
        "hospital_extraction", "suggest_alternative", "두 번째요.", {}, delta
    ) == (delta, {})
