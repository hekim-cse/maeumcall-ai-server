from copy import deepcopy

import pytest

from experiments.release_schema_constraint.reservation_time_contract_policy import (
    recover_collection_time_contract,
)
from experiments.release_schema_constraint.schema import _FLAT
from services.flow.reservation.hair_salon.llm_structured import (
    _normalize_hair_salon_analysis_result,
)
from services.flow.reservation.hospital.llm_structured import _normalize_hospital_analysis_result
from services.flow.reservation.restaurant.llm_structured import (
    _normalize_restaurant_analysis_result,
)
from services.flow.reservation.study_room.llm_structured import (
    _normalize_study_room_analysis_result,
)

_SALON = "hair_salon_extraction"
_COLLECTION = "collecting_reservation_info"
_REQUEST = "시술 시각을 오후 5시 35분으로 정정해 주세요."
_VALUE = "오후 5시 35분"
_VALIDATORS = {
    "hospital_extraction": _normalize_hospital_analysis_result,
    "restaurant_extraction": _normalize_restaurant_analysis_result,
    _SALON: _normalize_hair_salon_analysis_result,
    "study_room_extraction": _normalize_study_room_analysis_result,
}


def _delta(operation=_SALON, *, field="time", value=_VALUE, **fields):
    return {
        **_FLAT[operation].defaults,
        "intent": "reservation",
        "user_action": f"change_{field}",
        field: value,
        "selected_time": value,
        **fields,
    }


def _try_recover(operation, utterance, raw, state=_COLLECTION, alternatives=None):
    validator = _VALIDATORS[operation]
    saved = deepcopy(raw)
    with pytest.raises(ValueError) as raised:
        validator(raw, conversation_state=state, alternative_times=alternatives)
    recovered = recover_collection_time_contract(operation, state, utterance, raw, raised.value)
    assert raw == saved
    if recovered:
        delta, reason = recovered
        return validator(delta, conversation_state=state, alternative_times=alternatives), reason
    return None


@pytest.mark.parametrize(
    ("operation", "state", "field", "utterance"),
    [
        (
            "hospital_extraction",
            "asking_user_name",
            "time",
            "셔틀은 오후 4시예요. 진료 시각을 오후 5시 35분으로 정정해 주세요.",
        ),
        (
            "restaurant_extraction",
            _COLLECTION,
            "time",
            "포장 꽃 확인은 오후 3시이고, 식사 예약은 오후 5시 35분으로 바꿔 주세요.",
        ),
        (
            _SALON,
            _COLLECTION,
            "time",
            "펌 받는 시각을 오후 5시 35분으로 수정해 주세요.",
        ),
        (
            "study_room_extraction",
            _COLLECTION,
            "start_time",
            "스터디룸은 오후 5시 35분에 시작하는 걸로 바꿔 주세요.",
        ),
    ],
)
def test_equivalent_duplicate_time_is_recovered_without_touching_other_fields(
    operation, state, field, utterance
):
    raw = _delta(operation, field=field, selected_time="17:35")
    delta, reason = _try_recover(operation, utterance, raw, state)

    assert reason == "collection_time_correction"
    assert delta == {
        **dict.fromkeys(_FLAT[operation].defaults),
        "intent": "reservation",
        "user_action": "continue_collecting",
        field: _VALUE,
    }


@pytest.mark.parametrize("action", ["change_time", "continue_collecting"])
def test_unmentioned_hallucinated_sibling_is_cleared_after_validation(action):
    raw = _delta(user_action=action, date="오늘", designer="가능한 디자이너")
    delta, reason = _try_recover(_SALON, _REQUEST, raw)
    assert reason == "collection_time_correction"
    assert delta["time"] == _VALUE
    assert delta["date"] is delta["designer"] is delta["selected_time"] is None


def test_blank_selected_time_does_not_erase_proven_time():
    delta, reason = _try_recover(_SALON, _REQUEST, _delta(selected_time=" \t"))
    assert reason == "collection_time_correction"
    assert delta["time"] == _VALUE
    assert delta["selected_time"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        "일정이 맞으면, 시술 시각을 오후 5시 35분으로 정정해 주세요. 아직 확인 중이에요.",
        "시술 시각을 오후 5시 35분으로 정정하려면 아직 조율이 필요해요.",
        "오후 5시 35분으로 시술 시각을 바꿀까 고민 중이에요.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요. 잠깐만요, 방금 변경은 취소할게요.",
        "시술 시각을 오후 5시 35분으로 옮겨 주세요. 방금 변경은 취소하고 원래 잡은 시각으로 둘게요.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요. 이건 취소하겠습니다.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요. 아니 됐어요.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요. 아니, 됐어요.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요. 시술 시각 변경을 취소하겠습니다.",
        "시술 시각을 오후 5시 35분으로 정정해 주세요?",
        "메모에는 “시술 시각을 오후 5시 35분으로 정정해 주세요”라고 적었어요.",
    ],
)
def test_uncertain_quoted_or_withdrawn_time_revalidates_as_a_noop(utterance):
    raw = _delta(date="오늘", service_type="커트", designer="가능한 디자이너", user_name="사용자")
    delta, reason = _try_recover(_SALON, utterance, raw)
    assert reason == "collection_time_hold"
    assert delta == {
        **dict.fromkeys(_FLAT[_SALON].defaults),
        "intent": "reservation",
        "user_action": "unknown",
    }


@pytest.mark.parametrize(
    ("raw_overrides", "utterance"),
    [
        ({"selected_time": "17:25"}, _REQUEST),
        ({"time": None}, _REQUEST),
        ({"time": " \t"}, _REQUEST),
        ({"time": "오후 5시쯤"}, _REQUEST),
        ({"user_action": "new_time"}, _REQUEST),
        ({"user_action": "select_alternative_time"}, _REQUEST),
        ({"selected_time": []}, _REQUEST),
        ({"unrecognized_key": "값"}, _REQUEST),
        ({"intent": "cancellation"}, _REQUEST),
        ({}, "시술은 그대로 둘게요. 오후 5시 35분으로 차량 배차를 옮겨 주세요."),
        ({}, "동료의 시술 시각을 오후 5시 35분으로 정정해 주세요."),
        ({}, "아내 예약 시각을 오후 5시 35분으로 변경해 주세요."),
        ({}, "남편의 예약 시각을 오후 5시 35분으로 변경해 주세요."),
        ({}, _REQUEST + " 미용실 예약 시각은 오후 6시 15분으로 변경해 주세요."),
        ({"date": "2038-08-23"}, _REQUEST + " 시술 날짜도 2038년 8월 23일로 바꿔 주세요."),
    ],
)
def test_malformed_unsupported_conflicting_or_grounded_sibling_delta_falls_through(
    raw_overrides, utterance
):
    assert _try_recover(_SALON, utterance, _delta(**raw_overrides)) is None


@pytest.mark.parametrize(
    "utterance",
    [
        _REQUEST + " 차량 예약을 취소하겠습니다.",
        _REQUEST + " 차량 배차 문의도 했어요. 이건 취소하겠습니다.",
        _REQUEST + " 이건 취소하지 마세요.",
        _REQUEST + " 그건 다시 취소하지 마세요.",
        "아내와 상의했고 제 시술 시각을 오후 5시 35분으로 정정해 주세요.",
    ],
)
def test_unrelated_or_negated_withdrawal_does_not_veto_direct_correction(utterance):
    delta, reason = _try_recover(_SALON, utterance, _delta())
    assert reason == "collection_time_correction"
    assert delta["time"] == _VALUE


@pytest.mark.parametrize(
    ("operation", "field", "value", "utterance"),
    [
        (
            _SALON,
            "time",
            "오후 1시 35분",
            "시술 시각을 오후 1시 35분으로 변경해 주세요. 아, 방금 말한 변경 요청은 없던 일로 해요.",
        ),
        (
            "study_room_extraction",
            "start_time",
            "오후 4시 50분",
            "방 시작 시각을 오후 4시 50분으로 변경해 주세요. 방금 변경은 취소하고 원래 잡은 시각으로 둘게요.",
        ),
    ],
)
def test_withdrawal_referring_back_to_change_keeps_old_time(operation, field, value, utterance):
    raw = _delta(operation, field=field, value=value)
    delta, reason = _try_recover(operation, utterance, raw)
    assert reason == "collection_time_hold"
    assert delta["user_action"] == "unknown"
    assert delta[field] is delta["selected_time"] is None


def test_withdrawn_time_can_be_explicitly_requested_again():
    utterance = f"{_REQUEST} 방금 변경은 취소할게요. 시술 시각을 17:35로 바꿔 주세요."
    delta, reason = _try_recover(_SALON, utterance, _delta())
    assert reason == "collection_time_correction"
    assert delta["time"] == _VALUE


def test_repeated_withdrawal_scopes_to_the_latest_request_of_the_same_time():
    utterance = (
        f"{_REQUEST} 방금 변경은 취소할게요. 시술 시각을 17:35로 바꿔 주세요. 그건 다시 취소할게요."
    )
    delta, reason = _try_recover(_SALON, utterance, _delta())
    assert reason == "collection_time_hold"
    assert delta["time"] is delta["selected_time"] is None


@pytest.mark.parametrize(
    "ending",
    [
        "시술 시각을 17:35로 바꿀까 고민 중이에요.",
        "시술 시각을 17:35로 바꿔 주세요. 아니, 됐어요.",
    ],
)
def test_later_uncertain_or_withdrawn_repetition_keeps_old_time(ending):
    utterance = f"{_REQUEST} 방금 변경은 취소할게요. {ending}"
    delta, reason = _try_recover(_SALON, utterance, _delta())
    assert reason == "collection_time_hold"
    assert delta["user_action"] == "unknown"
    assert delta["time"] is delta["selected_time"] is None


def test_distinct_time_after_withdrawal_remains_ambiguous():
    utterance = f"{_REQUEST} 방금 변경은 취소할게요. 시술 시각을 18:40으로 바꿔 주세요."
    assert _try_recover(_SALON, utterance, _delta()) is None
    assert _try_recover(_SALON, utterance, _delta(value="18:40")) is None


def test_native_alternative_selection_and_validation_are_untouched():
    state = "reservation_unavailable"
    valid = _delta(user_action="select_alternative_time", time=None)
    validator = _VALIDATORS[_SALON]
    assert validator(valid, conversation_state=state, alternative_times=[_VALUE]) == valid
    assert _try_recover(_SALON, _REQUEST, valid, state, alternatives=["오후 6시"]) is None
    assert _try_recover(_SALON, _REQUEST, _delta(), state, alternatives=[_VALUE]) is None


def test_requires_exact_native_validation_error():
    assert (
        recover_collection_time_contract(
            _SALON, _COLLECTION, _REQUEST, _delta(), ValueError("unrelated validation failure")
        )
        is None
    )
