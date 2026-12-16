import pytest

from experiments.release_schema_constraint.multiturn_reconfirm import reconfirm_delta
from experiments.release_schema_constraint.selective_fields import _collection_fields


def _delta(operation, state, **updates):
    return {
        **dict.fromkeys(_collection_fields(operation, state)),
        "intent": "reservation",
        "user_action": "continue_collecting" if updates else "unknown",
        "selected_time": None,
        **updates,
    }


@pytest.mark.parametrize(
    ("operation", "state", "utterance", "field", "candidate", "previous", "expected_question"),
    [
        (
            "hospital_extraction",
            "asking_user_name",
            "진료를 신경과로 바꿀까 했는데, 검사 결과를 보고 결정할게요.",
            "department",
            "신경과",
            "피부과",
            "진료과는 어느 과로 확정할까요?",
        ),
        (
            "restaurant_extraction",
            "collecting_reservation_info",
            "식사는 오후 7시로 할 수도 있어요. 일행과 먼저 확인할게요.",
            "time",
            "오후 7시",
            "오후 6시",
            "이번 예약 시각은 몇 시로 확정할까요?",
        ),
        (
            "hair_salon_extraction",
            "collecting_reservation_info",
            "담당을 지유 선생님으로 변경할지는 다음 주에 말씀드릴게요.",
            "designer",
            "지유",
            "준희",
            "담당 선생님은 어느 분으로 확정할까요?",
        ),
        (
            "study_room_extraction",
            "collecting_reservation_info",
            "오후 8시부터 방을 쓸까 생각 중이에요.",
            "start_time",
            "오후 8시",
            "오후 7시",
            "방 이용 시작 시각은 몇 시로 확정할까요?",
        ),
    ],
)
def test_tentative_delta_is_masked_in_all_four_reservation_flows(
    operation, state, utterance, field, candidate, previous, expected_question
):
    original = _delta(operation, state, **{field: candidate})
    prior = {field: previous}
    delta, target, question = reconfirm_delta(operation, state, utterance, prior, original)
    assert delta == {**original, field: None, "user_action": "unknown"}
    assert target == field
    assert question == expected_question
    assert original[field] == candidate and prior[field] == previous


def test_other_clear_update_survives_and_keeps_collection_action():
    operation = "restaurant_extraction"
    state = "collecting_reservation_info"
    original = _delta(operation, state, time="오후 8시", party_size="네 명")
    delta, field, question = reconfirm_delta(
        operation,
        state,
        "식사 인원은 네 명으로 확정해 주세요. 식사는 오후 8시로 할 수도 있어요.",
        {"time": "오후 7시", "party_size": "세 명"},
        original,
    )
    assert delta == {**original, "time": None}
    assert field == "time"
    assert question == "이번 예약 시각은 몇 시로 확정할까요?"


def test_uncertain_source_can_question_even_if_model_did_not_propose_a_delta():
    operation = "hair_salon_extraction"
    state = "collecting_reservation_info"
    original = _delta(operation, state)
    delta, field, question = reconfirm_delta(
        operation,
        state,
        "담당은 명훈 선생님으로 바꿀까 했는데, 일정부터 확인할게요.",
        {"designer": "준희"},
        original,
    )
    assert delta == original
    assert field == "designer"
    assert question == "담당 선생님은 어느 분으로 확정할까요?"


@pytest.mark.parametrize(
    "utterance",
    [
        "식사 시간을 오후 7시로 변경해 주세요.",
        "카페는 오후 3시로 잡을 수도 있어요. 식사 시간은 오후 7시로 변경해 주세요.",
        "식사는 오후 6시로 할 수도 있었어요. 식사 시간은 오후 7시로 확정해 주세요.",
        "영화는 오후 7시에 시작합니다.",
    ],
)
def test_clear_and_unrelated_updates_left_to_the_native_model(utterance):
    operation = "restaurant_extraction"
    state = "collecting_reservation_info"
    original = _delta(operation, state, time="오후 7시")
    assert reconfirm_delta(operation, state, utterance, {"time": "오후 5시"}, original) == (
        original,
        None,
        None,
    )


def test_non_collection_action_is_not_intercepted():
    original = {"user_action": "confirm_reservation_info"}
    assert reconfirm_delta(
        "hospital_extraction",
        "confirming_info",
        "내과로 바꿀까 고민 중이에요.",
        {"department": "신경과"},
        original,
    ) == (original, None, None)
