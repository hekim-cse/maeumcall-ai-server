"""Offline checks of the narrow development reservation provenance gate."""

from __future__ import annotations

from copy import deepcopy
from datetime import date

import pytest

from experiments.release_schema_constraint.reservation_grounding import (
    grounding_checks,
    normalize_typed_value,
    typed_source_candidates,
    validate_grounded_delta,
)


def _collection(**fields: object) -> dict[str, object]:
    return {"intent": "reservation", "user_action": "continue_collecting", **fields}


@pytest.mark.parametrize(
    ("message", "fields", "expected"),
    [
        (
            "안녕하세요. 이비인후과 진료를 예약하려고요. 2027년 3월 9일로 부탁드려요.",
            {"department": "이비인후과", "date": "2027-03-09", "time": None},
            {"department": "unverified", "date": "supported"},
        ),
        (
            "오전 10시가 좋겠습니다. 이름은 모새봄입니다.",
            {"time": "10:00", "user_name": "모새봄"},
            {"time": "supported", "user_name": "unverified"},
        ),
        (
            "안녕하세요. 2027년 3월 13일에 저녁 8시로 식사 예약을 하고 싶어요.",
            {"date": "2027-03-13", "time": "20:00", "party_size": "1"},
            {"date": "supported", "time": "supported", "party_size": "unsupported"},
        ),
        (
            "다섯 명이고 예약 이름은 윤별담입니다.",
            {"party_size": "5명", "user_name": "윤별담"},
            {"party_size": "supported", "user_name": "unverified"},
        ),
        (
            "다섯 명으로 바꾸고 예약 이름은 윤별담입니다.",
            {"party_size": "1", "user_name": "윤별담"},
            {"party_size": "unsupported", "user_name": "unverified"},
        ),
        (
            "안녕하세요. 2027년 3월 18일 오후 4시에 앞머리 커트 예약하려고요.",
            {"date": "2027-03-18", "time": "16:00", "service_type": "커트"},
            {"date": "supported", "time": "supported", "service_type": "unverified"},
        ),
        (
            "디자이너는 지정하지 않겠습니다. 이름은 박온결입니다.",
            {"designer": "가능한 디자이너", "user_name": "박온결", "date": None},
            {"designer": "unverified", "user_name": "unverified"},
        ),
        (
            "안녕하세요. 2027년 3월 22일 오후 1시에 스터디룸 쓰고 싶어요.",
            {"date": "2027-03-22", "start_time": "14:00"},
            {"date": "supported", "start_time": "unsupported"},
        ),
        (
            "세 명이 한 시간 이용할 예정입니다. 예약자는 한물빛입니다.",
            {
                "date": "오늘",
                "start_time": "오후 2시",
                "duration": "60분",
                "party_size": "3명",
                "user_name": "한물빛",
            },
            {
                "date": "unsupported",
                "start_time": "unsupported",
                "duration": "supported",
                "party_size": "supported",
                "user_name": "unverified",
            },
        ),
    ],
)
def test_fixed_collection_patterns(message, fields, expected):
    assert grounding_checks(message, _collection(**fields)) == expected


def test_guard_accepts_explicit_new_value_and_preserves_raw_delta():
    # The old value is deliberately not supplied to the grounding verifier.
    analysis = _collection(party_size="5", user_name="가상 예약자", time=None)
    unchanged = deepcopy(analysis)

    checks = validate_grounded_delta("다섯 명으로 바꾸고 이름은 가상 예약자입니다.", analysis)

    assert checks == {"party_size": "supported", "user_name": "unverified"}
    assert analysis == unchanged


def test_same_value_copy_is_not_current_turn_evidence():
    # Even if these dates/times happened to equal a prior state, they were not restated.
    analysis = _collection(date="2027-03-22", start_time="14:00", duration="1시간")
    unchanged = deepcopy(analysis)
    with pytest.raises(
        ValueError, match=r"^Unsupported or ambiguous current-turn typed fields: date, start_time$"
    ):
        validate_grounded_delta("한 시간 이용할 예정입니다.", analysis)
    assert analysis == unchanged


def test_unknown_or_noncollection_is_out_of_scope():
    assert grounding_checks("아니요.", {"user_action": "unknown", "date": None}) == {}
    assert (
        validate_grounded_delta(
            "다음 주로 바꾸겠습니다.", {"user_action": "change_date", "date": "다음 주"}
        )
        == {}
    )


@pytest.mark.parametrize(
    ("field", "message", "value", "status"),
    [
        ("date", "2027년 3월 9일 혹은 2027년 3월 10일로요.", "2027-03-09", "ambiguous"),
        ("date", "내일 또는 2027년 3월 10일로요.", "2027-03-10", "ambiguous"),
        ("date", "2027년 2월 30일로요.", "2027-02-28", "unsupported"),
        ("time", "오후 4시 말고 오후 5시로요.", "17:00", "ambiguous"),
        ("time", "오후 4시는 예약하지 않을게요.", "16:00", "ambiguous"),
        ("time", "만약 오후 4시라면요.", "16:00", "ambiguous"),
        ("time", "오후 4시나 5시로요.", "16:00", "ambiguous"),
        ("time", "오후 4시 반으로요.", "16:00", "unsupported"),
        ("time", "오후 4시쯤 가능할까요?", "16:00", "ambiguous"),
        ("party_size", "세 명 또는 네 명입니다.", "3명", "ambiguous"),
        ("party_size", "세 명입니다. 아니요, 세 명입니다.", "3명", "ambiguous"),
        ("duration", "한 시간 반 이용하려고요.", "60분", "unsupported"),
        ("duration", "오후 4시 30분에 예약하려고요.", "30분", "unsupported"),
        ("duration", "4시 30분에 예약하려고요.", "30분", "unsupported"),
        ("time", "오후 4시일지도 모르겠습니다.", "16:00", "ambiguous"),
        ("duration", "오후 4시부터 30분 이용하려고요.", "30분", "supported"),
        ("duration", "두 시간 30분 이용하려고요.", "150분", "supported"),
        ("duration", "한 시간 또는 두 시간 이용하려고요.", "60분", "ambiguous"),
        ("date", "내일로 예약하려고요.", "내일", "unsupported"),
        ("party_size", "주문번호 5번입니다.", "5명", "unsupported"),
    ],
)
def test_conservative_typed_status(field, message, value, status):
    analysis = _collection(**{field: value})
    assert grounding_checks(message, analysis) == {field: status}
    if status in {"unsupported", "ambiguous"}:
        with pytest.raises(ValueError, match=rf": {field}$"):
            validate_grounded_delta(message, analysis)
    else:
        assert validate_grounded_delta(message, analysis) == {field: status}


@pytest.mark.parametrize(
    ("message", "fields", "expected_candidates"),
    [
        ("1시간 이용할게요.", {"duration": "60분"}, {"duration": "1시간"}),
        ("2시간 30분 이용할게요.", {"duration": "150분"}, {"duration": "2시간 30분"}),
        (
            "오후 2시에 1시간 이용할게요.",
            {"start_time": "14:00", "duration": "60분"},
            {"start_time": "오후 2시", "duration": "1시간"},
        ),
        (
            "오후 2시부터 2시간 30분 이용할게요.",
            {"start_time": "14:00", "duration": "150분"},
            {"start_time": "오후 2시", "duration": "2시간 30분"},
        ),
    ],
)
def test_clock_unit_does_not_match_numeric_duration(message, fields, expected_candidates):
    assert validate_grounded_delta(message, _collection(**fields)) == dict.fromkeys(
        fields, "supported"
    )
    for field, candidate in expected_candidates.items():
        assert candidate in typed_source_candidates(field, message)
    if "start_time" not in fields:
        assert typed_source_candidates("start_time", message) == []


def test_unresolved_bare_clock_minutes_are_not_duration_candidates():
    message = "4시 30분에 예약하려고요."
    assert grounding_checks(message, _collection(duration="30분")) == {"duration": "unsupported"}
    assert typed_source_candidates("duration", message) == []


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("date", "2027년 3월 9일", date(2027, 3, 9)),
        ("date", "2027-03-09", date(2027, 3, 9)),
        ("date", "2027-02-29", None),
        ("time", "오전 12시", (0, 0)),
        ("time", "오후 12시", (12, 0)),
        ("time", "저녁 8시", (20, 0)),
        ("time", "오후 2시 30분", (14, 30)),
        ("time", "14:30", (14, 30)),
        ("time", "저녁 12시", None),
        ("time", "24:00", None),
        ("time", "오후 14시", None),
        ("start_time", "오후 2시", (14, 0)),
        ("party_size", "네 명", 4),
        ("party_size", "4명", 4),
        ("party_size", "4", 4),
        ("party_size", 4, 4),
        ("party_size", True, None),
        ("party_size", "0명", None),
        ("duration", "한 시간", 60),
        ("duration", "1시간", 60),
        ("duration", "60분", 60),
        ("duration", "두 시간 30분", 150),
        ("duration", "90", None),
        ("user_name", "가상 예약자", None),
    ],
)
def test_typed_normalization(field, value, expected):
    assert normalize_typed_value(field, value) == expected
