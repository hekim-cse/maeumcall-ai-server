import pytest

from services.flow.scenario.closure import has_explicit_farewell


@pytest.mark.parametrize(
    "message",
    [
        "이제 저녁 먹으러 갈게. 다음에 또 전화할게!",
        "통화는 이만 할게.",
        "네. 통화 마치겠습니다.",
        "예. 이만 끊겠습니다.",
        "응. 이제 끊을게.",
        "알려 줘서 고마워. 이제 끊을게.",
        "시간을 알려 주셔서 감사합니다. 통화 마치겠습니다.",
        "이제 조금 쉬고 싶어서 끊을게.",
        "저 이제 일해야 해서 전화를 끊을게요.",
        "오늘은 이만 통화할게.",
        "이야기해 줘서 고마워. 오늘은 이만 통화할게.",
        "좋아, 토요일 오후 1시에 보자. 이제 끊을게.",
        "고마워, 덕분에 마음이 놓여. 이따 또 연락할게.",
        "덕분에 재미있었어. 나 이제 할 일 하러 갈게.",
        "그럼 자료 준비해볼게. 나중에 연락하자, 안녕!",
        "네, 확인했습니다. 통화 마치겠습니다.",
        "저 이만 전화 끊을게요!",
        "고맙습니다. 다음에 다시 연락드리겠습니다.",
        "오늘 즐거웠어요! 저 이제 쉬러 갈게요.",
    ],
)
def test_terminal_farewells(message):
    assert has_explicit_farewell(message)


@pytest.mark.parametrize(
    "message",
    [
        "",
        "안녕!",
        "언제인가요. 네. 통화 마치겠습니다.",
        "내일 회의 장소가 어디예요. 통화 마치겠습니다.",
        "회의 시간을 확인해 주시겠어요. 통화 마치겠습니다.",
        "장소를 알려주세요. 감사합니다. 통화 마치겠습니다.",
        "담배 너무 피웠어. 이제 끊을게.",
        "커피를 많이 마셨어. 이만 끊을게.",
        "내일 회의 장소를 알려주세요. 이만 통화 마치겠습니다.",
        "언제 되나요. 감사합니다. 이만 끊겠습니다.",
        "서류 확인 부탁드립니다. 통화 마치겠습니다.",
        "고마워.",
        "일정 먼저 확인할게. 내일 다시 연락할게.",
        "나중에 연락하자.",
        "고마워. 동생한테 이따 또 연락할게.",
        "나 이제 할 일 하러 갈게.",
        "이제 끊지 않을게.",
        "이제 좀 쉬고 싶어서 끊을게라는 뜻은 아니야.",
        "이제 쉬고 싶어서 게임을 끊을게.",
        "고마워, 그런데 계속 얘기하자. 내일 다시 연락할게.",
        "나 이제 안 끊을게.",
        "전화 끊을게라는 말은 안 할게.",
        "고마워. 이따 또 연락할게. 그런데 오늘 몇 시에 만나?",
        "이제 끊을게. 잠깐, 할 말 더 있어.",
        "이제 끊을게?",
        "주소 알려줄래？ 이만 끊을게.",
        "친구가 말했어. ‘이제 끊을게.’",
        "이렇게 말하면 돼. “이제 끊을게.",
        "나 이제 담배 끊을게.",
        "이제 끊을게라고 말해도 될까?",
        "통화는 이만 마치지 말자.",
    ],
)
def test_ambiguous_or_nonfinal_turns_stay_with_the_model(message):
    assert not has_explicit_farewell(message)


def test_omitted_object_in_context():
    prior = "담배는 언제 끊을 거야?"
    assert not has_explicit_farewell("응. 이제 끊을게.", prior_turn=prior)
    assert not has_explicit_farewell("이제 끊을게.", prior_turn=prior)
    assert has_explicit_farewell("응. 이제 전화 끊을게.", prior_turn=prior)


@pytest.mark.parametrize("prior", ["그럼 통화는 여기서 마칠까?", "그래, 이제 전화 끊어도 돼."])
def test_prior_call_farewell(prior):
    assert has_explicit_farewell("응. 이제 끊을게.", prior_turn=prior)
    assert not has_explicit_farewell("응. 이제 끊을게.", prior_turn=prior + " 담배는 언제 끊어?")
