from functools import partial

import pytest

from experiments.release_schema_constraint.reservation_correction_honorific_policy import (
    apply_correction_honorific_evidence,
    recover_explicit_correction,
)
from experiments.release_schema_constraint.reservation_cross_sentence_policy import (
    apply_context_field_evidence,
)
from experiments.release_schema_constraint.schema import _FLAT
from services.flow.reservation.study_room.llm_structured import (
    _normalize_study_room_analysis_result,
)

_HOSPITAL = "hospital_extraction"
_RESTAURANT = "restaurant_extraction"
_SALON = "hair_salon_extraction"
_STUDY = "study_room_extraction"
_COLLECTING = "collecting_reservation_info"
_NATIVE_HOUR = "오후 7시 15분"


def _evidence(operation, utterance, field, value, previous, *, explicit=True, normalize=False):
    state = "asking_time" if operation == _HOSPITAL else _COLLECTING
    return apply_correction_honorific_evidence(
        operation,
        state,
        utterance,
        {field: previous},
        {"user_action": "continue_collecting", field: value},
        {},
        explicit_correction=explicit,
        normalize_designer=normalize,
    )


@pytest.mark.parametrize(
    ("operation", "utterance", "field", "value", "previous"),
    [
        (
            _HOSPITAL,
            "진료일을 2041년 7월 13일로 정정해 주세요.",
            "date",
            "2041-07-13",
            "2041-07-09",
        ),
        (_RESTAURANT, "식사 예약 인원을 아홉 명으로 늘려 주세요.", "party_size", "9", "5명"),
        (_SALON, f"시술 시각을 {_NATIVE_HOUR}으로 정정해 주세요.", "time", "19:15", "16:10"),
        (_STUDY, "이용 시간을 135분으로 늘려 주세요.", "duration", "135분", "70분"),
    ],
)
def test_existing_evidence_rejection_is_relaxed_for_the_proposed_value(
    operation, utterance, field, value, previous
):
    baseline, baseline_diagnostics = _evidence(
        operation, utterance, field, value, previous, explicit=False
    )
    assert baseline[field] is None
    assert baseline_diagnostics[field] == "unconfirmed"
    result, diagnostics = _evidence(operation, utterance, field, value, previous)
    assert result == {field: value, "user_action": "continue_collecting"}
    assert diagnostics == {field: "explicit_correction"}


@pytest.mark.parametrize(
    "utterance",
    [
        "조카가 오면, 식사 예약 인원을 아홉 명으로 늘려 주세요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 방금 변경은 취소할게요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 예약은 그대로 둘게요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 아직 확정은 아니에요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 혹시 지금 확정되는 건가요? 아직 고민 중이에요.",
        "“조카들이 온대요. 식사 예약 인원을 아홉 명으로 늘려 주세요.”라고 적혀 있어요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요?",
        "식사 예약 인원을 아홉 명으로 안 늘려 주세요.",
        "식사 예약 인원을 여덟 명이나 아홉 명으로 늘려 주세요.",
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 식사 예약 인원을 여덟 명으로 늘려 주세요.",
        "회의 인원을 아홉 명으로 늘려 주세요.",
        "동료의 식사 예약 인원을 아홉 명으로 늘려 주세요.",
        "식사 예약 인원을 아홉 명으로 늘릴 수 있는지 알려 주세요.",
    ],
)
def test_pending_or_unrelated_proposal_stays_withheld(utterance):
    result, diagnostics = _evidence(_RESTAURANT, utterance, "party_size", "9명", "5명")
    assert result == {"user_action": "unknown", "party_size": None}
    assert diagnostics.get("party_size") != "explicit_correction"


def test_pending_reply_about_a_later_field_does_not_block_the_confirmed_correction():
    result, diagnostics = _evidence(
        _RESTAURANT,
        "식사 예약 인원을 아홉 명으로 늘려 주세요. 식사 날짜는 언제 알려드리면 되나요? 아직 고민 중이에요.",
        "party_size",
        "9명",
        "5명",
    )
    assert result == {"user_action": "continue_collecting", "party_size": "9명"}
    assert diagnostics == {"party_size": "explicit_correction"}


@pytest.mark.parametrize("other_count", ["아홉", "여덟"])
@pytest.mark.parametrize("other_first", [False, True])
def test_other_persons_request_does_not_overwrite_or_compete_with_the_current_booking(
    other_count, other_first
):
    current = "제 식사 예약 인원을 아홉 명으로 늘려 주세요."
    other = f"동료의 식사 예약 인원을 {other_count} 명으로 늘려 주세요."
    utterance = " ".join((other, current) if other_first else (current, other))
    result, diagnostics = _evidence(_RESTAURANT, utterance, "party_size", "9명", "5명")
    assert result == {"user_action": "continue_collecting", "party_size": "9명"}
    assert diagnostics == {"party_size": "explicit_correction"}


def test_other_persons_value_is_withheld_when_the_base_gate_accepts_it():
    utterance = (
        "동료의 식사 예약 인원은 아홉 명이에요. 동료의 식사 예약 인원을 아홉 명으로 늘려 주세요."
    )
    baseline, _ = _evidence(_RESTAURANT, utterance, "party_size", "9명", "5명", explicit=False)
    assert baseline["party_size"] == "9명"
    result, diagnostics = _evidence(_RESTAURANT, utterance, "party_size", "9명", "5명")
    assert result == {"user_action": "unknown", "party_size": None}
    assert diagnostics == {"party_size": "ungrounded_role"}


def test_established_value_is_never_inferred_or_decreased_by_increase_command():
    result, diagnostics = _evidence(
        _RESTAURANT, "식사 인원을 다섯 명으로 늘려 주세요.", "party_size", "5명", "9명"
    )
    assert result["party_size"] is None
    assert diagnostics == {"party_size": "inconsistent_increase"}
    result, _ = _evidence(
        _RESTAURANT, "식사 인원을 다섯 명으로 늘려 주세요.", "party_size", None, "3명"
    )
    assert result["party_size"] is None


@pytest.mark.parametrize("surface", ["유다해 선생님", "유다해선생님"])
@pytest.mark.parametrize("proposal", ["유다해", "유다해 선생님", "유다해선생님"])
def test_name_is_canonicalized_only_after_full_surface_verification(surface, proposal):
    result, diagnostics = _evidence(
        _SALON,
        f"제 시술 담당을 {surface}으로 바꿔 주세요.",
        "designer",
        proposal,
        "연하민",
        explicit=False,
        normalize=True,
    )
    assert result == {"user_action": "continue_collecting", "designer": "유다해"}
    assert diagnostics == {"designer": "designer_honorific_normalized"}


@pytest.mark.parametrize(
    ("utterance", "proposal"),
    [
        ("제 시술 담당을 원장님으로 바꿔 주세요.", "원장님"),
        ("동료의 시술 담당을 유다해 선생님으로 바꿔 주세요.", "유다해 선생님"),
        ("제 시술 담당을 유다해 선생님으로 바꿔 주세요. 그 변경은 취소할게요.", "유다해 선생님"),
        ("제 시술 담당을 유다해 선생님으로 바꿀까요?", "유다해 선생님"),
        ("제 시술 담당을 권유다해 선생님으로 바꿔 주세요.", "유다해 선생님"),
    ],
)
def test_title_only_unconfirmed_and_third_party_dont_normalize(utterance, proposal):
    result, diagnostics = _evidence(
        _SALON, utterance, "designer", proposal, "연하민", explicit=False, normalize=True
    )
    assert result == {"user_action": "unknown", "designer": None}
    assert diagnostics["designer"] != "designer_honorific_normalized"


@pytest.mark.parametrize("proposal", ["유다해", "유다해선생님"])
def test_attached_honorific_does_not_bypass_a_comma_delimited_condition(proposal):
    result, diagnostics = _evidence(
        _SALON,
        "일정이 맞으면, 제 시술 담당을 유다해선생님으로 바꿔 주세요.",
        "designer",
        proposal,
        "연하민",
        explicit=False,
        normalize=True,
    )
    assert result == {"user_action": "unknown", "designer": None}
    assert diagnostics["designer"] != "designer_honorific_normalized"


def test_honorific_is_not_normalized_in_the_reservation_holder_field():
    result, _ = _evidence(
        _SALON,
        "예약자 이름을 유다해 선생님으로 변경해 주세요.",
        "user_name",
        "유다해 선생님",
        "문가율",
        normalize=True,
    )
    assert result["user_name"] == "유다해 선생님"


def test_both_disabled_match_previous_gate():
    args = (
        _SALON,
        _COLLECTING,
        "제 시술 담당을 유다해 선생님으로 바꿔 주세요.",
        {"designer": "연하민"},
        {"user_action": "continue_collecting", "designer": "유다해 선생님"},
        {},
    )
    assert apply_correction_honorific_evidence(
        *args, explicit_correction=False, normalize_designer=False
    ) == apply_context_field_evidence(*args)


def test_explicit_increase_can_recover_only_the_expected_contract_violation():
    validate = partial(
        _normalize_study_room_analysis_result,
        conversation_state=_COLLECTING,
        alternative_times=None,
    )
    raw = {
        **_FLAT[_STUDY].defaults,
        "intent": "reservation",
        "user_action": "change_duration",
        "duration": "135분",
    }
    with pytest.raises(ValueError) as caught:
        validate(raw)
    request = "스터디룸 이용 시간을 135분으로 늘려 주세요."
    repair = recover_explicit_correction(_STUDY, _COLLECTING, request, raw, caught.value)
    assert repair is not None
    delta, reason = repair
    assert reason == "explicit_correction"
    assert validate(delta)["duration"] == "135분"
    assert (
        recover_explicit_correction(_STUDY, _COLLECTING, request, raw, ValueError("unexpected"))
        is None
    )
    assert (
        recover_explicit_correction(
            _STUDY, _COLLECTING, "팀이 원하면, " + request, raw, caught.value
        )
        is None
    )
