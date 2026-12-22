import pytest

from experiments.release_schema_constraint.reservation_inquiry_withdrawal_policy import (
    guard_inquiry_withdrawal,
)
from experiments.release_schema_constraint.schema import _FLAT

_HOSPITAL = "hospital_extraction"
_RESTAURANT = "restaurant_extraction"
_SALON = "hair_salon_extraction"
_STUDY = "study_room_extraction"
_STATE = "reservation_unavailable"
_OPTIONS = ("오전 9시 45분", "오후 2시 5분")
_HZ03 = "그 시간은 더 알아보지 않으셔도 돼요"
_INQUIRY = "오전 11시 35분에도 외래 진료 자리가 있나요?"


@pytest.mark.parametrize(
    ("operation", "utterance"),
    [
        (_HOSPITAL, _HZ03),
        (
            _HOSPITAL,
            f"오전 10시 40분에 진료 자리가 있나요? {_HZ03}. 안내받은 두 시간만 메모할게요.",
        ),
        (
            _HOSPITAL,
            f"{_INQUIRY} 그 시각은 더 알아보지 않으셔도 괜찮아요. 안내받은 두 시간만 적어 둘게요.",
        ),
        (
            _RESTAURANT,
            "오후 7시 25분에도 저희 네 명이 앉을 자리가 있나요? 방금 물어본 시각은 더 알아봐 주지 않으셔도 돼요.",
        ),
        (
            _SALON,
            "오후 2시 55분에도 커트를 받을 수 있을까요? 그 시각에 시술이 되는지는 따로 확인하지 말아 주세요.",
        ),
        (
            _STUDY,
            "오후 1시 40분에 시작할 수 있는 방도 있나요? 그 시각에 방이 있는지는 더 봐주지 않으셔도 괜찮아요.",
        ),
    ],
)
def test_withdrawal_only_replaces_inquiry_action(operation, utterance):
    raw = {**_FLAT[operation].defaults, "user_action": "ask_other_time"}
    assert guard_inquiry_withdrawal(operation, _STATE, utterance, _OPTIONS, raw) == (
        {**raw, "user_action": "unknown"},
        "inquiry_withdrawal_preserved",
    )
    assert raw["user_action"] == "ask_other_time"


@pytest.mark.parametrize(
    ("operation", "utterance"),
    [
        (_HOSPITAL, _INQUIRY),
        (_HOSPITAL, f"{_INQUIRY} 그 시간 조회는 건너뛰고, 오후 3시 10분에 가능한지 알아봐 주세요."),
        (_HOSPITAL, f"{_INQUIRY} {_HZ03}. 오후 3시 10분으로 진료 예약 부탁드려요."),
        (_HOSPITAL, f"{_INQUIRY} 그 시간에 맞춰보려던 택시 예약은 취소했어요."),
        (_HOSPITAL, f"{_INQUIRY} 친구가 ‘그 시간은 더 알아보지 않으셔도 돼요’라고 했어요."),
        (
            _SALON,
            "오후 2시 55분에 커트가 가능한지 확인해 주세요. 친구가 자기 커트 시간 문의는 취소했다네요.",
        ),
        (_STUDY, "오후 1시 40분부터 방을 쓸 수 있나요? 발표 장비 대여는 취소해 둔 상태예요."),
    ],
)
def test_withdrawal_does_not_replace_distinct_actions(operation, utterance):
    raw = {**_FLAT[operation].defaults, "user_action": "ask_other_time"}
    assert guard_inquiry_withdrawal(operation, _STATE, utterance, _OPTIONS, raw) is None


@pytest.mark.parametrize("patch", [{"intent": "bad"}, {"user_action": "select_alternative_time"}])
def test_withdrawal_does_not_repair_invalid_contracts_or_override_selection(patch):
    raw = {**_FLAT[_HOSPITAL].defaults, "user_action": "ask_other_time", **patch}
    assert guard_inquiry_withdrawal(_HOSPITAL, _STATE, _HZ03, _OPTIONS, raw) is None
