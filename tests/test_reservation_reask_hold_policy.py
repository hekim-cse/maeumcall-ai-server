from copy import deepcopy

import pytest

from experiments.release_schema_constraint.reservation_reask_hold_policy import guard_reask_hold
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
_HOSPITAL = "hospital_extraction"
_RESTAURANT = "restaurant_extraction"
_SALON = "hair_salon_extraction"
_STUDY = "study_room_extraction"
_RESTAURANT_OPTIONS = ("오후 6시 20분", "오후 7시 50분")
_STUDY_OPTIONS = ("오후 1시 30분", "오후 5시 40분")
_ACTIVE = "오후 6시 45분에도 저희 자리 있나요?"
_READBACK = "오후 6시 20분이 처음 말씀하신 후보 시간 맞나요?"
_VALIDATORS = {
    _HOSPITAL: _normalize_hospital_analysis_result,
    _RESTAURANT: _normalize_restaurant_analysis_result,
    _SALON: _normalize_hair_salon_analysis_result,
    _STUDY: _normalize_study_room_analysis_result,
}


def _raw(operation=_RESTAURANT, **fields):
    return {**_FLAT[operation].defaults, "user_action": "ask_other_time", **fields}


@pytest.mark.parametrize(
    ("operation", "options", "utterance", "reason"),
    [
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 45분 자리도 있나요? 아, 방금 여쭤본 시각은 확인하지 말아 주세요.",
            "withdrawal",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분은 세 명 모두 같은 테이블에 앉는 건가요? "
            "시간은 일행에게 물어보고 결정할게요.",
            "offered_check",
        ),
        (
            _STUDY,
            _STUDY_OPTIONS,
            "다른 팀 공지에 오후 2시 5분에 방을 쓸 수 있냐는 질문이 있었어요. "
            "저희 시작 시각은 아직 미정이에요.",
            "third_party",
        ),
        (
            _STUDY,
            _STUDY_OPTIONS,
            "오후 2시 5분에 입실 가능한 방이 있나요? 아, 지금 물어본 시작 시각은 "
            "확인을 보류해 주세요.",
            "withdrawal",
        ),
        (
            _STUDY,
            _STUDY_OPTIONS,
            "오후 5시 40분은 방 사용이 끝나는 시간인가요? 선택은 팀에 확인하고 할게요.",
            "offered_check",
        ),
        (
            _HOSPITAL,
            ("오전 10시 25분", "오전 11시 50분"),
            "오전 10시 25분과 오전 11시 50분, 이 두 가지가 맞나요?",
            "offered_check",
        ),
        (
            _SALON,
            ("오후 2시 10분", "오후 5시 45분"),
            "친구가 자기 염색 예약에서 오후 4시 5분도 되는지 문의하고 있대요.",
            "third_party",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            f"{_ACTIVE} 방금 질문은 없던 걸로 해 주세요.",
            "withdrawal",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            f"{_ACTIVE} 그 시간은 조회하지 않으셔도 됩니다.",
            "withdrawal",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "두 번째로 제안해 주신 시간만 다시 알려 주세요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            f"{_READBACK} 친구가 자기 예약에서 30분 늦게 가능한지 문의하고 있대요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 처음 말씀하신 후보 시간 맞나요, 친구가 자기 예약에서 "
            "오후 8시 10분보다 30분 늦게 가능한지 문의하고 있대요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분보다 늦은 오후 7시 50분도 후보 목록에 있나요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 45분보다 늦은 오후 7시 50분도 후보 목록에 있나요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 7시 50분은 오후 6시 20분보다 늦은데 후보 목록에 있나요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 후보 목록에 있는지 다시 알려 주세요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분도 대안 목록 안에 포함돼 있는지 확인해 주세요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 선택지에 들어 있었나요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분도 대안 목록 안에 포함되어 있는지 확인해 주세요.",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 후보 목록에 포함되었어요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 후보 목록에 포함됐어요?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 후보 목록에 포함됐어?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            "오후 6시 20분이 후보 목록에 포함되었어?",
            "offered_check",
        ),
        (
            _RESTAURANT,
            _RESTAURANT_OPTIONS,
            f"{_READBACK} 그걸로 확인할게요.",
            "offered_check",
        ),
    ],
)
def test_recognized_hold_changes_only_action_and_validates(operation, options, utterance, reason):
    validator = _VALIDATORS[operation]
    native = validator(_raw(operation), conversation_state=_STATE, alternative_times=options)
    original = deepcopy(native)
    draft, classification = guard_reask_hold(operation, _STATE, utterance, options, native)
    assert classification == f"reask_hold_{reason}"
    assert draft == {**original, "user_action": "unknown"}
    assert native == original
    validated = validator(draft, conversation_state=_STATE, alternative_times=options)
    assert validated["user_action"] == "unknown"
    assert validated["selected_time"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        _ACTIVE,
        f"{_READBACK} {_ACTIVE}",
        f"{_ACTIVE} {_READBACK}",
        f"{_READBACK} 그보다 30분 늦게도 자리가 있나요?",
        f"{_READBACK} 더 늦게도 자리가 있는지 확인해 주세요.",
        "오후 6시 20분은 도착 시각인가요 그리고 더 늦게도 자리가 있나요?",
        "오후 6시 20분이 후보 목록에 있는지 그리고 더 늦게도 자리가 있는지 알려 주세요.",
        "오후 6시 20분이 후보 목록에 있는지 다시 알려 주세요. 그보다 30분 늦게도 자리가 있나요?",
        "오후 6시 45분이 후보 목록에 있는지 다시 알려 주세요.",
        "오후 6시 20분보다 30분 늦은 시간도 후보 목록에 있나요?",
        "오후 6시 20분에서 30분 후인 시간도 후보 목록에 있나요?",
        "오후 6시 20분에서 30분 전인 시간도 후보 목록에 있나요?",
        "오후 6시 20분보다 늦은 오후 8시 10분도 후보 목록에 있나요?",
        "오후 6시 20분보다 늦은 오후 7시 50분을 제외한 시간도 후보 목록에 있나요?",
        "오후 7시 50분 말고 후보 목록에 있나요?",
        "오후 6시 20분보다 30분 빠른 시간도, 후보 목록에 포함됐나요?",
        f"{_READBACK} 30분 뒤 시간도 후보 목록에 있나요?",
        f"{_READBACK} 그걸로 할게요.",
        f"{_READBACK} 그 시간으로 진행할게요.",
        f"{_ACTIVE} 그 시간은 됐어요. 오후 8시 10분에도 자리가 있나요?",
        f"{_ACTIVE} 오후 8시 10분에도 자리가 있나요? 그 시간 문의는 취소할게요.",
        f"{_ACTIVE} 그 시간 문의는 취소할까요?",
        f"{_ACTIVE} 그 시간 문의는 취소하지 말아 주세요.",
        f"{_ACTIVE} 케이크 픽업은 취소할게요.",
        f"{_READBACK} 그 시간 말고 가능한 자리도 알려 주세요.",
        f"{_READBACK} 그 시각으로 잡아 주세요.",
        f"{_READBACK} 오후 7시 50분으로 부탁드립니다.",
        f"{_READBACK} 예약 날짜는 다른 날로 바꿔 주세요.",
        f"{_READBACK} 친구가 동행하는데 오후 6시 45분에도 자리 있나요?",
        f"앞에 계신 손님이 오후 7시 10분 자리 문의를 하셨더라고요. {_ACTIVE}",
        f"{_ACTIVE} 친구가 자기 예약에서 오후 8시 10분도 되는지 문의하고 있대요.",
        f'{_ACTIVE} 친구는 "방금 질문은 취소할게요"라고 말했어요.',
        f'"{_READBACK}"라는 문장을 메모했어요.',
        "오후 6시 45분이 제가 받아 적은 후보 시각이었죠?",
        "오후 6시 20분과 오후 6시 45분, 이 두 가지가 맞나요?",
        "잘 모르겠어요.",
    ],
)
def test_competing_or_unproven_intent_preserves_native_transition(utterance):
    assert guard_reask_hold(_RESTAURANT, _STATE, utterance, _RESTAURANT_OPTIONS, _raw()) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"user_action": "unknown"},
        {"user_action": "select_alternative_time", "selected_time": "오후 6시 20분"},
        {"user_action": "change_date"},
        {"intent": _STATE},
        {"intent": None},
        {"selected_time": "오후 6시 20분"},
        {"selected_time": ""},
        {"time": "  "},
        {"party_size": 3},
        {"extra": None},
    ],
)
def test_guard_never_repairs_unsupported_action_intent_or_field_delta(fields):
    assert (
        guard_reask_hold(_RESTAURANT, _STATE, _READBACK, _RESTAURANT_OPTIONS, _raw(**fields))
        is None
    )


@pytest.mark.parametrize("options", [(), ("6시",), ("오후 6시 20분", "18:20"), "오후 6시 20분"])
def test_guard_requires_unambiguous_server_options(options):
    assert guard_reask_hold(_RESTAURANT, _STATE, _READBACK, options, _raw()) is None


def test_guard_only_applies_in_unavailable_state():
    assert (
        guard_reask_hold(
            _RESTAURANT, "reservation_available", _READBACK, _RESTAURANT_OPTIONS, _raw()
        )
        is None
    )
