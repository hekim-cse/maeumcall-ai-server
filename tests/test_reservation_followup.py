"""Control turns must preserve state, and collection cannot invent extra details."""

import pytest

from services.flow.reservation.common.collection_evidence import ground_collection
from services.flow.reservation.hair_salon.nodes import extract_hair_salon_info_node
from services.flow.reservation.hospital.nodes import extract_info_node
from services.flow.reservation.restaurant.nodes import extract_restaurant_info_node
from services.flow.reservation.study_room.nodes import extract_study_room_info_node


@pytest.fixture(
    params=[
        extract_hair_salon_info_node,
        extract_info_node,
        extract_restaurant_info_node,
        extract_study_room_info_node,
    ]
)
def extract(request, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unnecessary inference")

    monkeypatch.setattr(
        request.param.__module__.replace(".nodes", ".llm_structured") + ".complete_hf_json",
        unexpected,
    )
    return request.param


@pytest.mark.parametrize(
    "stage,message,action",
    [
        ("reservation_confirmed", "네, 확인했습니다. 고맙습니다.", "go_closing"),
        ("closing", "이만 전화 끊을게요.", "end_call"),
    ],
)
def test_control_stage(extract, stage, message, action):
    result = extract(
        {
            "conversation_state": stage,
            "user_message": message,
            "reservation_confirmed": True,
            "user_name": "김예진",
        }
    )
    assert result["user_action"] == action
    assert result["user_name"] == "김예진"


@pytest.mark.parametrize(
    "offered, expected",
    [
        (["저녁 7시", "저녁 8시"], "저녁 7시"),
        (["저녁 8시"], None),
        (["오후 7시", "저녁 7시"], None),
    ],
)
def test_requires_one_offered_value(extract, offered, expected):
    result = extract(
        {
            "conversation_state": "reservation_unavailable",
            "availability_status": "unavailable",
            "user_message": "오후 7시로 예약해 주세요.",
            "alternative_times": offered,
        }
    )
    assert result["selected_time"] == expected
    assert result["user_action"] == ("select_alternative_time" if expected else "unknown")
    assert not result.get("reservation_confirmed")


@pytest.mark.parametrize(
    "message,keys,expected",
    [
        (
            "2030년 6월 3일 오후 5시에 앞머리 컷 예약할게요.",
            ["date", "time", "service_type", "designer"],
            {"date": "2030-06-03", "time": "오후 5시", "service_type": "앞머리 컷"},
        ),
        (
            "2030년 5월 3일에 저녁 6시로 식사 예약하고 싶어요.",
            ["date", "time", "party_size"],
            {"date": "2030-05-03", "time": "저녁 6시"},
        ),
        (
            "2030년 5월 3일 오후 2시에 스터디룸 이용하고 싶어요.",
            ["date", "start_time", "duration", "party_size"],
            {"date": "2030-05-03", "start_time": "오후 2시"},
        ),
        (
            "담당자는 지정하지 않을게요. 성함은 이수연입니다.",
            ["designer", "user_name"],
            {"designer": "지정 없음", "user_name": "이수연"},
        ),
        (
            "네 명이 두 시간 이용할 예정입니다. 예약자는 최효정입니다.",
            ["date", "start_time", "duration", "party_size", "user_name"],
            {"party_size": "네 명", "duration": "두 시간", "user_name": "최효정"},
        ),
        (
            "일곱 명이고 예약 이름은 한주영입니다.",
            ["date", "time", "party_size", "user_name"],
            {"party_size": "일곱 명", "user_name": "한주영"},
        ),
    ],
)
def test_grounded_collection(message, keys, expected):
    current = dict.fromkeys(keys)
    predicted = dict.fromkeys(keys, "inferred") | {"user_action": "continue_collecting"}
    result = ground_collection(
        predicted, message=message, state="collecting_reservation_info", current=current
    )
    assert result == current | expected | {"user_action": "continue_collecting"}
    assert current == dict.fromkeys(keys)


@pytest.mark.parametrize(
    "message",
    [
        "세 명이고 이름은 서시원입니다. 아니, 일단 보류할게요.",
        "2029년 2월 30일 오전 11시에 식사 예약할게요.",
        "2029년 2월 28일 오전 11시에 식사 예약할까요?",
    ],
)
def test_partial_grammar_is_not_evidence(message):
    raw = {"user_action": "continue_collecting"}
    assert (
        ground_collection(
            raw,
            message=message,
            state="greeting",
            current=dict.fromkeys(["date", "time", "party_size", "user_name"]),
        )
        is raw
    )
