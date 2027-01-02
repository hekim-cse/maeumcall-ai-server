# MaeumCall AI Server

전화가 부담스러운 사용자가 예약, 문의, 가족과의 대화를 연습하는 마음콜의 AI 서버입니다.
Flutter 앱에서 전달한 발화를 분석해 대화 상태와 추천 답변을 반환하고, 음성 분석과 배역별 합성을 제공합니다.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![LangGraph](https://img.shields.io/badge/LangGraph-143D60) ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white) ![Kanana](https://img.shields.io/badge/Kanana-1.5-FFD21E) ![Qwen3-TTS](https://img.shields.io/badge/Qwen3--TTS-0.6B-FF6F00) [![Offline CI](https://github.com/hekim-cse/maeumcall-ai-server/actions/workflows/test-fast.yml/badge.svg?branch=main)](https://github.com/hekim-cse/maeumcall-ai-server/actions/workflows/test-fast.yml)

[실행](#빠른-실행) · [API](docs/api/README.md) · [설계](docs/architecture/README.md) · [검증](docs/evaluation/README.md) · [기술 문서](docs/README.md)

<a id="1-프로젝트-소개"></a>

## 구현 범위

32개 시나리오를 두 방식으로 처리합니다. 예약·교수 상담·배달 등 16개 업무에서는 필요한 정보를 순서대로 수집하고 사용자의 확인을 받습니다. 가족·직장 대화 등 나머지 16개에서는 모델이 답변을 생성하고 서버가 대화를 이어갈지 종료할지 검증합니다.

<a id="2-핵심-기능"></a>

<a id="12-구현-결과-요약"></a>

## 핵심 구현과 성과

### 예약 가능 여부 조회와 최종 수락 구분

“오후 3시로 예약해 주세요”라는 요청은 통화 단계에 따라 의미가 달라집니다.
정보를 확인하는 단계에서는 입력한 시각과 대조해 조회만 시작합니다.
예약할 수 있다는 안내가 나온 뒤에는 제안한 시각과 일치해야 수락합니다.

기존에는 확인 요청을 잘못 분류해 조회가 시작되지 않거나 502가 발생했습니다.
병원·식당·미용실·스터디룸의 공통 처리 로직을 바꾼 뒤 네 대화에서 자동 검사를 통과한 턴이 **8/24에서 24/24**로 늘었습니다.

[확인 로직](services/flow/reservation/common/confirmation.py) · [회귀 테스트](tests/test_reservation_explicit_confirmation.py) · [실측 결과](docs/portfolio/release_gn_lookup.md) · [PR #243](https://github.com/hekim-cse/maeumcall-ai-server/pull/243)

### 새 정보와 기존값 정정 구분

이름만 말한 턴에서 모델이 기존 예약 날짜와 시술까지 바꾸는 문제가 있었습니다.
서버는 새 값과 정정할 값을 분리하고, 지원하는 필드는 발화에서 변경 근거를 확인합니다.
재배달 요청에서는 모델이 주문 정보를 반복해도 새로 말한 증빙 여부와 희망 조치를 보존합니다.

[필드 근거](llm/field_evidence.py) · [갱신 테스트](tests/test_flat_source_delta.py) · [첫 턴 분석](docs/portfolio/release_gn_source.md) · [PR #242](https://github.com/hekim-cse/maeumcall-ai-server/pull/242)

### 다중 음성 모델의 공통 API와 재사용

Qwen3-TTS, Bark Small, Voice Clone을 공통 공급자 인터페이스와 승인 배역표로 연결했습니다.
32개 시나리오의 음색 선택은 서버에서 관리하며 같은 공급자를 재사용하고 전환할 때 이전 모델을 해제합니다.
합성 요청을 인증하고 동시 실행을 제한하며, 출력은 24kHz WAV 계약으로 검증합니다.

[런타임](services/tts/service.py) · [수명 관리 테스트](tests/test_tts_runtime.py) · [선택 근거와 실행](docs/tts/README.md)

<a id="4-서버-구조"></a>

<a id="3-기술-스택"></a>
<a id="5-api-흐름"></a>
<a id="9-프로젝트-구조"></a>

## 시스템 구조

```mermaid
%%{init: {"theme": "neutral", "themeVariables": {"fontSize": "13px"}, "flowchart": {"nodeSpacing": 18, "rankSpacing": 24, "padding": 9, "useMaxWidth": true}}}%%
flowchart TB
    App["Flutter 앱"] --> API["FastAPI"]
    API --> Chat["대화 · LangGraph"]
    Chat --> State["행동 검증과 상태 전이"]
    API --> Voice["음성 분석"]
    Voice --> DB[("PostgreSQL")]
    API --> TTS["배역별 합성"]
    TTS --> WAV["WAV"]
```

[상태 관리와 구성 요소별 책임](docs/architecture/README.md)

<a id="7-langgraph-적용-구조"></a>

## 주요 설계 판단

- **출력 검증** — 502가 발생한 15개 요청을 재현했을 때 응답 30개 모두 JSON 파싱에 성공했습니다. 서버는 현재 상태에서 허용하는 행동과 필드 조합을 검사하고 오류에 맞춰 재시도를 제한합니다. [실패 분석](docs/portfolio/release_gn_contract.md) · [검증기](llm/structured_output.py) · [테스트](tests/test_turn_repair.py) · [PR #241](https://github.com/hekim-cse/maeumcall-ai-server/pull/241)
- **조회 결과 무효화** — 예약 날짜를 바꾸면 기존에 제시한 시각과 대안 목록을 지우고 새 조건으로 다시 조회합니다. [예약 상태 설계](docs/architecture/hospital_reservation_state_design.md)
- **A/S 안전 처리** — 확인된 위험 표현은 모델 호출 전에 처리하고, 다른 기기의 위험이나 가정형 질문과 구분합니다. [실패 주입 실험](docs/portfolio/release_p0_safety.md)
- **음성 기준선 저장** — 여러 요청이 같은 사용자의 샘플을 동시에 수정하지 않도록 행을 잠그고, 기준선 확정과 샘플 삭제를 한 트랜잭션으로 묶었습니다. [저장 설계](docs/architecture/voice_baseline_postgresql.md)

<a id="8-테스트-및-검증"></a>

## 전체 대화 회귀 결과

행동별 필드 검증과 후속 정보 수집을 개선하기 전후로 같은 개발 대화 32개를 실행했습니다.
로컬 Kanana 1.5 2.1B Instruct 2505를 Apple MPS FP16에서 사용했고, 등록형의 기본 OpenAI 호출도 평가 중에만 Kanana로 대체했습니다.

| 자동 검사 | 변경 전 | 변경 후 |
| --- | ---: | ---: |
| 모든 턴 통과 | 9/32 | **13/32** |
| 계획한 턴 중 통과 | 79/144 | 99/144 |
| 502 발생 / 시도 | 3/138 | 0/144 |
| 미실행 턴 | 6 | 0 |

지정 필드와 상태, 종료 조건을 검사했습니다. 과제 문의·배달 지연·통신 장애의 502는 해소됐지만, 19개 대화에서 한 턴 이상 자동 검사에 실패해 출시를 보류했습니다.

[502 원인과 재평가](docs/portfolio/release_gn_action_scope.md) · [평가 조건과 재현](docs/evaluation/README.md) · [실험 이력](docs/portfolio/evaluation_history.md)

<a id="10-실행-방법"></a>

<a id="6-main-api"></a>

## 빠른 실행

Python 3.11과 Docker Compose를 준비합니다. 아래 예시는 로컬 Kanana와 컨테이너의 PostgreSQL을 사용합니다.

```sh
./scripts/bootstrap_python.sh
source .venv/bin/activate
test -f .env || cp .env.example .env
# 아래 설치 안내에 따라 .env에 DB 접속 정보와 Kanana 설정 입력
python -m pip install -r requirements-ml.txt
docker compose up -d --wait postgres
alembic upgrade head
python -m uvicorn main:app --reload
```

[DB와 모델 설정](docs/setup/README.md)을 먼저 확인하세요. 상세 업무에는 `HF_LOCAL_MODEL_ENABLED=1`, 등록형에는 `OPENAI_API_KEY`가 필요합니다.
API 문서 `http://127.0.0.1:8000/docs`

```sh
curl -X POST http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"category":"예약","title":"병원 예약","description":"진료 예약 연습","userMessage":"내일 내과 진료 예약 가능할까요?","turns":[]}'
```

진료과와 날짜를 인식했을 때의 응답 일부입니다.

```json
{
  "response": "내일 예약으로 확인했습니다. 원하시는 시간대를 말씀해주시겠어요?",
  "conversationState": "asking_time",
  "shouldEndCall": false
}
```

다음 요청에는 성공 응답의 `conversationState`와 `scenarioState` 전체를 함께 보냅니다. [전체 응답](docs/api-contract.md#응답) · [두 번째 요청](docs/api/README.md)

```sh
python -m pytest tests -m 'not integration' -q
python -m ruff check .
python -m ruff format --check .
```

실모델 평가와 결과 검산은 [재현 절차](docs/evaluation/README.md#테스트와-원장-검산)를 따릅니다.

<a id="11-문서"></a>

## 상세 기술 문서

[문서 안내](docs/README.md) · [시스템 설계](docs/architecture/README.md) · [API](docs/api/README.md) · [언어 모델](docs/llm/README.md) · [음성 합성](docs/tts/README.md) · [평가](docs/evaluation/README.md) · [문제 해결](docs/troubleshooting/README.md) · [설치](docs/setup/README.md)
