from functools import partial

import pytest

from experiments.release_schema_constraint.reservation_cross_sentence_policy import (
    apply_context_field_evidence,
    apply_cross_sentence_reference,
    recover_referenced_correction,
)
from services.flow.reservation.hospital.llm_structured import (
    DEFAULT_HOSPITAL_STRUCTURED_RESULT,
    _normalize_hospital_analysis_result,
)

_HOSPITAL = "hospital_extraction"
_HOSPITAL_STATE = "asking_time"
_COLLECTING = "collecting_reservation_info"
_VALIDATE = partial(
    _normalize_hospital_analysis_result, conversation_state=_HOSPITAL_STATE, alternative_times=None
)


@pytest.mark.parametrize(
    ("operation", "state", "field", "utterance", "source"),
    [
        (
            _HOSPITAL,
            _HOSPITAL_STATE,
            "date",
            "진료일 후보는 2038년 2월 5일이에요. 회사 면담은 2038년 2월 8일입니다. 예약 날짜를 그날로 바꿔 주세요.",
            "2038년 2월 5일",
        ),
        (
            "restaurant_extraction",
            _COLLECTING,
            "party_size",
            "식사 인원은 여덟 명이에요. 공연 인원은 열 명이에요. 예약에는 아까 말씀드린 식사 인원으로 넣어 주세요.",
            "여덟 명",
        ),
        (
            "hair_salon_extraction",
            _COLLECTING,
            "designer",
            "제 예약 담당 후보는 다영 선생님이에요. 동생은 윤서 선생님을 만났어요. 제 담당을 그분으로 변경해 주세요.",
            "다영",
        ),
        (
            "study_room_extraction",
            _COLLECTING,
            "duration",
            "장비 대여는 30분이에요. 방을 쓰는 데 필요한 시간은 두 시간 15분이에요. 이용 시간을 그만큼으로 늘려 주세요.",
            "두 시간 15분",
        ),
    ],
)
def test_only_same_turn_booking_role_can_link(operation, state, field, utterance, source):
    native = {"user_action": "unknown", field: None}
    result, statuses = apply_cross_sentence_reference(operation, state, utterance, native)
    assert result == {"user_action": "continue_collecting", field: source}
    assert statuses == {field: "linked"}
    assert native == {"user_action": "unknown", field: None}


@pytest.mark.parametrize(
    ("utterance", "status"),
    [
        (
            "예약 날짜 후보는 2038년 2월 5일과 2038년 2월 8일이에요. 그날로 바꿔 주세요.",
            "ambiguous",
        ),
        (
            "예약 날짜 후보는 2038년 2월 8일과 2038년 2월 5일이에요. 그날로 바꿔 주세요.",
            "ambiguous",
        ),
        ("예약 날짜를 그날로 바꿔 주세요.", "missing"),
        ("예약 날짜는 2038년 2월 5일이에요. 문서에 적힌 예약 날짜로 바꿔 주세요.", "missing"),
        ("예약 날짜 후보는 2038년 2월 5일이에요. 가능하면 그날로 바꾸려고요.", "uncommitted"),
        (
            "예약 날짜 후보는 2038년 2월 5일이에요. 그날로 바꿔 주세요. 아, 그 변경은 취소할게요.",
            "uncommitted",
        ),
    ],
)
def test_ambiguity_and_missing_or_uncommitted_links_hold_the_existing_field(utterance, status):
    native = {"user_action": "continue_collecting", "date": "2038-02-05"}
    assert apply_cross_sentence_reference(_HOSPITAL, _HOSPITAL_STATE, utterance, native) == (
        {"user_action": "unknown", "date": None},
        {"date": status},
    )


def test_ref_only_preserves_an_unrelated_native_proposal_and_combined_arm_masks_it():
    utterance = "진료일 후보는 2038년 2월 5일이에요. 공연은 오전 11시에 열려요. 예약 날짜를 그날로 바꿔 주세요."
    native = {"user_action": "continue_collecting", "date": "2038-02-08", "time": "오전 11시"}
    prior = {"time": None, "date": "2038-02-01"}
    linked, statuses = apply_cross_sentence_reference(_HOSPITAL, _HOSPITAL_STATE, utterance, native)
    assert statuses == {"date": "linked"}
    assert linked == {**native, "date": "2038년 2월 5일"}
    combined, withheld = apply_context_field_evidence(
        _HOSPITAL, _HOSPITAL_STATE, utterance, prior, linked, statuses
    )
    assert combined == {**linked, "time": None}
    assert withheld == {"time": "ungrounded_role"}
    evidence_only, withheld = apply_context_field_evidence(
        _HOSPITAL,
        _HOSPITAL_STATE,
        utterance,
        prior,
        {"user_action": "unknown", "date": None, "time": None},
        {},
    )
    assert evidence_only == {"user_action": "unknown", "date": None, "time": None}
    assert withheld == {}


@pytest.mark.parametrize(
    "utterance",
    [
        "서류 제출일은 2038년 2월 5일이에요. 그날까지 진료확인서를 받을 수 있나요?",
        "예약 날짜를 2038년 2월 5일로 변경해 주세요.",
        "예약 날짜 후보는 2038년 2월 5일이에요. 예약 날짜는 그날로 바꿔 주세요. 진료일을 2038년 2월 8일로 바꿔 주세요.",
    ],
)
def test_nonbooking_direct_or_later_explicit_edits_keep_native_flow(utterance):
    native = {"user_action": "continue_collecting", "date": "2038-02-08"}
    assert apply_cross_sentence_reference(_HOSPITAL, _HOSPITAL_STATE, utterance, native) == (
        native,
        {},
    )


def test_recovery_requires_native_action_error_matching_grounded_field():
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "intent": "reservation",
        "date": "그날",
        "time": "오전 11시",
        "user_action": "change_date",
    }
    utterance = (
        "진료일 후보는 2038년 2월 5일이에요. 공연은 오전 11시예요. 예약 날짜를 그날로 바꿔 주세요."
    )
    with pytest.raises(ValueError) as exc:
        _VALIDATE(raw)
    repair = recover_referenced_correction(_HOSPITAL, _HOSPITAL_STATE, utterance, raw, exc.value)
    assert repair is not None
    delta, reason = repair
    assert reason == "referenced_correction"
    assert _VALIDATE(delta) == {
        **raw,
        "date": "2038년 2월 5일",
        "time": None,
        "user_action": "continue_collecting",
    }
    assert (
        recover_referenced_correction(_HOSPITAL, _HOSPITAL_STATE, utterance, raw, ValueError("bug"))
        is None
    )
    other_target = {**raw, "user_action": "change_time"}
    assert (
        recover_referenced_correction(
            _HOSPITAL, _HOSPITAL_STATE, utterance, other_target, exc.value
        )
        is None
    )
    malformed = {**raw, "time": 11}
    assert (
        recover_referenced_correction(_HOSPITAL, _HOSPITAL_STATE, utterance, malformed, exc.value)
        is None
    )
    assert (
        recover_referenced_correction(
            _HOSPITAL, _HOSPITAL_STATE, "예약 날짜를 그날로 바꿔 주세요.", raw, exc.value
        )
        is None
    )


@pytest.mark.parametrize(
    ("antecedent", "expected"),
    [
        ("진료일 변경 후보는 2041년 5월 6일이나 다음 주 수요일이에요.", "ambiguous"),
        ("진료일 변경 후보는 2041년 5월 6일이나 9일이에요.", "ambiguous"),
        ("진료일 변경 후보는 2041년 5월 6일이나 목요일이에요.", "ambiguous"),
        ("진료일 변경 후보는 다음 주 수요일이에요.", "missing"),
        ("진료일 변경 후보는 2041년 5월 6일이에요.", "linked"),
    ],
)
def test_unparsed_typed_mention_counts_as_candidate_without_inventing_value(antecedent, expected):
    native = {"user_action": "continue_collecting", "date": "2041년 5월 6일"}
    utterance = f"{antecedent} 예약 날짜는 그날로 수정해 주세요."
    delta, statuses = apply_cross_sentence_reference(_HOSPITAL, _HOSPITAL_STATE, utterance, native)
    assert statuses == {"date": expected}
    expected_delta = native if expected == "linked" else {"user_action": "unknown", "date": None}
    assert delta == expected_delta
    if expected == "ambiguous":
        # A claimed link cannot bypass evidence validation if the source remains ambiguous.
        checked, withheld = apply_context_field_evidence(
            _HOSPITAL,
            _HOSPITAL_STATE,
            utterance,
            {"date": "2041-05-03"},
            native,
            {"date": "linked"},
        )
        assert checked == expected_delta
        assert "date" in withheld


@pytest.mark.parametrize(
    ("last_sentence", "status"),
    [
        ("진료 날짜를 2041년 5월 8일로 바꿔 주세요?", "linked"),
        ("진료 날짜를 2041년 5월 8일로 바꿔 주세요.", None),
        ("진료 시각은 그대로 유지해 주세요.", "linked"),
        ("진료일은 그대로 두세요.", "uncommitted"),
        ("아, 방금 변경은 취소할게요.", "uncommitted"),
        ("그건 취소할게요.", "uncommitted"),
        ("그건 취소할래요.", "uncommitted"),
        ("그건 취소할게요 감사합니다.", "uncommitted"),
        ("그것은 취소해요.", "uncommitted"),
        ("그거는 없던 일로 해요.", "uncommitted"),
        ("그건 취소하지 마세요.", "linked"),
        ("그건 취소하지 마세요 감사합니다.", "linked"),
        ("그건 취소해 주시면 안 돼요 감사합니다.", "linked"),
        ("그건 안 취소할래요.", "linked"),
        ("진료 날짜 변경은 안 취소할래요.", "linked"),
        ("그건 취소해 주시면 안 돼요.", "linked"),
        ("진료 날짜는 변경하지 말아 주세요.", "uncommitted"),
        ("예약 날짜 변경은 취소 안 할게요.", "linked"),
        ("그거는 철회하지 않겠습니다.", "linked"),
        ("아, 그거는 취소할게요.", "uncommitted"),
        ("그것은 철회할게요.", "uncommitted"),
        ("진료 시각은 오후 4시로 바꿔 주세요. 그건 취소할게요.", "linked"),
        ("진료 시각은 오후 4시로 바꿔 주세요. 그 변경은 취소할게요.", "linked"),
    ],
)
def test_followup_question_or_other_field_does_not_cancel_reference(last_sentence, status):
    native = {"user_action": "unknown", "date": None}
    utterance = (
        f"진료일 후보는 2041년 5월 6일이에요. 예약 날짜를 그날로 변경해 주세요. {last_sentence}"
    )
    delta, statuses = apply_cross_sentence_reference(_HOSPITAL, _HOSPITAL_STATE, utterance, native)
    assert statuses == ({"date": status} if status else {})
    assert delta == (
        {"user_action": "continue_collecting", "date": "2041년 5월 6일"}
        if status == "linked"
        else native
    )


@pytest.mark.parametrize("selected_time", [None, " \t ", "오전 9시"])
def test_reference_recovery_distinguishes_blank_from_actual_alternative_selection(selected_time):
    raw = {
        **DEFAULT_HOSPITAL_STRUCTURED_RESULT,
        "user_action": "change_date",
        "selected_time": selected_time,
    }
    utterance = "예약 날짜 후보는 2041년 5월 6일이에요. 진료일은 그날로 바꿔 주세요."
    with pytest.raises(ValueError) as exc:
        _VALIDATE(raw)
    repaired = recover_referenced_correction(_HOSPITAL, _HOSPITAL_STATE, utterance, raw, exc.value)
    if selected_time and selected_time.strip():
        assert repaired is None
    else:
        assert repaired is not None and repaired[1] == "referenced_correction"
        assert _VALIDATE(repaired[0]) == {
            **raw,
            "user_action": "continue_collecting",
            "date": "2041년 5월 6일",
            "selected_time": None,
        }


@pytest.mark.parametrize(
    ("description", "expected", "value"),
    [
        ("식사 인원이 여덟 명이나 돼요.", "linked", "여덟 명"),
        ("식사 인원은 일곱 명이나 여덟 명이에요.", "ambiguous", None),
    ],
)
def test_particle_ina_distinguishes_emphasis_from_two_actual_candidates(
    description, expected, value
):
    native = {"party_size": None, "user_action": "unknown"}
    delta, statuses = apply_cross_sentence_reference(
        "restaurant_extraction",
        _COLLECTING,
        f"{description} 예약 인원은 그 인원으로 바꿔 주세요.",
        native,
    )
    assert statuses == {"party_size": expected}
    assert delta == {
        "party_size": value,
        "user_action": "continue_collecting" if value else "unknown",
    }
