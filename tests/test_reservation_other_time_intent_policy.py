from copy import deepcopy

import pytest

from experiments.release_schema_constraint.reservation_other_time_intent_policy import (
    recover_other_time_intent,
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

_STATE = "reservation_unavailable"
_OPTIONS = ("오전 9시 25분", "오후 1시 45분")
_HOSPITAL = "hospital_extraction"
_QUESTION = "오전 11시 55분에도 진료를 받을 수 있나요?"
_HOSPITAL_ERROR = ValueError("intent must be reservation or null")
_VALIDATORS = {
    _HOSPITAL: _normalize_hospital_analysis_result,
    "restaurant_extraction": _normalize_restaurant_analysis_result,
    "hair_salon_extraction": _normalize_hair_salon_analysis_result,
    "study_room_extraction": _normalize_study_room_analysis_result,
}


def _raw(operation=_HOSPITAL, state=_STATE, **changes):
    return {
        **_FLAT[operation].defaults,
        "intent": state,
        "user_action": "ask_other_time",
        **changes,
    }


@pytest.mark.parametrize(
    ("operation", "state", "utterance"),
    [
        (_HOSPITAL, _STATE, _QUESTION),
        (_HOSPITAL, _STATE, "오전 11시 55분에도 진료를 아직 받을 수 있나요?"),
        (_HOSPITAL, _STATE, "그 두 시간 말고 오전 10시 35분쯤에도 진료 가능한지 봐주실 수 있나요?"),
        (_HOSPITAL, _STATE, "오후 4시 35분은 이동이 어려워요. 오후 3시 10분도 가능할까요?"),
        (_HOSPITAL, "suggest_alternative", "오후 2시 10분에 진료 가능한지 확인해 주세요."),
        (
            "restaurant_extraction",
            _STATE,
            "오후 6시 45분에도 세 명이 앉을 자리가 있는지 봐주실래요?",
        ),
        ("restaurant_extraction", _STATE, "오후 6시 45분에도 아직도 자리가 있나요?"),
        ("restaurant_extraction", _STATE, "오후 6시 45분에도 자리가 여전히 있나요?"),
        (
            "hair_salon_extraction",
            _STATE,
            "오후 3시 15분에도 다운펌을 받을 수 있는지 확인해 주실 수 있나요?",
        ),
        ("study_room_extraction", _STATE, "오후 3시 20분부터 쓸 수 있는지 확인해 주세요."),
    ],
)
def test_proven_inquiry_changes_only_intent_and_passes_native_validation(
    operation, state, utterance
):
    raw = _raw(operation, state, selected_time="  ")
    original = deepcopy(raw)
    validator = _VALIDATORS[operation]
    with pytest.raises(ValueError) as failure:
        validator(raw, conversation_state=state, alternative_times=_OPTIONS)
    repaired, reason = recover_other_time_intent(
        operation, state, utterance, _OPTIONS, raw, failure.value
    )
    assert repaired == {**original, "intent": "reservation"}
    assert raw == original
    assert reason == "other_time_intent_recovered"
    result = validator(repaired, conversation_state=state, alternative_times=_OPTIONS)
    assert result["user_action"] == "ask_other_time"
    assert result["selected_time"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        "오전 11시 55분은 셔틀이 도착하는 시각이에요.",
        "오전 11시 55분에는 셔틀이 있나요?",
        "회의 시각 오전 11시 55분도 가능할까요?",
        "예를 들어 오전 11시 55분에도 진료를 받을 수 있나요?",
        "예시로, 오전 11시 55분에도 진료를 받을 수 있나요?",
        "오전 11시 55분에도 진료를 받을 수 있나요? 방금 질문은 예시로 말씀드렸어요.",
        "오전 11시 55분도 가능한가요? 방금 말씀드린 시간 문의는 그냥 예시였어요.",
        "오전 11시 55분도 진료가 가능하다고 들었어요.",
        "친구가 오전 11시 55분에 진료 가능한지 물어봤대요.",
        "아내 예약은 오전 11시 55분에도 가능한가요?",
        "다른 팀 공지에 '오전 11시 55분에 진료 가능한가요?'라고 적혀 있어요.",
        "오전 9시 25분도 가능한 시간 맞나요?",
        "오전 11시 55분으로 예약할게요.",
        "오전 11시 55분에 진료 가능한지는 확인하지 않으셔도 돼요.",
        "오전 11시 55분에 진료 가능한지는 확인하지 마세요.",
        "일정이 맞으면, 오전 11시 55분에도 진료를 받을 수 있나요?",
        "오전인지 오후인지 모르겠는데 11시 55분에도 가능한가요?",
        "오전 11시 55분이나 오후 3시 10분도 가능할까요?",
        "오전 11시 55분도 가능할까요? 오후 3시 10분도 가능한가요?",
        "오전 11시 55분도 가능할까요? 오후 1시 45분으로 예약할게요.",
        "오전 11시 55분도 가능할까요? 그 시간으로 잡아 주세요.",
        "오전 11시 55분도 가능할까요? 잠시만요, 방금 다른 시각 문의는 취소할게요.",
        "오전 11시 55분도 가능할까요? 방금 여쭤본 시각은 확인하지 말아 주세요.",
        "오전 11시 55분도 가능할까요? 지금 물어본 시작 시각은 확인을 보류해 주세요.",
        "오전 11시 55분도 가능할까요? 아니, 됐어요.",
        "오전 11시 55분도 가능할까요? 방금 '오전 11시 55분' 문의는 취소할게요.",
        "오전 11시 55분도 가능할까요? 방금 “오전 11시 55분?” 문의는 취소할게요.",
        "제 예약 말고 친구 예약인데, 오전 11시 55분에도 가능한가요?",
        "제 예약 말고 친구 예약이에요. 오전 11시 55분에도 가능한가요?",
        "제 예약 말고, 오전 11시 55분에도 가능한가요?",
        "남편의 예약인데, 오전 11시 55분에도 가능한가요?",
        "친구 예약 건이에요. 제 예약 말고 오전 11시 55분에도 가능한가요?",
        "오전 11시 55분에도 진료 가능한가요? 방금 문의는 친구 예약 건이에요.",
        "오전 11시 55분에도 진료 가능한가요? 제 예약 말고 친구 예약을 말씀드린 거예요.",
        "오전 11시 55분에도 진료 가능한가요? 더 확인해 주실 필요 없어요.",
        "오전 11시 55분에도 진료 가능한가요? 잠깐만요, 더 조회해 주실 필요는 없습니다.",
        "오전 11시 55분에도 진료 가능한가요? 방금 시간 문의는 더 확인해 주실 필요 없어요.",
        "오전 11시 55분에도 진료 가능한가요? 취소해요.",
        "오전 11시 55분에도 진료 가능한가요? 취소합니다.",
        "오전 11시 55분에도 진료 가능한가요? 보류해요.",
        "친구 예약은 아직 미정인데, 제 예약은 일정이 맞으면 오전 11시 55분에도 가능한가요?",
        "친구 예약인데요. 제 예약이랑은 상관없고, 오전 11시 55분에도 진료 가능한가요?",
        "오전 11시 55분에도 진료 가능한가요? 그 시간은 됐어요.",
        "아직 일정이 정해지지 않았는데, 오전 11시 55분에도 진료 가능한가요?",
        "제 예약에 관한 문의는 아니에요. 오전 11시 55분에도 진료 가능한가요?",
        "오전 11시 55분에도 진료 가능한가요? 저희 예약과 별개인 질문이에요.",
        "오전 11시 55분에도 진료 가능한가요? 방금 문의는, 제 예약과는 관련 없는 얘기예요.",
    ],
)
def test_unproven_or_withdrawn_inquiry_does_not_repair_malformed_intent(utterance):
    assert (
        recover_other_time_intent(_HOSPITAL, _STATE, utterance, _OPTIONS, _raw(), _HOSPITAL_ERROR)
        is None
    )


@pytest.mark.parametrize(
    "utterance",
    [
        "오전 11시 55분에도 진료를 받을 수 있나요? “‘방금 문의는 취소할게요.’가 예시 문장이에요.”",
        "오전 11시 55분에도 진료를 받을 수 있나요? 친구는 '방금 문의는 취소할게요'라고 했어요.",
        "그건 친구 예약이에요. 제 예약은 오전 11시 55분에도 가능한가요?",
        "남편의 예약 얘기는 나중에 하고, 제 진료는 오전 11시 55분에도 가능한가요?",
        "오전 11시 55분에도 진료 가능한가요? 친구 예약은 오후 3시에 잡혀 있어요.",
        "오전 11시 55분에도 진료 가능한가요? 친구 예약은 오후 3시라고 말씀드린 거예요.",
        "오전 11시 55분에도 진료 가능한가요? 셔틀 시각은 더 확인해 주실 필요 없어요.",
        "오전 11시 55분에도 진료 가능한가요? 셔틀 시각은 알겠어요. 더 확인해 주실 필요 없어요.",
        "오전 11시 55분에도 진료 가능한가요? 셔틀 문의가 있었어요. 취소합니다.",
        "오전 11시 55분에도 진료 가능한가요? 보류해요?",
        "친구 예약은 아직 미정인데요. 제 예약은 오전 11시 55분에도 가능한가요?",
        "‘엄마 예약’은 나중에 확인할게요. 제 예약은 오전 11시 55분에도 가능한가요?",
        "친구 예약은 아직 미정인데, 제 예약은 오전 11시 55분에도 가능한가요?",
        "오전 11시 55분에도 진료 가능한가요? 셔틀 예약을 취소할게요.",
        "오전 11시 55분에도 진료 가능한가요? 그건 취소해요?",
        "오전 11시 55분에도 진료 가능한가요? 그건 취소 안 해요.",
        "오전 11시 55분에도 진료 가능한가요? 친구 일정이 맞으면요.",
        "오전 11시 55분에도 진료 가능한가요? 셔틀은 알아서 알아볼게요. 시간 되면요.",
        "오전 11시 55분에도 진료 가능한가요? 그 시간은 됐어요?",
        "오전 11시 55분에도 진료 가능한가요? 친구 일정이 맞으면 전화할게요.",
        "오전 11시 55분에도 진료 가능한가요? 제 예약과는 관계없는 얘기도 나중에 드릴게요.",
    ],
)
def test_unrelated_quotation_or_explicit_return_to_own_booking_preserves_proof(utterance):
    repaired, reason = recover_other_time_intent(
        _HOSPITAL, _STATE, utterance, _OPTIONS, _raw(), _HOSPITAL_ERROR
    )
    assert repaired == _raw(intent="reservation")
    assert reason == "other_time_intent_recovered"


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 6시 45분에도 자리가 있나요? 방금 '오후 6시 45분' 문의는 취소할게요.",
        "제 예약 말고 친구 예약인데, 오후 6시 45분에도 자리가 있나요?",
        "'엄마 예약' 오후 6시 45분에도 자리가 있나요?",
        "친구 예약은 아직 미정인데요. 오후 6시 45분에도 자리가 있나요?",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 친구 예약 건이에요.",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 더 확인해 주실 필요 없어요.",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 취소합니다.",
        "'엄마 예약 건' 오후 6시 45분에도 자리가 있나요?",
        "‘동료의 예약을 확인해 달라는 요청’인데요, 오후 6시 45분에도 자리가 있나요?",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 사실, 친구 예약 건이에요.",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 정확히는, 더 확인해 주실 필요 없어요.",
        "오후 6시 45분에도 자리가 있나요? 방금 문의는, 사실, 취소할게요.",
        "오후 6시 45분에도 자리가 있나요? 그건 취소해요.",
        "오후 6시 45분에도 자리가 있나요? 그 시각은 보류합니다.",
        "오후 6시 45분에도 자리가 있나요, 일정이 맞으면요.",
        "오후 6시 45분에도 자리가 있나요, 일정이 맞으면요?",
        "오후 6시 45분에도 자리가 있나요? 일정이 맞으면요.",
        "오후 6시 45분에도 자리가 있나요? 사실, 제 시간이 되면요.",
        "오후 6시 45분에도 자리가 있나요, 일정이 맞으시면요.",
        "오후 6시 45분에도 자리가 있나요, 일정이 맞으면 확인해 주세요.",
        "오후 6시 45분에도 자리가 있나요? 시간이 되시면 조회해 주실래요?",
        "오후 6시 45분에도 자리가 있나요? 제 예약과는 관계없는 문의예요.",
    ],
)
def test_review_regressions_for_restaurant_inquiry(utterance):
    operation = "restaurant_extraction"
    options = ("오후 6시 20분", "오후 7시 50분")
    assert (
        recover_other_time_intent(
            operation,
            _STATE,
            utterance,
            options,
            _raw(operation),
            ValueError("intent must be reservation"),
        )
        is None
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"intent": "time_inquiry"},
        {"intent": "suggest_alternative"},
        {"user_action": "select_alternative_time"},
        {"user_action": "ask_unknown_time"},
        {"selected_time": "오전 9시 25분"},
        {"time": "오전 11시 55분"},
        {"date": "오늘"},
        {"user_name": []},
        {"unexpected": None},
    ],
)
def test_exact_shape_and_intent_only_error_are_required(changes):
    assert (
        recover_other_time_intent(
            _HOSPITAL, _STATE, _QUESTION, _OPTIONS, _raw(**changes), _HOSPITAL_ERROR
        )
        is None
    )


@pytest.mark.parametrize(
    ("operation", "state", "options", "error"),
    [
        (_HOSPITAL, "asking_time", _OPTIONS, _HOSPITAL_ERROR),
        ("restaurant_extraction", "suggest_alternative", _OPTIONS, _HOSPITAL_ERROR),
        (_HOSPITAL, _STATE, (), _HOSPITAL_ERROR),
        (_HOSPITAL, _STATE, ["오전 9시 25분", "09:25"], _HOSPITAL_ERROR),
        (_HOSPITAL, _STATE, _OPTIONS, ValueError("invalid response keys")),
        (_HOSPITAL, _STATE, _OPTIONS, TypeError("intent must be reservation or null")),
    ],
)
def test_repair_does_not_relax_other_state_list_or_field_contracts(
    operation, state, options, error
):
    assert (
        recover_other_time_intent(
            operation, state, _QUESTION, options, _raw(operation, state), error
        )
        is None
    )
