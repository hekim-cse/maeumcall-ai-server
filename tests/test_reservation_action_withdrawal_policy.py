import pytest

from experiments.release_schema_constraint.reservation_action_withdrawal_policy import (
    ACTION_REASON,
    WITHDRAWAL_REASON,
    preserve_withdrawn_reservation_inquiry,
    recover_wrong_reservation_action,
)
from experiments.release_schema_constraint.schema import _FLAT
from services.flow.reservation.hair_salon.llm_structured import (
    _normalize_hair_salon_analysis_result,
)
from services.flow.reservation.hospital.llm_structured import _normalize_hospital_analysis_result
from services.flow.reservation.restaurant.llm_structured import (
    _normalize_restaurant_analysis_result,
)

_STATE = "reservation_unavailable"
_SALON = "hair_salon_extraction"
_HOSPITAL = "hospital_extraction"
_OPTIONS = ["오후 1시 55분", "오후 5시 15분"]


def _from_invalid_salon(utterance, *, existing_service="염색", **values):
    raw = {
        **_FLAT[_SALON].defaults,
        "intent": "reservation",
        "user_action": "continue_collecting",
        **values,
    }
    with pytest.raises(ValueError) as invalid:
        _normalize_hair_salon_analysis_result(
            raw, conversation_state=_STATE, alternative_times=_OPTIONS
        )
    result = recover_wrong_reservation_action(
        _SALON,
        _STATE,
        utterance,
        _OPTIONS,
        raw,
        invalid.value,
        existing={"service_type": existing_service},
    )
    if result is not None:
        _normalize_hair_salon_analysis_result(
            result[0], conversation_state=_STATE, alternative_times=_OPTIONS
        )
    return result


def test_vf06_uses_offered_clock_in_source_instead_of_withdrawn_model_slot():
    candidate, reason = _from_invalid_salon(
        "오후 3시 40분은 조회하지 않으셔도 돼요. 말씀하신 오후 1시 55분으로 염색 예약 부탁드려요.",
        time="오후 1시 55분",
        date="오늘",
        designer="가능한 디자이너",
        service_type="염색",
        selected_time="오후 3시 40분",
    )
    assert reason == ACTION_REASON
    assert candidate["selected_time"] == "오후 1시 55분"
    assert candidate["user_action"] == "select_alternative_time"
    assert candidate["date"] is None and candidate["designer"] is None


def test_vf19_uses_source_inquiry_and_drops_ungrounded_slot():
    candidate, reason = _from_invalid_salon(
        "오후 5시 15분은 메모했어요. 오후 2시 50분에 뿌리 염색을 시작할 수 있는지도 봐 주세요.",
        existing_service="뿌리 염색",
        time="오후 2시 50분",
        service_type="염색",
        selected_time="오후 3시",
    )
    assert reason == ACTION_REASON
    assert candidate["user_action"] == "ask_other_time"
    assert candidate["selected_time"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 3시 40분으로 염색 예약해 주세요.",
        "오후 1시 55분으로 염색은 안 예약해 주세요.",
        "오후 1시 55분으로 예약할 수 있으면 예약해 주세요.",
        "오후 1시 55분보다 30분 뒤로 염색 예약해 주세요.",
        "오후 1시 55분으로 물리치료 예약해 주세요.",
        "토요일 오후 1시 55분으로 염색 예약해 주세요.",
        "다다음 주 월요일 오후 1시 55분으로 염색 예약해 주세요.",
        "오후 3시 40분에 물리치료를 받을 수 있는지 확인해 주세요.",
        "담당은 민지 선생님으로 하고 싶어요. 오후 3시 25분에 염색할 자리가 있나요?",
        "인원을 두 명으로 해도 될까요? 오후 3시 25분에 염색할 자리가 있나요?",
        "오후 1시 55분으로 염색 예약해 주세요. 내일로 바꿔 주세요.",
        "오후 1시 55분으로 염색 예약해 주세요. 오후 3시 40분에 뿌리 염색을 시작할 수 있나요?",
        "친구가 오후 1시 55분으로 염색 예약해 주세요.",
        "오후 1시 55분으로 염색 예약해 주세요. 사실 친구 예약이에요.",
    ],
)
def test_action_repair_does_not_accept_unproven_slot(utterance):
    assert _from_invalid_salon(utterance, selected_time=_OPTIONS[0]) is None


def test_action_repair_keeps_a_distinct_explicit_inquiry_after_withdrawal():
    candidate, reason = _from_invalid_salon(
        "오후 3시 5분 조회는 됐어요. 오후 2시 45분에 뿌리 염색을 시작할 자리가 있는지 확인 부탁드려요.",
        existing_service="뿌리 염색",
    )
    assert reason == ACTION_REASON
    assert candidate["user_action"] == "ask_other_time"


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("오후 1시 55분으로 예약해 주세요.", _OPTIONS[0]),
        ("안내해 주신 오후 1시 55분으로 물리치료 예약해 주세요.", _OPTIONS[0]),
        ("오후 1시 55분으로 뿌리 염색 예약해 주세요.", None),
        ("토요일 오후 1시 55분으로 물리치료 예약해 주세요.", None),
        ("제 진료 시간은 그대로 두고 어머니가 오후 3시 25분에 초진받을 자리가 있나요?", None),
        ("오후 3시 25분에 진료 받으러 올 때 주차할 자리가 있나요?", None),
    ],
)
def test_hospital_acceptance_requires_an_offered_time_and_matching_activity(utterance, expected):
    raw = {
        **_FLAT[_HOSPITAL].defaults,
        "intent": "reservation",
        "user_action": "continue_collecting",
    }
    with pytest.raises(ValueError) as invalid:
        _normalize_hospital_analysis_result(
            raw, conversation_state=_STATE, alternative_times=_OPTIONS
        )
    result = recover_wrong_reservation_action(
        _HOSPITAL, _STATE, utterance, _OPTIONS, raw, invalid.value, existing={}
    )
    if expected is None:
        assert result is None
    else:
        candidate, reason = result
        assert reason == ACTION_REASON
        assert candidate["user_action"] == "select_alternative_time"
        assert candidate["selected_time"] == expected


def _hospital_withdrawal(utterance):
    raw = {**_FLAT[_HOSPITAL].defaults, "intent": _STATE, "user_action": "ask_other_time"}
    result = preserve_withdrawn_reservation_inquiry(_HOSPITAL, _STATE, utterance, _OPTIONS, raw)
    if result is not None:
        _normalize_hospital_analysis_result(
            result[0], conversation_state=_STATE, alternative_times=_OPTIONS
        )
    return result


def test_vf10_preserves_an_explicitly_withdrawn_embedded_inquiry():
    candidate, reason = _hospital_withdrawal(
        "오후 4시 10분에 초진으로 들어갈 자리가 있는지 여쭤보려 했는데요. "
        "그 시간은 더 알아보지 않으셔도 돼요."
    )
    assert reason == WITHDRAWAL_REASON
    assert candidate["user_action"] == "unknown"
    assert candidate["selected_time"] is None


def test_vf14_cancels_pending_off_list_inquiry_without_using_raw_collection_values():
    op = "restaurant_extraction"
    raw = {
        **_FLAT[op].defaults,
        "intent": "reservation",
        "user_action": "continue_collecting",
        "party_size": "2명, 1명",
        "selected_time": "오후 7시 5분",
    }
    candidate, reason = preserve_withdrawn_reservation_inquiry(
        op,
        _STATE,
        "오후 7시 5분에 어른 두 명과 아이 한 명이 들어갈 수 있는지 여쭤봤는데요. "
        "방금 문의한 시각은 따로 조회하지 말아 주세요.",
        ["오후 6시 5분", "오후 8시 40분"],
        raw,
    )
    assert reason == WITHDRAWAL_REASON
    assert candidate["user_action"] == "unknown"
    assert candidate["party_size"] is None and candidate["selected_time"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        "오후 4시 10분에도 진료 자리가 있나요? 오후 3시 10분은 조회하지 말아 주세요.",
        "오후 4시 10분에도 진료 자리가 있나요? 그 시간은 조회하지 말아 주세요. 오후 3시 10분도 가능한가요?",
        "오후 4시 10분에도 진료 자리가 있나요? 택시 예약은 취소할게요.",
        "오후 4시 10분에도 진료 자리가 있나요? 그 시간은 취소할게요.",
        "오후 4시 10분에도 진료 자리가 있나요? 그 시간은 조회하지 말아 주세요. 오후 1시 55분으로 예약해 주세요.",
        "오후 4시 10분에도 진료 자리가 있나요? 예를 들면 그 시간은 조회하지 말아 주세요.",
        '오후 4시 10분에도 진료 자리가 있나요? "그 시간은 조회하지 말아 주세요."',
        "친구가 오후 4시 10분에도 진료 자리가 있는지 문의했어요. 그 시간은 조회하지 말아 주세요.",
        "오후 4시 10분에도 진료 자리가 있나요? 일정이 맞으면 그 시간은 조회하지 말아 주세요.",
        "그 시간은 조회하지 말아 주세요.",
    ],
)
def test_withdrawal_guard_requires_the_same_scoped_inquiry_without_competing_requests(utterance):
    assert _hospital_withdrawal(utterance) is None


def test_same_slot_does_not_approve_a_different_hair_service():
    assert (
        _from_invalid_salon(
            "오후 1시 55분으로 커트 예약해 주세요.",
            existing_service="뿌리 염색",
            service_type="커트",
        )
        is None
    )
    approved, _ = _from_invalid_salon(
        "오후 1시 55분으로 뿌리 염색 예약해 주세요.",
        existing_service="뿌리염색",
    )
    assert approved["selected_time"] == _OPTIONS[0]


@pytest.mark.parametrize(
    ("service", "approved"),
    [("여성 커트", True), ("남성 커트", False), ("커트", False)],
)
def test_hair_action_recovery_requires_the_exact_modified_service(service, approved):
    for statement, action in (
        (f"오후 1시 55분으로 {service} 예약해 주세요.", "select_alternative_time"),
        (f"오후 3시 40분에 {service} 자리가 있나요?", "ask_other_time"),
    ):
        result = _from_invalid_salon(statement, existing_service="여성커트")
        assert (result[0]["user_action"] if result else None) == (action if approved else None)


@pytest.mark.parametrize(
    ("base", "specific", "requested_service"),
    [
        ("커트", "남자 커트", "남자 커트"),
        ("염색", "전체 염색", "전체염색"),
    ],
)
def test_hair_inquiry_keeps_service_modifiers(base, specific, requested_service):
    utterance = f"오후 3시 40분에 {requested_service} 자리가 있나요?"
    assert _from_invalid_salon(utterance, existing_service=base) is None
    result, reason = _from_invalid_salon(utterance, existing_service=specific)
    assert result["user_action"] == "ask_other_time"
    assert reason == ACTION_REASON


def test_offered_choice_ignores_only_service_of_proven_canceled_inquiry():
    candidate, reason = _from_invalid_salon(
        "오후 3시 5분에 뿌리 염색이 되는지 조회는 됐어요. 오후 1시 55분으로 염색 예약해 주세요.",
        existing_service="염색",
    )
    assert reason == ACTION_REASON
    assert candidate["selected_time"] == _OPTIONS[0]
    assert (
        _from_invalid_salon(
            "오후 3시 5분에 뿌리 염색이 되는지 봐 주세요. 오후 1시 55분으로 염색 예약해 주세요.",
            existing_service="염색",
        )
        is None
    )


@pytest.mark.parametrize(("party", "expected"), [("두", None), ("세", _OPTIONS[0])])
def test_same_slot_requires_the_existing_party_size(party, expected):
    operation = "restaurant_extraction"
    raw = {**_FLAT[operation].defaults, "user_action": "continue_collecting"}
    with pytest.raises(ValueError) as invalid:
        _normalize_restaurant_analysis_result(
            raw, conversation_state=_STATE, alternative_times=_OPTIONS
        )
    result = recover_wrong_reservation_action(
        operation,
        _STATE,
        f"오후 1시 55분으로 {party} 자리 예약해 주세요.",
        _OPTIONS,
        raw,
        invalid.value,
        existing={"party_size": "3명"},
    )
    assert (result[0]["selected_time"] if result else None) == expected


@pytest.mark.parametrize(
    ("party", "approved"),
    [
        ("어른 두 명과 아이 한 명", True),
        ("어른두 명과 아이한 명", True),
        ("어른두 명과 아이두 명", False),
        ("성인 2명과 어린이 1명", True),
        ("어른 두 명과 아이 두 명", False),
        ("어른 두 명 아니면 아이 한 명", False),
        ("어른 두 명 또는 아이 한 명", False),
        ("어른 두 명과 아이 한 명 4자리", False),
        ("어른두 명과 아이한 명 아이한 명", False),
        ("어른두 명과 아이한 명 정도", False),
    ],
)
def test_party_components_are_summed_only_for_a_clear_conjunction(party, approved):
    operation = "restaurant_extraction"
    raw = {**_FLAT[operation].defaults, "user_action": "continue_collecting"}
    with pytest.raises(ValueError) as invalid:
        _normalize_restaurant_analysis_result(
            raw, conversation_state=_STATE, alternative_times=_OPTIONS
        )
    for statement, action in (
        (f"오후 3시 40분에 {party}이 함께 앉을 자리가 있나요?", "ask_other_time"),
        (f"오후 1시 55분으로 {party} 예약해 주세요.", "select_alternative_time"),
    ):
        result = recover_wrong_reservation_action(
            operation,
            _STATE,
            statement,
            _OPTIONS,
            raw,
            invalid.value,
            existing={"party_size": "3명"},
        )
        assert (result[0]["user_action"] if result else None) == (action if approved else None)


@pytest.mark.parametrize(
    ("statement", "approved"),
    [
        ("오후 3시 40분에 3명 식사할 자리가 있나요? 저희는 3명이에요.", True),
        ("일행은 총 3명입니다. 오후 3시 40분에 3명 식사할 자리가 있나요?", True),
        ("일행은 총 3명입니다. 저희는 3명이에요. 오후 3시 40분에 식사할 자리가 있나요?", True),
        ("일행은 총 3명입니다. 저희는 4명이에요. 오후 3시 40분에 식사할 자리가 있나요?", False),
        ("일행은 총 3명입니다. 저희는 3명이에요.", False),
        (
            "일행은 총 3명입니다. 저희는 3명이에요. 추가로 3명이 더 와요. 오후 3시 40분에 식사할 자리가 있나요?",
            False,
        ),
        ("일행은 총 3명입니다. 추가로 3명이 더 와요. 오후 3시 40분에 식사할 자리가 있나요?", False),
        ("3명이 더 와요. 오후 3시 40분에 식사할 자리가 있나요?", False),
        ("일행은 총 3명입니다. 저희는 3명이에요. 오후 3시 40분에 3명 식사할 자리가 있나요?", True),
        ("오후 3시 40분에 3명 식사할 자리가 있나요? 추가로 3명이 더 와요.", False),
        ("오후 3시 40분에 3명 식사할 자리가 있나요? 저희는 3명 더 갈게요.", False),
        ("오후 3시 40분에 3명 식사할 자리가 있나요? 친구를 포함하면 4명이에요.", False),
        ("오후 3시 40분에 어른 3명 식사할 자리가 있나요? 아이도 3명이에요.", False),
        ("오후 3시 40분에 3명 또는 3명 정도 식사할 자리가 있나요?", False),
    ],
)
def test_distinct_plain_mentions_can_restate_the_same_party_total(statement, approved):
    operation = "restaurant_extraction"
    raw = {**_FLAT[operation].defaults, "user_action": "continue_collecting"}
    with pytest.raises(ValueError) as invalid:
        _normalize_restaurant_analysis_result(
            raw, conversation_state=_STATE, alternative_times=_OPTIONS
        )
    result = recover_wrong_reservation_action(
        operation,
        _STATE,
        statement,
        _OPTIONS,
        raw,
        invalid.value,
        existing={"party_size": "3명"},
    )
    assert (result[0]["user_action"] if result else None) == (
        "ask_other_time" if approved else None
    )
