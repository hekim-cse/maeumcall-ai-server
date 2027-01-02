import pytest

from services.flow.reservation.hair_salon.nodes import extract_hair_salon_info_node
from services.flow.reservation.hospital.nodes import extract_info_node
from services.flow.reservation.restaurant.nodes import extract_restaurant_info_node
from services.flow.reservation.study_room.nodes import extract_study_room_info_node


@pytest.fixture(
    params=[
        extract_info_node,
        extract_hair_salon_info_node,
        extract_restaurant_info_node,
        extract_study_room_info_node,
    ]
)
def extract(request, monkeypatch):
    def no_model(*args, **kwargs):
        pytest.fail("explicit controls must not call the model")

    monkeypatch.setattr(
        request.param.__module__.replace(".nodes", ".llm_structured") + ".complete_hf_json",
        no_model,
    )
    return request.param


def test_lookup_never_confirms_reservation(extract):
    turn = extract(
        {
            "conversation_state": "confirming_info",
            "user_message": "예, 맞아요! 예약 가능 여부를 조회해 주세요.",
        }
    )
    assert turn["user_action"] == (
        "confirm_reservation_info" if extract is extract_info_node else "confirm"
    )
    assert not turn.get("reservation_confirmed")


@pytest.mark.parametrize(
    "stage,availability,reference,outcome",
    [
        ("confirming_info", None, "오후 5시", "lookup"),
        ("reservation_available", "available", "오후 5시", "accept"),
        ("reservation_available", "available", "오후 6시", "hold"),
        ("reservation_available", "available", None, "hold"),
        ("reservation_available", None, "오후 5시", "hold"),
    ],
)
def test_explicit_time_requires_an_offer_to_accept(
    extract, stage, availability, reference, outcome
):
    key = "start_time" if extract is extract_study_room_info_node else "time"
    result = extract(
        {
            "conversation_state": stage,
            key: reference,
            "user_message": "네, 오후 5시로 예약해 주세요.",
            "available_time": reference if availability else None,
            "availability_status": availability,
        }
    )
    hospital = extract is extract_info_node
    assert (
        result["user_action"]
        == {
            "lookup": "confirm_reservation_info" if hospital else "confirm",
            "hold": "unknown",
            "accept": "confirm_available_time" if hospital else "confirm_reservation",
        }[outcome]
    )
    assert result[key] == reference
    assert result["selected_time"] is None


@pytest.mark.parametrize(
    "message",
    [
        "오후 5시로 예약해 주세요. 아, 일단 보류할게요.",
        "네, 오후 5시로 예약해 주세요?",
        "맞습니다. 예약 가능한지 확인해 주세요. 날짜를 바꾸겠습니다.",
        "예약 가능한지 확인해 주세요.",
    ],
)
def test_no_override_on_ambiguous_or_retracted_turn(monkeypatch, message):
    from services.flow.reservation.hospital import nodes

    def analyze(*args, **kwargs):
        return {"user_action": "unknown"}

    monkeypatch.setattr(nodes, "analyze_hospital_reservation_user_message", analyze)
    assert (
        extract_info_node(
            {"conversation_state": "confirming_info", "time": "오후 5시", "user_message": message}
        )["user_action"]
        == "unknown"
    )


@pytest.mark.parametrize(
    "requested,offered,accept",
    [
        ("저녁 6시", "오후 6시", True),
        ("오후 6시 반", "저녁 6시 30분", True),
        ("오후 6시", "18:00", True),
        ("오후 3시", "15시", True),
        ("오후 3시 반", "15시 30분", True),
        ("오전 12시", "0시", True),
        ("오전 3시", "15시", False),
        ("오전 12시", "24시", False),
        ("오전 12시", "00:00", True),
        ("오후 12시", "12:00", True),
        ("저녁 12시", "12:00", False),
        ("저녁 12시", "저녁 12시", False),
        ("오전 6시", "저녁 6시", False),
        ("저녁 6시", "오후 6시 30분", False),
        ("오후 6시", "6시", False),
    ],
)
def test_offered_clock_equivalence(extract, requested, offered, accept):
    state = {
        "conversation_state": "reservation_available",
        "availability_status": "available",
        "available_time": offered,
        "user_message": f"{requested}로 예약해 주세요.",
    }
    result = extract(state)
    action = "confirm_available_time" if extract is extract_info_node else "confirm_reservation"
    assert result["user_action"] == (action if accept else "unknown")
    assert state["available_time"] == offered


@pytest.mark.parametrize("reference", ["오후 6시", "5시", None])
def test_new_time_during_confirmation_goes_to_change_analysis(monkeypatch, reference):
    from services.flow.reservation.study_room import nodes

    def analyze(conversation_state, user_message, alternative_times):
        assert conversation_state == "confirming_info"
        assert user_message == "오후 5시로 예약해 주세요."
        return {"user_action": "change_start_time", "start_time": "오후 5시"}

    monkeypatch.setattr(nodes, "analyze_study_room_reservation_user_message", analyze)
    result = extract_study_room_info_node(
        {
            "conversation_state": "confirming_info",
            "start_time": reference,
            "user_message": "오후 5시로 예약해 주세요.",
        }
    )
    assert result["user_action"] == "change_start_time"
    assert result["start_time"] == "오후 5시"


def test_catalog_clock_preserves_server_spelling():
    from services.flow.reservation.common.confirmation import eligible_alternatives

    assert eligible_alternatives("오후 3시로 예약해 주세요.", ["15시", "3시", "15시 반"]) == [
        "15시"
    ]


@pytest.mark.parametrize(
    "message,extras,expected",
    [
        ("네, 그 시간에 진료 볼 수 있는지 확인해 주세요.", {}, "confirm_reservation_info"),
        ("맞아요. 오전 네 시에 진료 볼 수 있는지 조회해 주세요.", {}, "unknown"),
        ("네, 그 조건으로 방이 있는지 확인해 주세요.", {}, "unknown"),
        ("네, 그 시간에 진료 볼 수 있는지 확인해 주세요. 취소합니다.", {}, "unknown"),
    ],
)
def test_spoken_lookup_scope(monkeypatch, message, extras, expected):
    from services.flow.reservation.hospital import nodes

    monkeypatch.setattr(
        nodes,
        "analyze_hospital_reservation_user_message",
        lambda *a, **kw: {"user_action": "unknown"},
    )
    result = extract_info_node(
        {
            "time": "오후 4시",
            "conversation_state": "confirming_info",
            "user_message": message,
            **extras,
        }
    )
    assert result["user_action"] == expected


@pytest.mark.parametrize(
    "message,extra,expected",
    [
        ("네, 네 시부터 두 시간으로 예약할게요.", {}, "confirm_reservation"),
        ("네, 네 시부터 세 시간으로 예약할게요.", {}, "unknown"),
        ("오전 네 시로 잡아 주세요.", {}, "unknown"),
        ("네 시로 잡아 주세요.", {"alternative_times": ["오전 4시"]}, "unknown"),
        ("네 시로 잡아 주세요.", {"available_time": None}, "unknown"),
        ("네 시로 잡아 주세요.", {"availability_status": "unavailable"}, "unknown"),
    ],
)
def test_offer_and_duration_are_binding(message, extra, expected):
    result = extract_study_room_info_node(
        {
            "conversation_state": "reservation_available",
            "availability_status": "available",
            "available_time": "16:00",
            "start_time": "오후 4시",
            "duration": "2시간",
            "user_message": message,
            **extra,
        }
    )
    assert result["user_action"] == expected
    assert result["duration"] == "2시간"


@pytest.mark.parametrize(
    "designer,expected", [("해솔 선생님", "confirm"), ("한별 선생님", "unknown")]
)
def test_designer_must_match(monkeypatch, designer, expected):
    from services.flow.reservation.hair_salon import nodes

    monkeypatch.setattr(
        nodes,
        "analyze_hair_salon_reservation_user_message",
        lambda *a, **kw: {"user_action": "unknown"},
    )
    result = extract_hair_salon_info_node(
        {
            "conversation_state": "confirming_info",
            "designer": designer,
            "time": "오후 4시",
            "user_message": "맞아요. 그때 해솔 선생님 일정이 비어 있는지 확인해 주세요.",
        }
    )
    assert result["user_action"] == expected


def test_spoken_alternatives_never_allow_an_unmentioned_hour():
    from services.flow.reservation.common.confirmation import eligible_alternatives

    choices = ["오전 8시", "오후 8시", "오후 9시"]
    assert eligible_alternatives("그럼 저녁 여덟 시로 예약 부탁드립니다.", choices) == ["오후 8시"]
    assert eligible_alternatives("여덟 시로 예약 부탁드립니다.", choices) == []


@pytest.mark.parametrize(
    "stored,ok", [("60분", True), ("한 시간", True), ("90분", False), (None, False)]
)
@pytest.mark.parametrize("status", ["available", "unavailable"])
def test_duration_unit_and_alternative(stored, ok, status):
    available = status == "available"
    result = extract_study_room_info_node(
        {
            "conversation_state": "reservation_" + status,
            "availability_status": status,
            "available_time": "16:00" if available else None,
            "alternative_times": [] if available else ["오후 4시", "오후 5시"],
            "start_time": "오후 4시" if available else "오후 3시",
            "duration": stored,
            "user_message": "오후 네 시부터 한 시간으로 예약할게요.",
        }
    )
    expected = "confirm_reservation" if available else "select_alternative_time"
    assert result["user_action"] == (expected if ok else "unknown")
    assert result["selected_time"] == ("오후 4시" if ok and not available else None)


@pytest.mark.parametrize("other,accepted", [("오후 5시", True), ("오전 4시", False)])
def test_retained_alternatives_after_choice(extract, other, accepted):
    key = "start_time" if extract is extract_study_room_info_node else "time"
    result = extract(
        {
            "conversation_state": "reservation_available",
            "availability_status": "available",
            "selected_time": "오후 4시",
            "available_time": "오후 4시",
            key: "오후 4시",
            "alternative_times": ["오후 4시", other],
            "user_message": "네 시로 잡아 주세요.",
        }
    )
    action = "confirm_available_time" if extract is extract_info_node else "confirm_reservation"
    assert result["user_action"] == (action if accepted else "unknown")
