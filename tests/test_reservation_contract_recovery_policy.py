from functools import partial

import pytest

from experiments.release_schema_constraint.reservation_contract_recovery_policy import (
    recover_contract_delta,
    select_grounded_spans,
)
from services.flow.reservation.hospital.llm_structured import (
    DEFAULT_HOSPITAL_STRUCTURED_RESULT,
    _normalize_hospital_analysis_result,
)

_HOSPITAL = "hospital_extraction"
_COLLECTING = "asking_time"
_VALIDATE = partial(
    _normalize_hospital_analysis_result, conversation_state=_COLLECTING, alternative_times=None
)


def _recover(utterance, raw):
    with pytest.raises(ValueError) as exc:
        _VALIDATE(raw)
    return recover_contract_delta(_HOSPITAL, _COLLECTING, utterance, raw, exc.value)


@pytest.mark.parametrize("sibling", [None, "오전 8시"])
def test_recover_grounded_correction_and_discard_only_unrelated_sibling(sibling):
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "intent": "reservation",
        "user_action": "change_user_name",
        "user_name": "황서현",
        "time": sibling,
    }
    repaired, reason = _recover(
        "약국은 오전 8시에 문을 열어요. 진료 예약자 이름을 황서현으로 정정해 주세요.", raw
    )
    assert reason == ("sibling_values" if sibling else "unsupported_correction")
    assert _VALIDATE(repaired) == {**raw, "user_action": "continue_collecting", "time": None}
    assert raw["time"] == sibling


@pytest.mark.parametrize(
    "utterance",
    [
        "예약자 이름을 황서현으로 바꿀 수도 있어요.",
        "보호자 이름은 황서현입니다.",
        "예약자 이름을 황서현으로 정정해 주세요. 진료 시각도 오전 8시로 바꿔 주세요.",
    ],
)
def test_never_recovers_tentative_other_role_or_second_explicit_change(utterance):
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "user_action": "change_user_name",
        "user_name": "황서현",
        "time": "오전 8시",
    }
    assert _recover(utterance, raw) is None


def test_unknown_with_value_preserves_state_but_explicit_change_keeps_native_retry():
    raw = {**DEFAULT_HOSPITAL_STRUCTURED_RESULT, "user_name": "황서현"}
    repaired, reason = _recover("예약자를 황서현으로 바꿀 수도 있어요.", raw)
    assert reason == "unknown_with_values"
    assert _VALIDATE(repaired) == DEFAULT_HOSPITAL_STRUCTURED_RESULT
    assert _recover("예약자 이름을 황서현으로 정정해 주세요.", raw) is None


def test_unrecognized_runtime_failure_wrong_type_and_wrong_key_stay_errors():
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "user_action": "change_user_name",
        "user_name": "황서현",
    }
    message = "진료 예약자 이름을 황서현으로 정정해 주세요."
    assert recover_contract_delta(_HOSPITAL, _COLLECTING, message, raw, ValueError("bug")) is None
    assert recover_contract_delta(_HOSPITAL, _COLLECTING, message, raw, RuntimeError("bug")) is None
    assert _recover(message, {**raw, "time": 8}) is None
    assert _recover(message, {**raw, "extra": None}) is None


def test_confirmation_state_is_outside_recovery_scope():
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "user_action": "change_user_name",
        "user_name": "황서현",
        "time": "오전 8시",
    }
    with pytest.raises(ValueError) as exc:
        _normalize_hospital_analysis_result(
            raw, conversation_state="confirming_info", alternative_times=None
        )
    assert (
        recover_contract_delta(
            _HOSPITAL, "confirming_info", "예약자 이름을 황서현으로 바꿔 주세요.", raw, exc.value
        )
        is None
    )


@pytest.mark.parametrize(
    ("operation", "field", "proposal", "utterance", "selected"),
    [
        (
            _HOSPITAL,
            "user_name",
            "서현",
            "예약자는 황서현입니다. 이 이름으로 정정해 주세요.",
            "황서현",
        ),
        (
            _HOSPITAL,
            "user_name",
            "황서현",
            "보호자 이름은 황서현이고, 예약은 서현이라는 이름으로 넣어 주세요.",
            "서현",
        ),
        (
            "restaurant_extraction",
            "time",
            "17:00",
            "식사 시간을 오후 5시 20분으로 바꿔 주세요.",
            "오후 5시 20분",
        ),
        (
            "restaurant_extraction",
            "time",
            "17:20",
            "선물 수령은 오후 5시 20분이에요. 식사 시각은 오후 5시로 변경해 주세요.",
            "오후 5시",
        ),
        (
            "hair_salon_extraction",
            "service_type",
            "웨이브 펌",
            "이번에는 어깨 길이 웨이브 펌으로 시술을 바꿔 주세요.",
            "어깨 길이 웨이브 펌",
        ),
        (
            "hair_salon_extraction",
            "service_type",
            "어깨 길이 웨이브 펌",
            "참고 사진에는 어깨 길이 웨이브 펌이라고 적혀 있어요. 예약 시술은 웨이브 펌으로만 적어 주세요.",
            "웨이브 펌",
        ),
        (
            "study_room_extraction",
            "duration",
            "120분",
            "방 이용 시간을 두 시간 15분으로 바꿔 주세요.",
            "두 시간 15분",
        ),
        (
            "study_room_extraction",
            "duration",
            "135분",
            "영상은 두 시간 15분짜리예요. 방 이용 시간을 두 시간으로 바꿔 주세요.",
            "두 시간",
        ),
    ],
)
def test_span_selection_reads_role_instead_of_preferring_longest(
    operation, field, proposal, utterance, selected
):
    raw = {"user_action": "continue_collecting", field: proposal, "selected_time": None}
    state = _COLLECTING if operation == _HOSPITAL else "collecting_reservation_info"
    assert select_grounded_spans(operation, state, utterance, raw) == (
        {**raw, field: selected},
        {field: "boundary_repair"},
    )


def test_exact_short_selection_is_kept_with_longer_nonreservation_mention():
    raw = {"user_action": "continue_collecting", "user_name": "서현"}
    assert select_grounded_spans(
        _HOSPITAL, _COLLECTING, "보호자 이름은 황서현이고, 예약은 서현 이름으로 정정해 주세요.", raw
    ) == (raw, {})


def test_two_committed_overlapping_slots_are_held_but_unrelated_proposal_is_untouched():
    raw = {"user_action": "continue_collecting", "time": "17:00"}
    assert select_grounded_spans(
        "restaurant_extraction",
        "collecting_reservation_info",
        "식사 시각을 오후 5시 15분으로 변경해 주세요. 예약 시각을 오후 5시 25분으로 바꿔 주세요.",
        raw,
    ) == ({"user_action": "unknown", "time": None}, {"time": "ambiguous_span"})
    unrelated = {**raw, "time": "10:00"}
    assert select_grounded_spans(
        "restaurant_extraction",
        "collecting_reservation_info",
        "식사 시각을 오후 5시 15분으로 변경해 주세요.",
        unrelated,
    ) == (unrelated, {})
