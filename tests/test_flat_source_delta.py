import pytest

from services.flow.professor.common.evidence import ground_introduction
from services.flow.reservation.common.collection_evidence import ground_collection


@pytest.mark.parametrize("key", ["time", "start_time"])
def test_unique_clock_uses_original_surface_without_inferred_guests(key):
    raw = {"user_action": "continue_collecting", key: "19:00", "party_size": "1"}
    result = ground_collection(
        raw,
        message="저녁 일곱 시로 예약하려고요.",
        state="greeting",
        current={key: None, "party_size": None},
    )
    assert result == raw | {key: "저녁 7시", "party_size": None}
    assert raw[key] == "19:00"


@pytest.mark.parametrize(
    "message",
    ["오후 7시 또는 저녁 8시에 예약합니다.", "오후 7시 반에 예약합니다.", "오후 7시에 예약할까요?"],
)
def test_ambiguous_or_unequal_clock_is_not_rewritten(message):
    raw = {"user_action": "continue_collecting", "time": "19:00"}
    assert ground_collection(raw, message=message, state="greeting", current={"time": None}) is raw


def test_professor_opener_does_not_imply_specific_question():
    raw = {
        "intent": "assignment_inquiry",
        "user_action": "provide_assignment_info",
        "assignment_topic": "과제",
        "question": "과제 제출",
        "user_name": "박서윤",
        "course_name": "현대 음악",
    }
    result = ground_introduction(
        "현대 음악을 듣는 박서윤입니다. 과제 관련하여 질문해도 될까요?", raw
    )
    assert result == raw | {"question": None, "assignment_topic": None}


def test_professor_purpose_without_schedule():
    raw = {
        "intent": "appointment_booking",
        "user_action": "provide_appointment_info",
        "appointment_purpose": "취업",
        "date": "내일",
        "time": "오후 5시",
        "user_name": "박서윤",
    }
    result = ground_introduction("물리학과 박서윤입니다. 취업에 대해 상담을 받고 싶어요.", raw)
    assert result == raw | {"date": None, "time": None}


def test_professor_vocative_is_not_a_course_or_absence_reason():
    raw = {
        "intent": "absence_notice",
        "user_action": "provide_absence_info",
        "class_name": None,
        "absence_reason": "개인 사정",
        "user_name": "윤재희",
    }
    result = ground_introduction(
        "교수님, 회계 수강생 윤재희입니다. 결석하게 되어 연락드립니다.", raw
    )
    assert result == raw | {"class_name": "회계", "absence_reason": None}


def test_minutes_are_not_people():
    raw = {"user_action": "continue_collecting", "time": "18:30", "party_size": "1"}
    result = ground_collection(
        raw,
        message="오후 6시 30분에 예약할게요.",
        state="greeting",
        current={"time": None, "party_size": None},
    )
    assert result["party_size"] is None


@pytest.mark.parametrize(
    "message,date",
    [
        ("예약자는 최가을입니다.", "내일"),
        ("최가을입니다. 오늘로 변경할지 고민입니다.", "내일"),
        ("최가을입니다. 오늘로 변경해 주세요.", "오늘"),
        ("최가을입니다. 오늘 말고 내일로 해 주세요.", "내일"),
    ],
)
def test_collection_does_not_replace_stored_slots_without_evidence(message, date):
    from llm.structured_output import apply_action_field_delta

    old = {"date": "내일", "user_name": None}
    result = apply_action_field_delta(
        old,
        {"date": "오늘", "user_name": "최가을" if "최가을" in message else None},
        user_action="continue_collecting",
        source_message=message,
    )
    assert result["date"] == date
    assert result["user_name"] == ("최가을" if "최가을" in message else None)
    assert old["date"] == "내일"


@pytest.mark.parametrize(
    "field,old,new,message",
    [
        ("time", "18:00", "19:00", "시간은 오후 7시로 바꾸고 이름은 최가을입니다."),
        ("start_time", "18:00", "19:30", "오후 7시 반에 시작하고 이름은 최가을입니다."),
        ("designer", "민지", "지정 없음", "디자이너는 지정하지 않겠습니다. 이름은 최가을입니다."),
        (
            "date",
            "내일",
            "오늘",
            "날짜는 오늘로 바꾸고 이름은 최가을입니다. 진료과는 내과 말고 외과로 해 주세요.",
        ),
    ],
)
def test_mixed_turn_with_normalization_and_separate_contrast(field, old, new, message):
    from llm.structured_output import apply_action_field_delta

    current = {field: old, "user_name": None}
    changes = {field: new, "user_name": "최가을"}
    if field == "date":
        current["department"] = "내과"
        changes["department"] = "외과"
    assert (
        apply_action_field_delta(
            current, changes, user_action="continue_collecting", source_message=message
        )
        == changes
    )


def test_temporal_introduction_is_not_rewritten():
    raw = {
        "intent": "appointment_booking",
        "user_action": "provide_appointment_info",
        "date": "모레",
        "appointment_purpose": "취업",
    }
    assert (
        ground_introduction("물리학과 박서윤입니다. 모레 취업에 대해 상담을 받고 싶어요.", raw)
        is raw
    )


def test_explicit_solo_booking():
    raw = {"user_action": "continue_collecting", "time": "19:00", "party_size": "1"}
    assert (
        ground_collection(
            raw,
            message="저녁 7시에 예약할게요. 저밖에 안 가요.",
            state="greeting",
            current={"time": None, "party_size": None},
        )["party_size"]
        == "1"
    )


@pytest.mark.parametrize(
    "field,proposal,text,accepted",
    [
        ("date", "오늘", "오늘로 바꾸고 싶지 않아요. 이름은 최가을입니다.", False),
        ("time", "19:00", "시간은 19시로 바꾸고 이름은 최가을입니다.", True),
        ("time", "19:30", "시간은 19시 반으로 변경하고 이름은 최가을입니다.", True),
        ("time", "19:00", "시간은 19시 30분으로 변경하고 이름은 최가을입니다.", False),
        ("party_size", "3명", "인원은 세 명으로 바꾸고 이름은 최가을입니다.", True),
        ("party_size", "세 명", "인원은 3명으로 바꾸고 이름은 최가을입니다.", True),
        ("party_size", "3명", "인원은 열세 명으로 바꾸고 이름은 최가을입니다.", False),
    ],
)
def test_mixed_replacement_scope(field, proposal, text, accepted):
    from llm.field_evidence import mentions_replacement

    assert mentions_replacement(text, field, proposal) is accepted


def test_time_minutes_do_not_authorize_a_party_size_change():
    from llm.field_evidence import mentions_replacement

    assert not mentions_replacement("시간을 19시 30분으로 바꿔 주세요.", "party_size", "30명")


@pytest.mark.parametrize(
    "key,value,message,expected",
    [
        ("time", "19:00", "시간은 19시 삼십 분으로 바꾸고 이름은 최가을입니다.", False),
        ("time", "19:00", "시간은 오후 6시에서 오후 7시로 바꾸고 이름은 최가을입니다.", True),
        ("time", "18:00", "시간은 오후 6시에서 오후 7시로 바꾸고 이름은 최가을입니다.", False),
        ("party_size", "3명", "인원은 2명에서 3명으로 바꾸고 이름은 최가을입니다.", True),
        ("party_size", "30명", "인원은 그대로 두고 시간을 30분 뒤로 미뤄 주세요.", False),
        ("party_size", "3명", "인원은 세 분으로 변경해 주세요.", True),
    ],
)
def test_explicit_target_and_units(key, value, message, expected):
    from llm.field_evidence import mentions_replacement

    assert mentions_replacement(message, key, value) is expected


@pytest.mark.parametrize(
    "text",
    [
        "인원은 세 분 전부 참석합니다.",
        "인원은 세 분 전원 참석합니다.",
        "인원은 세 명이고 시간은 오후 6시에서 오후 7시로 바꾸고 이름은 최가을입니다.",
    ],
)
def test_unrelated_time_range_keeps_party_evidence(text):
    from llm.field_evidence import mentions_replacement

    assert mentions_replacement(text, "party_size", "3명")


def test_party_change_does_not_hide_clock():
    from llm.field_evidence import mentions_replacement

    assert mentions_replacement(
        "시간은 오후 7시, 인원은 2명에서 3명으로 변경해 주세요.", "time", "19:00"
    )
