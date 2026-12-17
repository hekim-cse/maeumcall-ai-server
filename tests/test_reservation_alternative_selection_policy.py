from copy import deepcopy

import pytest

from experiments.release_schema_constraint.reservation_alternative_selection_policy import (
    adapt_alternative_selection,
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

_HOSPITAL = "hospital_extraction"
_RESTAURANT = "restaurant_extraction"
_SALON = "hair_salon_extraction"
_ROOM = "study_room_extraction"
_STATE = "reservation_unavailable"
_VALUE = "오후 5시 35분"
_OTHER = "오후 6시 15분"
_OPTIONS = [_VALUE, _OTHER]
_SELECT = "select_alternative_time"
_ASK = "ask_other_time"
_HOLD = "unknown"
_VALIDATORS = {
    _HOSPITAL: _normalize_hospital_analysis_result,
    _RESTAURANT: _normalize_restaurant_analysis_result,
    _SALON: _normalize_hair_salon_analysis_result,
    _ROOM: _normalize_study_room_analysis_result,
}


def _delta(operation=_SALON, *, action=_SELECT, **fields):
    return {
        **_FLAT[operation].defaults,
        "intent": "reservation",
        "user_action": action,
        "selected_time": _VALUE,
        **fields,
    }


def _adapt(operation, user_message, raw, *, state=_STATE, options=_OPTIONS):
    saved = deepcopy(raw)
    validator = _VALIDATORS[operation]
    try:
        valid = validator(raw, conversation_state=state, alternative_times=options)
    except ValueError as error:
        adapted = adapt_alternative_selection(
            operation, state, user_message, options, raw, error=error
        )
    else:
        adapted = adapt_alternative_selection(operation, state, user_message, options, valid)
    assert raw == saved
    if adapted is None:
        return None
    draft, reason = adapted
    return validator(draft, conversation_state=state, alternative_times=options), reason


@pytest.mark.parametrize(
    ("operation", "extra_fields"),
    [
        (_HOSPITAL, {"intent": _STATE}),
        (_RESTAURANT, {"time": _VALUE, "date": "오늘", "party_size": "1명"}),
        (_SALON, {"time": _VALUE}),
        (_ROOM, {"start_time": _VALUE, "date": "오늘"}),
    ],
)
@pytest.mark.parametrize("action", [_SELECT, "continue_collecting"])
def test_known_alternative_output_errors_are_recovered_as_minimal_deltas(
    operation, extra_fields, action
):
    if operation == _HOSPITAL and action == "continue_collecting":
        extra_fields = {"time": _VALUE}
    raw = _delta(operation, action=action, **extra_fields)
    adapted, reason = _adapt(operation, "안내해 주신 오후 5시 35분으로 할게요.", raw)

    assert reason == "alternative_selection_recovered"
    assert adapted == _delta(operation)


@pytest.mark.parametrize(
    "utterance",
    [
        "17시 35분으로 잡아 주세요.",
        "저녁 다섯 시 삼십오 분 자리를 잡아 주세요.",
        "오후 5시 35분이면 식사할 수 있어서 그 시간으로 할게요.",
    ],
)
def test_canonical_selected_slot_handles_equivalent_clock_notation(utterance):
    repaired, reason = _adapt(_SALON, utterance, _delta(selected_time="17:35"))
    assert repaired == _delta()
    assert reason == "alternative_selection_recovered"


@pytest.mark.parametrize("clock", ["4:35", "오전 4:35"])
def test_morning_colon_clock_selects_the_morning_offer(clock):
    offer = "오전 4시 35분"
    repaired, reason = _adapt(
        _SALON, f"{clock}으로 잡아 주세요.", _delta(selected_time="04:35"), options=[offer]
    )
    assert repaired == _delta(selected_time=offer)
    assert reason == "alternative_selection_recovered"


@pytest.mark.parametrize("clock", ["16:35", "오후 4:35", "오후 16:35"])
def test_afternoon_colon_clock_selects_the_afternoon_offer(clock):
    offer = "오후 4시 35분"
    repaired, reason = _adapt(
        _SALON, f"{clock}으로 잡아 주세요.", _delta(selected_time="16:35"), options=[offer]
    )
    assert repaired == _delta(selected_time=offer)
    assert reason == "alternative_selection_recovered"


@pytest.mark.parametrize(
    ("clock", "offer"),
    [("오후 10:20", "오전 10시 20분"), ("오전 16:35", "오후 4시 35분")],
)
def test_period_is_never_dropped_to_match_an_incompatible_offer(clock, offer):
    repaired, reason = _adapt(
        _SALON, f"{clock}으로 잡아 주세요.", _delta(selected_time=offer), options=[offer]
    )
    assert repaired == _delta(action=_HOLD, selected_time=None)
    assert reason == "alternative_unproven"


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 4시 55분도 가능한지 확인해 주실 수 있나요?",
        "오후 5시 35분은 일행이 못 와요. 오후 4시 55분은 자리가 있나요?",
        "제시한 두 시각 말고 오후 4시 55분쯤에 갈 수 있나요?",
    ],
)
@pytest.mark.parametrize(
    "raw",
    [
        _delta(),
        _delta(selected_time="오후 4시 55분"),
        _delta(action=_HOLD, selected_time=None),
    ],
)
def test_off_list_inquiry_never_selects_an_offered_or_unoffered_time(utterance, raw):
    repaired, reason = _adapt(_SALON, utterance, raw)
    assert repaired == _delta(action=_ASK, selected_time=None)
    assert reason == "alternative_off_list"


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 5시 35분으로 할게요. 잠시만요, 방금 시간 선택은 취소할게요.",
        "오후 5시 35분으로 할게요. 아, 지금 말씀드린 시간 선택만 보류할게요.",
        "오후 5시 35분으로 할게요, 그 시간 선택만 취소하고 다시 확인할게요.",
        "오후 5시 35분으로 해 주세요. 아, 방금 시각 선택만 철회할게요.",
        "오후 5시 35분으로 해 주세요. 잠시만요, 그 시간은 취소할게요.",
        "오후 5시 35분에 방문할게요. 그 시간으로 잡아 주세요. 그건 취소할게요.",
        "오후 5시 35분으로 할게요. 잠깐만요, 아직 확정은 아니에요.",
        "오후 5시 35분으로 할게요. 아니 됐어요.",
        "오후 5시 35분으로 할게요. 아니, 됐어요.",
        "오후 5시 35분으로 할게요. 잠깐만요, 그 시간 선택은 하지 말아 주세요.",
        "오후 5시 35분으로 할게요. 그 시각은 선택하지 말아 주세요.",
    ],
)
@pytest.mark.parametrize(
    "raw", [_delta(), _delta(time=_VALUE), _delta(action=_ASK, selected_time=None)]
)
def test_explicit_withdrawal_overrides_valid_or_repairable_output(utterance, raw):
    repaired, reason = _adapt(_SALON, utterance, raw)
    assert repaired == _delta(action=_HOLD, selected_time=None)
    assert reason == "alternative_withdrawn"


@pytest.mark.parametrize(
    "phrase",
    [
        "꽃다발 주문도 해 놨어요. 그건 취소할게요.",
        "저녁 모임도 조율 중이에요. 아직 확정은 아니에요.",
        "꽃다발 주문 얘기도 했어요. 아니, 됐어요.",
        "아직 확정은 아니에요?",
        "꽃다발 받는 시간도 골랐어요. 그 시간 선택은 하지 말아 주세요.",
    ],
)
def test_unrelated_or_questioned_short_hold_does_not_cancel_earlier_time(phrase):
    utterance = f"오후 5시 35분으로 잡아 주세요. {phrase}"
    repaired, reason = _adapt(_SALON, utterance, _delta(time=_VALUE))
    assert repaired == _delta()
    assert reason == "alternative_selection_recovered"


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 5시 35분으로 할게요? 아직 모르겠어요.",
        "오후 5시 35분으로는 안 할게요.",
        "엄마의 예약을 오후 5시 35분으로 잡아 주세요.",
        "5시 35분에 방문할게요.",
        "오후 5시 35분이나 오후 6시 15분으로 할게요.",
        "일정이 맞으면, 오후 5시 35분으로 할게요.",
        "메모에 “오후 5시 35분으로 잡아 주세요.”라고 썼어요.",
        "오후 5시 35분쯤으로 하겠습니다.",
        "오후 6시 15분으로 할게요.",
    ],
)
def test_native_valid_slot_is_withheld_without_matching_unique_commitment(utterance):
    repaired, reason = _adapt(_SALON, utterance, _delta())
    assert repaired == _delta(action=_HOLD, selected_time=None)
    assert reason == "alternative_unproven"


@pytest.mark.parametrize(
    "raw",
    [
        _delta(time=_OTHER),
        _delta(date=[]),
        _delta(redundant_key="값"),
        _delta(action="arbitrary_action"),
        _delta(intent="not_a_reservation_intent"),
        _delta(time=_VALUE, selected_time=None),
        _delta(time=_VALUE, selected_time=" \t"),
    ],
)
def test_incompatible_or_unknown_model_fields_use_original_failure_path(raw):
    assert _adapt(_SALON, "오후 5시 35분으로 할게요.", raw) is None


def test_later_explicit_reselection_after_withdrawal_has_unique_evidence():
    raw = _delta(time=_OTHER, selected_time=_OTHER)
    utterance = (
        "오후 5시 35분으로 잡아 주세요. 방금 입실 시간 선택은 취소할게요. "
        "다시 보니 오후 6시 15분으로 해야겠어요. 오후 6시 15분으로 잡아 주세요."
    )
    repaired, reason = _adapt(_SALON, utterance, raw)
    assert repaired == _delta(selected_time=_OTHER)
    assert reason == "alternative_selection_recovered"


def test_opposite_half_day_is_not_a_match():
    raw = _delta(time="오전 5시 35분", selected_time="오전 5시 35분")
    assert _adapt(_SALON, "오후 5시 35분으로 할게요.", raw) is None


def test_duplicate_equivalent_offer_is_not_unique():
    repaired, reason = _adapt(
        _SALON,
        "17시 35분으로 할게요.",
        _delta(),
        options=[_VALUE, "17:35"],
    )
    assert repaired == _delta(action=_HOLD, selected_time=None)
    assert reason == "alternative_unproven"


def test_collection_state_never_uses_alternative_repair():
    assert (
        _adapt(
            _SALON,
            "오후 5시 35분으로 할게요.",
            _delta(),
            state="collecting_reservation_info",
        )
        is None
    )
