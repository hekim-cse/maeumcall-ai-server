# API 사용과 상태 전달

필드별 명세는 [API 계약](../api-contract.md), 실행 중인 서버의 OpenAPI는 `/docs`에서 확인한다.

## 통화 시작과 다음 턴

`POST /call/setup`은 등록된 시나리오와 통화 방향, 첫 발화를 반환한다. 이후 `/chat`에 현재 사용자 발화와 완료된 이력을 보낸다. 성공 응답의 `conversationState`와 `scenarioState`를 다음 요청에 함께 전달한다. 실패 응답으로 앱의 상태나 이력을 덮어쓰지 않는다.

[병원 예약의 첫 요청과 전체 응답](../api-contract.md#post-chat)에서 진료과와 날짜를 받으면 서버는 시각을 묻는다. 아래 코드는 Python 3.11 표준 라이브러리로 첫 응답을 다음 요청에 연결한다. 로컬에서 [상세 업무 모델](../setup/README.md)을 활성화한 뒤 실행한다.

```python
import json
from urllib.request import Request, urlopen


def chat(payload):
    req = Request(
        "http://127.0.0.1:8000/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=120) as response:
        return json.load(response)


call = {"category": "예약", "title": "병원 예약", "description": "병원 진료 예약 전화 상황"}
message = "내일 내과 진료 예약 가능할까요?"
first = chat(dict(call, userMessage=message, turns=[]))
print(first["response"])
if not first["shouldEndCall"] and first["conversationState"] == "asking_time":
    second = chat(
        dict(
            call,
            userMessage="오후 3시로 부탁드려요.",
            conversationState=first["conversationState"],
            scenarioState=first["scenarioState"],
            turns=[
                {"role": "user", "text": message},
                {"role": "assistant", "text": first["response"]},
            ],
        )
    )
    print(second["conversationState"], second["response"])
```

현재 발화는 `userMessage`에만 넣는다. `turns`에는 앞서 완료한 대화를 순서대로 담고 `history`와 함께 보내지 않는다. 상태의 공란 키도 삭제하지 않는다. `shouldEndCall`이 참이면 요청을 중단한다.

## 기능별 경계

- 대화 준비와 진행은 `routes/call_routes.py`, `routes/chat_routes.py`가 담당한다.
- 추천·표현 개선은 [추천 API](../../routes/suggest_routes.py)를 사용한다.
- 음성 분석과 사용자 기준선은 [음성 API](../../routes/voice_routes.py)를 사용한다.
- 배역 합성과 WAV는 [TTS API](../../routes/tts_routes.py)를 사용한다.
- 사용자 인증과 소유권은 [인증 설계](../architecture/auth_identity_boundary.md)를 따른다.

## 오류와 실행 상태

미등록 시나리오와 요청 타입 오류는 422, 종료된 통화 재요청은 409다. 모델 미설정, 실행 실패와 출력 계약 실패는 [오류 타입](../../llm/errors.py)으로 구분한다.

`GET /health`는 프로세스 응답, `/health/ready`는 구성요소 준비 상태, `/metrics`는 실행 지표를 제공한다.

[실행 안내](../setup/README.md) · [상세 계약](../api-contract.md) · [문서 안내](../README.md)
