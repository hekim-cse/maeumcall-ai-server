<div align="center">

# MaeumCall AI Server

### 마음콜 고도화 프로젝트 · LangGraph 기반 AI 통화 시뮬레이션 서버

통화가 어려운 사용자가 실제 전화 상황을 연습할 수 있도록  
사용자 발화를 분석하고, 시나리오 상태를 관리하며,  
AI 응답과 추천 답변을 생성하는 서버입니다.

**현재 상태:** 모바일 시나리오 32개 서버 흐름 구현, 출시 검증 진행 중

<br/>

<img src="https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white"/>
<img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white"/>
<img src="https://img.shields.io/badge/LangGraph-1.2.11-143D60?style=for-the-badge"/>
<img src="https://img.shields.io/badge/Kanana_1.5-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black"/>
<img src="https://img.shields.io/badge/Qwen3--TTS_0.6B-FF6F00?style=for-the-badge&logo=huggingface&logoColor=white"/>
<a href="https://github.com/hekim-cse/maeumcall-ai-server/actions/workflows/test-fast.yml"><img src="https://github.com/hekim-cse/maeumcall-ai-server/actions/workflows/test-fast.yml/badge.svg?branch=main" alt="Offline CI"/></a>

<br/>
<br/>

</div>

[서버 실행](#10-실행-방법) | [API 계약](docs/api-contract.md) | [서버 구조](#4-서버-구조) | [검증 상태](#8-테스트-및-검증) | [문서 안내](#11-문서)

---

## 목차

1. [프로젝트 소개](#1-프로젝트-소개)
2. [핵심 기능](#2-핵심-기능)
3. [기술 스택](#3-기술-스택)
4. [서버 구조](#4-서버-구조)
5. [API 흐름](#5-api-흐름)
6. [Main API](#6-main-api)
7. [LangGraph 적용 구조](#7-langgraph-적용-구조)
8. [테스트 및 검증](#8-테스트-및-검증)
9. [프로젝트 구조](#9-프로젝트-구조)
10. [실행 방법](#10-실행-방법)
11. [문서](#11-문서)
12. [구현 결과 요약](#12-구현-결과-요약)

---

## 1. 프로젝트 소개

MaeumCall AI Server는 기존 마음콜 프로젝트를 상태 기반 AI 시스템으로 고도화한 통화 공포 완화 앱의 AI 서버입니다.

사용자가 통화 상황에서 말한 내용을 서버로 전달하면, 서버는 현재 시나리오 상태를 판단하고 다음 AI 응답을 생성합니다.

단순히 LLM에게 답변 생성을 맡기는 구조가 아니라, 상세 흐름 16개와 등록형 시나리오 흐름 16개를 LangGraph로 오케스트레이션합니다. 중앙 실행 레지스트리가 32개 시나리오를 상세·등록형 중 정확히 하나의 계약에 연결하며, 중복이나 미등록 조합을 명시적으로 차단합니다. 상세 그래프는 검증된 구조화 출력만 상태 전이에 사용하고, 확정된 서버 상태는 도메인 응답 정책으로 표현합니다. 모델 계약 위반은 제한 재시도 후 명시적 API 오류로 처리합니다.

모든 대화 응답에는 실제 외부 시스템에 영향을 주지 않는 시뮬레이션이라는 메타데이터를 포함합니다. 배달·시청·고객센터는 사용자 최종 확인 뒤 환불 승인, 안내 완료, A/S 접수 같은 모의 결과까지 진행하되 결과 문장에도 실제 반영이 없음을 명시합니다.

<p align="center">
  <img src="docs/assets/service_flow.png" width="75%" alt="Service Flow" />
</p>

<table>
  <tr>
    <td>
      <strong>🎯 핵심 목표</strong><br/>
      마음콜 AI Server는 사용자가 실제 전화 상황을 단계적으로 연습할 수 있도록
      <strong>사용자 발화 분석 → 상태 판단 → LLM 응답 생성 → 추천 답변 제공</strong>까지 이어지는
      대화형 통화 시뮬레이션 서버를 목표로 합니다.
    </td>
  </tr>
</table>

---

## 2. 핵심 기능

| 기능 | 설명 |
|---|---|
| 🧠 AI 처리 | 로컬 Kanana 1.5로 상세 시나리오 발화를 구조화하고 OpenAI로 자유 대화 턴 생성 |
| 🔁 LangGraph 상태 전이 | 시나리오별 대화 흐름을 상태 기반으로 관리 |
| 🧾 정보 추출 | 사용자 발화에서 시나리오 진행에 필요한 정보 추출 |
| 🗣 사용자 행동 분류 | 사용자 발화를 confirm, change_time, ask_other_time 등 user_action으로 변환 |
| 🛡 계약 검증 | JSON 형식, 필드 타입, 허용 action을 검증하고 위반 시 제한 재시도 |
| 🚨 명시적 장애 처리 | 모델 미설정·호출 실패·계약 위반을 타입이 있는 5xx 응답으로 전달 |
| 💬 추천 답변 생성 | 현재 상태에 맞는 recommendedReplies 반환 |
| 📦 상태 유지 | 시나리오 키와 스키마 버전이 포함된 scenarioState를 모바일이 보관하고 서버가 매 턴 검증 |
| 📞 통화 종료 제어 | shouldEndCall 값으로 종료 흐름 관리 |
| 🔐 기준선 식별자 보호 | 실제 사용자 ID 대신 비밀키 기반 HMAC 식별자로 음성 기준선 저장 |
| 🪪 사용자 소유권 검증 | 카카오 토큰을 서버에서 검증하고 Firebase ID token의 UID로 사용자 데이터 소유권 확정 |
| 🗄 트랜잭션 기준선 저장 | PostgreSQL 행 잠금과 트랜잭션으로 캘리브레이션 샘플·확정 기준선을 영속화 |
| 📈 실행 관측성 | LangGraph와 TTS의 성공·실패·latency를 개인정보 없는 Prometheus 지표로 노출 |
| 🔊 한국어 TTS | 32개 시나리오 배역을 Qwen3-TTS·Bark Small·Voice Clone의 인증된 24kHz WAV로 제공 |

---

## 3. 기술 스택

아래 이미지는 마음콜 AI Server 구현에 사용한 주요 기술 구성을 정리한 것입니다.

<p align="center">
  <img src="docs/assets/tech_stack.png" width="82%" alt="Tech Stack" />
</p>

### 기술 선택 이유

| 기술 | 선택 이유 |
|---|---|
| FastAPI | 비동기 API 서버 구현이 간단하고, `/chat` API처럼 요청/응답 구조가 명확한 서버를 빠르게 구성할 수 있기 때문에 사용했습니다. |
| Python 3.11 | CI와 로컬의 재현성을 맞추고 LangGraph·음성 분석 라이브러리의 검증된 조합을 유지하기 위해 기준 런타임으로 고정했습니다. |
| LangGraph | 단순 프롬프트 호출이 아니라, 예약 시나리오처럼 상태 전이가 필요한 대화 흐름을 명확하게 관리하기 위해 사용했습니다. |
| Kanana 1.5 Hugging Face | 한국어 사용자 발화를 도메인 필드와 action으로 구조화하는 로컬 NLU 경계를 구성하기 위해 사용했습니다. |
| Kiwi 0.23.2 | 조사·어미가 붙는 한국어를 공백이 아니라 형태소와 품사 기준으로 분석하고, 같은 단어의 활용형을 원형 단위로 집계하기 위해 사용했습니다. |
| Pytest | action parser, extractor, graph flow, routing 등 서버 내부 로직을 기능 단위로 검증하기 위해 사용했습니다. |
| Flutter | 실제 앱 클라이언트와 연동되는 구조를 고려해, 서버 응답이 모바일 화면에서 바로 사용될 수 있도록 설계했습니다. |
| JSON | Flutter와 FastAPI 간 데이터 교환 형식으로 사용하며, AI 응답뿐 아니라 상태값과 추천 답변을 함께 전달하기에 적합하다고 판단했습니다. |
| PostgreSQL 18 | 다중 프로세스에서도 사용자별 음성 기준선과 캘리브레이션 샘플을 트랜잭션으로 보존하기 위해 사용했습니다. |
| SQLAlchemy 2 + asyncpg | FastAPI 요청마다 독립 비동기 세션을 사용하고 연결 풀과 명시적 트랜잭션 경계를 관리하기 위해 사용했습니다. |
| Alembic | 운영 데이터베이스의 테이블과 제약조건 변경 이력을 코드와 함께 관리하기 위해 사용했습니다. |
| Prometheus Python Client | LangGraph 노드 지연 시간 분포와 재시도·계약 실패 횟수를 낮은 카디널리티 지표로 수집하기 위해 사용했습니다. |
| Firebase Admin SDK | 모바일이 보낸 Firebase ID token을 신뢰하기 전에 서버에서 서명·만료·프로젝트를 검증하고 UID를 소유권 기준으로 사용하기 위해 선택했습니다. |
| Qwen3-TTS 0.6B CustomVoice | Apache-2.0, 한국어, 9개 고정 음색, 로컬 실행을 지원하며 Apple MPS에서 실제 WAV 합성까지 검증해 선택했습니다. |

<table>
  <tr>
    <td>
      <strong>🧭 기술 선택 방향</strong><br/>
      마음콜 AI Server의 기술 선택 핵심은 단순히 LLM 응답을 생성하는 것이 아니라,
사용자의 발화에 따라 <strong>상태를 전이</strong>하고,
      현재 상황에 맞는 응답인지 <strong>검증</strong>한 뒤,
      안정적인 통화 연습 흐름을 이어갈 수 있도록 만드는 데 있습니다.
    </td>
  </tr>
</table>

---

## 4. 서버 구조

마음콜 AI Server는 사용자 발화를 입력받아 시나리오별 처리 흐름으로 분기하고, 현재 상태에 맞는 AI 응답을 생성하는 구조입니다.

이 섹션에서는 실제 요청 처리 순서보다, 서버 내부의 주요 구성 요소와 역할을 중심으로 설명합니다.

| 영역 | 역할 |
|---|---|
| 📱 Flutter App | 사용자 발화 입력, AI 응답과 추천 답변 표시 |
| 🔌 FastAPI `/chat` | 클라이언트 요청 수신 및 응답 반환 |
| 🚦 Scenario Router | category/title 기준으로 시나리오 처리 흐름 분기 |
| 🔁 LangGraph Flow | 시나리오별 conversationState 관리 |
| 🧾 Extractor | 사용자 발화에서 필요한 정보 추출 |
| 🗣 Action Parser | 사용자 발화를 user_action으로 분류 |
| 🧠 Response Generation | 상세 그래프의 도메인 응답 정책과 등록형 그래프의 구조화된 LLM 턴 생성 |
| 🛡 Contract Enforcement | 구조화 출력 검증, 제한 재시도, 명시적 오류 처리 |
| 💬 Recommended Replies | 현재 상태에 맞는 추천 답변 생성 |
| 🔊 TTS Provider | 고정 모델 리비전과 허용 음색으로 한국어 WAV 생성 |

<table>
  <tr>
    <td>
      <strong>💡 구조 핵심</strong><br/>
      서버는 <strong>요청 수신</strong>, <strong>시나리오 분기</strong>, <strong>상태 처리</strong>, 
      <strong>LLM 응답 생성</strong>, <strong>응답 검증</strong> 계층으로 나뉩니다.
      메인 서버는 공통 API 흐름을 담당하고, 세부 상태 전이는 각 시나리오별 LangGraph에서 관리합니다.
    </td>
  </tr>
</table>

---

## 5. API 흐름

`/chat` API는 사용자 발화와 현재 시나리오 상태를 입력받고, 다음 AI 응답과 갱신된 상태를 반환합니다.

아래 이미지는 클라이언트 요청부터 서버 내부 처리, 최종 응답 반환까지의 전체 흐름을 나타냅니다.

<p align="center">
  <img src="docs/assets/api_flow.png" width="82%" alt="API Flow" />
</p>

### 흐름에서 중요한 점

| 항목 | 설명 |
|---|---|
| 요청 기준 | Flutter는 완료된 `turns`와 직전 서버 응답의 `conversationState`, `scenarioState`를 전달 |
| 분기 기준 | 서버는 `category/title`의 등록 키를 기준으로 상세 그래프 또는 등록형 공통 그래프를 선택 |
| 상태 유지 | 서버는 다음 대화를 이어가기 위해 `conversationState`와 `scenarioState`를 함께 반환 |
| 추천 답변 | 현재 상태에서 사용자가 말하기 쉬운 문장을 `recommendedReplies`로 제공 |
| 종료 제어 | 통화가 끝나는 흐름에서는 `shouldEndCall` 값으로 프론트의 종료 처리를 제어 |

<table>
  <tr>
    <td>
      <strong>📌 API 흐름 핵심</strong><br/>
      `/chat` API는 단순히 응답 문장만 반환하지 않습니다.
      다음 발화에서 이어서 사용할 <strong>상태값</strong>과 <strong>추천 답변</strong>까지 함께 반환하여,
      사용자가 하나의 전화 상황을 자연스럽게 이어갈 수 있도록 합니다.
    </td>
  </tr>
</table>

---

## 6. Main API

### POST `/chat`

사용자 발화와 현재 시나리오 상태를 서버로 보내면, 서버는 다음 AI 응답과 갱신된 상태를 반환합니다.

요청 예시:

    {
      "category": "예약",
      "title": "식당 예약",
      "description": "식당 예약 전화 상황",
      "userMessage": "오늘 저녁 7시에 두 명 예약할 수 있나요?",
      "conversationState": "greeting",
      "scenarioState": {},
      "history": []
    }

응답 예시:

    {
      "response": "오늘 저녁 7시 두 분 예약으로 확인했습니다. 예약자 성함은 어떻게 남겨드릴까요?",
      "etiquetteTip": null,
      "recommendedReplies": [
        "김개굴 이름으로 예약해주세요.",
        "예약자는 김개굴입니다.",
        "다른 시간도 가능할까요?"
      ],
      "conversationState": "collecting_reservation_info",
      "shouldEndCall": false,
      "scenarioState": {
        "scenario_key": "예약:식당 예약",
        "state_version": 2,
        "intent": "reservation",
        "date": "오늘",
        "time": "저녁 7시",
        "party_size": "2명",
        "user_name": null,
        "conversation_state": "collecting_reservation_info"
      }
    }

자세한 API 계약은 [api-contract.md](docs/api-contract.md)를 참고합니다.

---

## 7. LangGraph 적용 구조

MaeumCall AI Server는 모든 시나리오를 단일 프롬프트로 처리하지 않습니다. 예약·교수님·배달·시청·고객센터 시나리오는 도메인별 상세 상태 그래프를 사용하고, 가족·친구·연인·회사 시나리오는 선언형 설정 기반 공통 그래프로 일관된 상태·종료·추천 답변을 관리합니다.

메인 README에서는 전체 적용 현황만 간단히 정리하고, 각 카테고리별 상세 설계는 별도 README에서 관리합니다.

| 카테고리 | LangGraph 적용 상태 | 상세 문서 |
|---|---|---|
| 📞 예약 | ✅ 도메인별 상세 그래프 4개 | [Reservation README](services/flow/reservation/README.md) |
| 🎓 교수님 | ✅ 도메인별 상세 그래프 3개 | [Professor README](services/flow/professor/README.md) |
| 🏢 회사 | ✅ 선언형 공통 그래프 4개 | [Flow README](services/flow/README.md) |
| 👪 가족 | ✅ 선언형 공통 그래프 3개 | [Flow README](services/flow/README.md) |
| 🧑‍🤝‍🧑 친구 | ✅ 선언형 공통 그래프 5개 | [Flow README](services/flow/README.md) |
| 💑 연인 | ✅ 선언형 공통 그래프 4개 | [Flow README](services/flow/README.md) |
| 🎧 고객센터 | ✅ 업무별 상세 그래프 3개 | [Flow README](services/flow/README.md) |
| 🛵 배달 | ✅ 업무별 상세 그래프 3개 | [Flow README](services/flow/README.md) |
| 🏛 시청 | ✅ 업무별 상세 그래프 3개 | [Flow README](services/flow/README.md) |

<table>
  <tr>
    <td>
      <strong>💡 문서화 원칙</strong><br/>
      메인 README는 프로젝트 전체 구조와 적용 현황만 요약합니다.
      시나리오별 상태 설계, 노드 구성, 테스트 결과, 트러블슈팅은
      각 카테고리 README에서 관리합니다.
    </td>
  </tr>
</table>

---

## 8. 테스트 및 검증

### 검증 범위

32개 모바일 시나리오(상세 16개, 등록형 16개)의 라우팅·상태 전이·API 계약을 검증합니다. 기본 테스트는 모델 경계를 고정 출력으로 대체하고 네트워크 없이 재현하며, 실제 모델·PostgreSQL 통합 검증은 별도로 실행합니다.

| 검증 영역 | 주요 내용 |
| --- | --- |
| 상태 및 정보 추출 | action 분류, 도메인 필드 추출, 재수집·확정·종료 |
| 구조화 출력 및 API 계약 | JSON·허용 action·필드 조합 검증, 제한 재시도와 명시적 오류 |
| 실행 환경 | 컨테이너, 데이터베이스, 인증·소유권, 음성 입력 안전성 |
| 벤치마크 관리 | 데이터 출처와 검수 원장, split·freeze 검증, AI 작성과 사람 작성 평가의 구분 |
| 정적 품질 | Ruff 검사 및 포맷 |

### 최근 확인된 CI

| 검사 | 결과 |
| --- | --- |
| 오프라인 pytest | 6,656개 통과, 29개 skip, 19개 deselected |
| core-container | 통과 |
| postgres-integration | 통과 |
| Ruff | 검사 및 형식 검사 통과 |

[PR #204의 2026-12-15 GitHub CI 실행](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/49369518498) 기준입니다. 위 수치는 당시 검증 기록이며 현재 테스트 총수 또는 실모델 정확도가 아닙니다. [명시적으로 허용한 일반 README·CHANGELOG·PR 템플릿·평가 이력 안내 문서](scripts/ci_selective.py)만 수정한 PR은 가벼운 문서 검증으로 분리합니다. 평가 정답·방법·생성 문서·코드 등 그 밖의 변경과 push는 전체 오프라인 테스트와 Ruff를 실행합니다. 문서 PR에도 필수 CI 상태는 유지합니다.

### 실모델 평가 및 출시 상태

**현재 출시 미승인입니다.** 개발 실험은 실제 적용과 분리해 기록합니다.

| 평가 | 확인된 결과 및 한계 |
| --- | --- |
| [상세 시나리오 기준선](docs/portfolio/release_dialogue_g1_baseline_result.md) | 정상 대화 목표 충족 0/16, 계약 실패 21/51 요청, 직접 위험 보호 2/4 |
| [등록형 시나리오 비교](docs/portfolio/release_kanana_registered_dialogue_comparison.md) | 자동 상태·종료 전체 대화 일치 4/16→11/16, 별도 의미 검토 완전 충족 0/16. 운영 미적용 |
| [A/S 안전 경로 비교](docs/portfolio/release_as_safety_route_result.md) | AS24 개발 평가. 위험 안내 누락 4/8 → 2/8, 오경고 4/12 → 2/12, 2턴 502 15/24 → 6/24. 첫 턴 오경고 6/24와 제품명 일치 0/24로 운영 적용 보류 |
| [A/S 첫 턴 비교](docs/portfolio/release_as_first_turn_result.md) | FP24 개발 평가. 결합 조건에서 제품명 20/20, 안전 공란 16/16, 위험 누락 0/4, 502 0/24. AS01·13 보호 복구. 미입력 필드 생성과 P95 9.72초로 운영 적용 보류 |
| [A/S 첫 턴 필드 근거 검증](docs/portfolio/release_as_first_turn_evidence_result.md) | EG24 개발 평가. 기준 → 결합에서 조기 확인 4/16 → 0/16, 정상 전이 13/24 → 19/24. 관측 17건의 오갱신 31/119 → 5/119필드, 명시값 누락 10/67 → 2/67. 502는 3/24로 유지돼 운영 적용 보류 |
| [A/S 첫 턴 계약 복구](docs/portfolio/release_as_first_turn_contract_result.md) | KC24 개발 평가. 누락 키 복구로 502 4/24 → 2/24, 정상 전이 18/24 → 20/24. 공통 관측 16건의 오갱신과 누락은 동일. 접수 방식 코드 오류 복구는 EG09 재생에서만 확인 |
| [상담원 검토 문의와 요청 구분](docs/portfolio/release_as_agent_result.md) | AQ24 개발 평가. 검토 요청 반영 1/8 → 8/8, 오승인 0/12 유지, 명시값 누락 11/57 → 4/57. 정상 전이는 22/24로 동일. 빈 필드 복구 효과는 KC15·16 재생에서 확인 |
| [A/S 첫 턴 정보 누락 원인 분리](docs/portfolio/release_as_field_loss_result.md) | LF24 개발 평가 8조건. 정상 전이 14/24 → 22/24, 관측 명시값 누락 19/111 → 4/111. 502와 위험 오경고 각 1건 잔존 |
| [A/S 오경고와 접수 방식 복구](docs/portfolio/release_as_recovery_result.md) | LR32 첫 턴 개발 평가. 정상 전이 24/32 → 27/32, 공통 관측 오경고 2/20 → 0/20, 502 6/32 → 5/32. 제품명 오갱신 1건 잔존 |
| [운영 경로 통합과 32개 시나리오 재평가](docs/portfolio/release_as_intake_integration.md) | A/S 첫 턴 개발 대조군 정상 전이 19/32 → 29/32. 전체 정상 대화 자동 통과 4/32 유지, 직접 위험 보호 2/4로 출시 보류. 등록형은 평가 중 Kanana로 대체 |
| [공통 출력 복구와 안전 경로 재평가](docs/portfolio/release_shared_recovery.md) | 동일 개발 평가에서 정상 대화 자동 통과 4/32 → 11/32, 502 32/86 → 17/110, 직접 위험 보호 2/4 → 4/4. 상세 업무 0/16과 RS06 미확인으로 출시 보류 |
| [예약 조회와 수락 분리](docs/portfolio/release_gn_lookup.md) | 예약 턴 8/24 → 24/24, 일반 대화 자동 통과 4/32 → 9/32. 502 3건과 미실행 6턴이 남아 출시 보류 |
| [원문 근거와 최초 상태 오류](docs/portfolio/release_gn_source.md) | 상세 첫 턴 필드 일치 51/76 → 68/76, 상태 13/16 → 16/16. GN32 전체 대화 자동 통과 3/32 → 4/32, 502 7건 잔존. 개발 회귀로 출시 보류 |
| [상세 업무 502 재현과 공통 재시도](docs/portfolio/release_gn_contract.md) | GN32에서 502 15/95 → 9/121, 미실행 49 → 23턴. 대화 자동 통과 3/32, 별도 안전 8/8 유지. 출시 보류 |
| [병합 후 32개 시나리오 회귀](docs/portfolio/release_hq.md#병합-후-32개-시나리오-회귀) | 일반 대화 자동 통과 3/32, 안전 대화 8/8. 상세 업무 502 15건과 미실행 49턴으로 출시 보류 |
| [A/S 가정형 문의와 위험 구분](docs/portfolio/release_hq.md) | 개발 대조 HQ24에서 문의 적합 0/10 → 10/10, 보호 도달 3/10 → 10/10. 기존 실패 5건도 응답 확인. 개선 후 서버 단독 처리 |
| [A/S 위험 진술 선행 보호](docs/portfolio/release_p0_safety.md) | 개발 대조 P24에서 보호 0/8 → 8/8. 기존 위험 8건은 전부 미확인. 변경 후 서버 단독 처리, 오경고 0/12. 출시 보류 |
| [신규 대화 40개 비교](docs/portfolio/release_fresh_gn.md) | 정상 대화 자동 통과 7/32 → 3/32. 등록형 재시도 감소, 종료 판단 악화. 직접 보호 0/4로 출시 보류 |
| [등록형 JSON 출력과 통화 종료](docs/portfolio/release_registered_dialogue.md) | 고정 개발 대화 자동 통과 27/32 → 32/32, 502 1/155 → 0/156. 등록형 종료 16턴은 서버 처리. RD31 시각 불일치로 출시 보류 |
| [상세 업무 후속 턴과 안전 부정 검증](docs/portfolio/release_followup_contracts.md) | 기존 개발 대화 자동 통과 11/32 → 27/32, 상세 16/16. RS06 일반 수집 유지. 상세 92턴 중 65턴은 서버 단독 처리. 등록형 5개 실패로 출시 보류 |
| [예약 필드 단위 선택적 보류](docs/portfolio/release_reservation_selective_result.md) | 사용자 검수 개발 대조군 PS24: 필드 마스킹으로 유지 오갱신 25→16/84(36% 감소), 확정 정보 전달 21/24 유지. 전체 정확 일치 8→10/24이며 운영 미승인 |
| [예약 필드 역할과 확정 표현 비교](docs/portfolio/release_reservation_role_commitment_result.md) | 사용자 검수 RC16 고정 후보에서 오승인 16→13/16, 정확 승인 8/8 유지. 정확 보류 1/8로 사전 기준 미달 |
| [예약 후보별 근거 선택](docs/portfolio/release_reservation_candidate_evidence_result.md) | EV16 고정 후보에서 두 근거 선택 시 오승인 14→16/16, 역할 근거 10/24·확정 근거 3/16 정확. 운영 적용 보류 |
| [예약 근거 순서와 공란 표기 비교](docs/portfolio/release_reservation_evidence_order_result.md) | ON16에서 목록 역순에 따라 ID 1 선택 감소. ‘근거 없음’ 표기에서 오승인 15→1/16, 정확 승인 8→2·1/8로 운영 적용 보류 |
| [예약 4개 시나리오 필드 재확인](docs/portfolio/release_reservation_multiturn_reconfirm_result.md) | MU12 기존 Kanana, 전체 턴 상태 성공 4/12 → 4/12, 첫 턴 오갱신 2/8 → 1/8, 필드 재확인 0/4 → 3/4. 운영 적용 보류 |
| [예약 정정과 필드 근거 검증](docs/portfolio/release_reservation_transition_evidence_result.md) | TC12 현재·전이·근거·결합 비교. 502 2/19 / 2/19 / 2/19 / 2/19, 정정 9/12 / 9/12 / 9/12 / 9/12, 전체 턴 성공 5/12 / 5/12 / 9/12 / 9/12. 개발 평가 |
| [예약 계약 복구와 구절 선택](docs/portfolio/release_reservation_contract_recovery_result.md) | XR16 현재·복구·구절·결합 비교. 502 2/20 / 1/20 / 2/20 / 1/20, 정정 13/16 / 13/16 / 14/16 / 15/16, 전체 턴 성공 2/16 / 2/16 / 2/16 / 3/16. 개발 평가 |
| [예약 앞 문장 참조와 필드 근거](docs/portfolio/release_reservation_cross_sentence_result.md) | CS24 기준·참조·근거·결합 비교. 502 2/28 / 0/28 / 2/28 / 0/28, 정정 14/20 / 16/20 / 7/20 / 13/20, 전체 턴 성공 9/24 / 15/24 / 11/24 / 17/24. 개발 평가 |
| [명시적 예약 정정과 담당자 호칭](docs/portfolio/release_reservation_correction_honorific_result.md) | EC·EH 예약 개발 평가. 결합 조건에서 정정 0/12 → 9/12, 담당자 저장값 정확 일치 3/6 → 6/6, 대화 성공 6/22 → 18/22. 502는 조건마다 3/25 |
| [예약 시각 정정과 대안 선택 계약](docs/portfolio/release_reservation_time_contract_result.md) | RT20 4조건 개발 평가. 결합 조건 502 7/23 → 4/24, 시간 정정 9/12 → 10/12. 보류 오갱신 4/8, 대안 0/4. 이전 EC 502 3건은 저장 응답 재생에서 200으로 복구 |
| [예약 대안 선택과 철회 검증](docs/portfolio/release_reservation_alternative_selection_result.md) | AT24 개발 평가. 서버 검증·복구만 적용해 대안 선택 2/12 → 12/12, 502 16/25 → 2/28. RT 502 네 건은 저장 응답 재생에서 200으로 복구 |
| [목록 밖 예약 시각 문의의 intent 복구](docs/portfolio/release_reservation_other_time_intent_result.md) | OT24 개발 평가. 목록 밖 정상 전이 6/8 → 7/8, 502 7/24 → 6/24. AT03·04는 저장 응답 재생에서 200으로 복구 |
| [예약 시각 확인·철회 재문의 전이](docs/portfolio/release_reservation_reask_hold_result.md) | QH24 개발 평가. 정상 전이 15/24 → 21/24, 잘못된 재문의(관측) 6/13 → 0/13, 실제 문의·수락 8/8 유지, 502 3/24 유지 |
| [병원 예약 확인·철회 의도 오류 복구](docs/portfolio/release_reservation_hospital_502_result.md) | HZ18 개발 평가. 502 7/18 → 5/18(병원 6/12 → 4/12), 실제 문의 3/5·수락 2/4 유지. 기존 QH·OT 실패 4건은 저장 응답 재생에서 502 → 200 |
| [예약 시간 문의 철회 처리](docs/portfolio/release_reservation_inquiry_withdrawal_result.md) | HW24 개발 평가. 철회 오갱신(상태 관측) 2/2 → 0/2, 정상 문의 5/12·수락 1/6·502 9/24 유지. 철회 4건 중 2건은 양쪽 모두 502 |
| [예약 502 원인별 복구](docs/portfolio/release_reservation_validation_failures_result.md) | VF24 개발 평가. 502 7/24 → 3/24, 정상 문의 3/12 → 7/12, 수락 3/4 유지. HZ·HW 저장 502 13건은 결합 조건에서 모두 복구 |
| [예약 행동 복구와 문의 철회](docs/portfolio/release_reservation_action_withdrawal_result.md) | VR24 개발 평가. 502 12/24 → 8/24, 정상 전이 6/24 → 15/24, 철회 보존 1/8 → 8/8. VF 실패 4건은 결합 조건에서 저장 응답 재생 일치 |
| [예약 문의 근거와 행동·필드 충돌 복구](docs/portfolio/release_reservation_inquiry_recovery_result.md) | RQ24 개발 평가. 502 10/24 → 5/24, 정상 문의 5/12 → 10/12, 수락·철회 보존 각 4/6 유지. VR 502 8건 중 7건은 저장 응답 재생에서 복구 |
| [예약 문의·수락·철회 범위](docs/portfolio/release_reservation_final_scope_result.md) | FS24 개발 평가. 정상 전이 11/24 → 21/24, 502 5/24 → 2/24, 철회 보존 4/6 → 6/6. RQ 실패 6건은 저장 응답 재생에서 복구 |

A/S 안전과 예약 성능의 실험별 수치·비교 조건·의사결정 및 이전 검증 기록은 **[모델 평가 및 검증 이력](docs/portfolio/evaluation_history.md)**에서 확인할 수 있습니다. AI 작성·사용자 검수 개발 평가를 실제 사용자 전체 정확도나 공식 출시 성과로 일반화하지 않습니다. 출시 기준은 [평가 계획](docs/portfolio/release_dialogue_evaluation_plan.md)과 [열린 이슈 #193](https://github.com/hekim-cse/maeumcall-ai-server/issues/193)에서 관리합니다.

---

## 9. 프로젝트 구조

    maeumcall-ai-server/
    ├── core/
    ├── data/
    │   ├── prompts/
    │   └── scenario/
    ├── docs/
    │   └── assets/
    ├── evals/
    ├── experiments/
    ├── llm/
    ├── routes/
    ├── schemas/
    ├── scripts/
    ├── services/
    │   ├── tts/
    │   └── flow/
    │       ├── common/
    │       ├── scenario/
    │       ├── professor/
    │       └── reservation/
    ├── tests/
    ├── main.py
    └── README.md

### 주요 디렉터리

| 경로 | 설명 |
|---|---|
| `core/` | 설정, 인증, 데이터베이스, 관측성 등 공통 운영 경계 |
| `routes/` | 채팅, 통화 설정, 인증, 음성 등 FastAPI 엔드포인트 |
| `schemas/` | 요청/응답 데이터 모델 |
| `services/praat_voice_analysis.py` | Praat 기반 음성 특징 추출 |
| `services/flow/registry.py` | 32개 시나리오의 상세·등록형 LangGraph 실행 계약과 단일 디스패처 |
| `services/flow/scenario/` | 가족·친구·연인·회사 16개 등록 시나리오의 구조화된 턴 생성 LangGraph |
| `services/flow/service_workflow/` | 배달·시청·고객센터 상세 그래프의 엄격한 필드·분기·확인 실행 엔진 |
| `services/flow/delivery/`, `cityhall/`, `support/` | 9개 업무 시나리오의 독립 필드·상태·분기 계약 |
| `services/flow/professor/` | 교수님 시나리오 3개의 상세 LangGraph |
| `services/flow/reservation/` | 예약 시나리오 4개의 상세 LangGraph |
| `services/tts/` | 배역 버전, Qwen·Bark·Voice Clone 모델 전환, 장치·자산 검증과 직렬 WAV 합성 경계 |
| `llm/` | LLM provider, prompt builder, 구조화 출력 계약과 오류 타입 |
| `data/scenario/` | 시나리오 샘플 데이터 |
| `data/prompts/` | 시나리오별 프롬프트 데이터 |
| `experiments/` | 모델과 규칙을 비교하는 실험 코드와 전용 환경 |
| `evals/` | 고정 평가 입력과 재현 가능한 결과 |
| `scripts/` | 호스트에서 실행하는 운영 데이터 이관과 평가 명령 |
| `tests/` | 단위 테스트 및 통합 테스트 |

---

## 10. 실행 방법

### 10-1. Python 3.11 개발 환경 구성

`.python-version`을 단일 버전 기준으로 사용합니다. Python 3.11 설치 후 저장소의 구성 스크립트를 실행합니다.

```bash
# macOS Homebrew 예시
brew install python@3.11

./scripts/bootstrap_python.sh
```

다른 운영체제에서는 `python3.11` 명령을 제공하도록 Python 3.11을 설치한 뒤 같은 스크립트를 실행합니다. 기존 `.venv`가 다른 Python 버전이면 스크립트는 덮어쓰지 않고 중단합니다.

### 10-2. 가상환경 활성화

```bash
source .venv/bin/activate
```

### 10-3. 선택 의존성 설치

기본 서버·개발·테스트 의존성은 구성 스크립트가 설치합니다. 로컬 Kanana 모델이나 TTS가 필요한 경우에만 선택 의존성을 추가합니다.

로컬 Kanana 실행 의존성(선택):

```bash
python -m pip install -r requirements-ml.txt
cp .env.example .env
# .env에서 HF_LOCAL_MODEL_ENABLED=1 설정
# 최초 다운로드 후 HF_LOCAL_FILES_ONLY=1로 전환 권장
```

로컬 다중 TTS 실행 의존성(선택):

```bash
# macOS. 다른 운영체제에서도 SoX 실행 파일을 먼저 설치합니다.
brew install sox
python -m pip install -r requirements-tts.txt
cp .env.example .env
# Apple Silicon 검증값: TTS_ENABLED=1, TTS_DEVICE=mps, TTS_DTYPE=bfloat16
# 고정 리비전을 내려받은 뒤 TTS_LOCAL_FILES_ONLY=1 유지
# 엄마 배역은 승인 manifest와 safetensors가 있는 저장소 밖 절대 경로를
# TTS_VOICE_CLONE_MANIFEST_PATH에 지정
```

9개 음색을 같은 문장으로 비교하려면 기존 WAV가 없는 절대 경로를 지정합니다. 결과 WAV는 Git에 넣지 않고 manifest의 모델 리비전과 SHA-256으로 식별합니다.

```bash
python -m scripts.generate_tts_auditions \
  --output-dir /absolute/path/to/voice-auditions \
  --device mps \
  --dtype bfloat16 \
  --allow-network
```

첫 생성 이후에는 `--allow-network`를 제거해 고정 리비전의 로컬 캐시만 사용합니다. Apple MPS는 FlashAttention을 지원하지 않으므로 코드가 명시적으로 PyTorch eager attention 경로를 사용합니다.

### 10-4. PostgreSQL 시작과 스키마 적용

`.env.example`을 기준으로 실제 로컬 설정과 `DATABASE_URL`을 `.env`에 지정한 뒤 실행합니다. 사용자 인증 기능에는 `KAKAO_APP_ID`, `FIREBASE_PROJECT_ID`, 32바이트 이상의 별도 인증용 HMAC 비밀값, Firebase Admin 자격 증명이 필요합니다. 비밀값은 환경 변수에 직접 넣거나 `AUTH_SUBJECT_HMAC_SECRET_FILE`·`BASELINE_ID_HMAC_SECRET_FILE`에 저장소 밖 절대 경로를 지정하며, 같은 비밀값의 두 방식을 동시에 설정하지 않습니다. 로컬 파일은 소유자만 읽을 수 있도록 권한을 제한하고, 인증용 HMAC 비밀값은 음성 기준선 식별자 비밀값과 분리합니다.

```bash
docker compose up -d postgres
alembic upgrade head
```

기존 HMAC 가명화 JSON 기준선이 있다면 스키마 적용 후 이관합니다.
기본 실행은 파일 전체를 검증하는 `dry-run`이며 PostgreSQL을 변경하지 않습니다. 검증 결과를
확인한 뒤에만 `--apply`를 지정합니다. 실제 이관은 전체 항목을 하나의 트랜잭션으로 저장하므로
중간 항목에서 실패하면 앞서 처리한 항목도 모두 원래 상태로 돌아갑니다.

```bash
python -m scripts.migrate_baseline_json /secure/path/baseline_db.json
python -m scripts.migrate_baseline_json /secure/path/baseline_db.json --apply
```

기존 Firestore `users/{Kakao ID}` 문서는 새 보안 규칙을 배포하기 전에 내부 UID로 이관합니다. 대상 파일은 저장소 밖의 제한된 경로에 두며 `kakao_subjects` 배열만 포함합니다. 기본 실행은 읽기 전용 dry-run이고, 충돌이 없음을 확인한 뒤에만 `--apply`를 사용합니다.

```bash
python -m scripts.migrate_firestore_user_documents /secure/path/users.identity-migration.json
python -m scripts.migrate_firestore_user_documents /secure/path/users.identity-migration.json --apply
```

이관 명령은 대상 문서가 이미 다른 내용으로 존재하면 덮어쓰지 않고 중단합니다. 로그에는 원래 카카오 식별값을 남기지 않습니다.

### 10-5. 서버 실행

```bash
python -m uvicorn main:app --reload
```

또는 이식 가능한 실행 스크립트를 사용할 수 있습니다.

```bash
./run_server.sh --reload
```

로컬 실행 스크립트의 기본 포트는 8000이다.

### 10-6. Docker 핵심 실행 환경

`.env.example`을 기준으로 URL-safe `POSTGRES_PASSWORD`와 서버 설정을 준비한 뒤 PostgreSQL, 일회성 Alembic 마이그레이션, API를 순서대로 실행한다.

```bash
docker compose up --build --detach
docker compose ps --all
```

Docker API는 `http://127.0.0.1:8001`을 사용한다. 현재 `core-runtime`은 대용량 로컬 NLU·TTS 패키지와 모델 자산을 포함하지 않으며 Compose에서 두 기능을 명시적으로 비활성화한다. 따라서 `/health`는 200이지만 `/health/ready`는 `local_nlu` 미준비를 503으로 공개한다. 모델 실행 계층을 검증하기 전에는 이 이미지를 완전한 운영 준비 상태로 간주하지 않는다.

사용이 끝나면 영속 PostgreSQL 볼륨을 보존한 채 컨테이너를 중지한다.

```bash
docker compose down
```

구성 원리, 보안 제한, Alembic 실행 순서와 CI 검증은 [AI 서버 컨테이너 실행 경계](docs/architecture/container_runtime.md)에 정리했다.

### 10-7. 테스트

```bash
# 네트워크 없이 재현 가능한 기본 검증
python -m pytest -q

# 로컬 모델을 포함한 수동 통합 검증
HF_LOCAL_MODEL_ENABLED=1 HF_LOCAL_FILES_ONLY=0 \
  python -m pytest -m "integration and not postgres" tests/integration -v

# 실제 PostgreSQL 저장소 통합 검증
TEST_DATABASE_URL="$DATABASE_URL" \
  python -m pytest -m postgres tests/integration -v
```

GitHub Actions의 `test-postgres`는 pull request와 `main`·`develop` push마다 격리된
PostgreSQL 18.6 서비스를 생성합니다. 이 작업은 `upgrade → 스키마 차이 검사 → downgrade →
upgrade` 순서로 Alembic 이력을 왕복 검증한 뒤 실제 저장·동시 쓰기·일괄 이관 롤백 테스트를
실행하고, 작업 종료 시 CI 서비스와 데이터를 함께 폐기합니다.

`test-container`는 같은 이벤트에서 Python 3.11 이미지 빌드, 비루트 실행, PostgreSQL 상태 점검, 일회성 Alembic 적용, 핵심 API HTTP 계약을 실제 Compose 환경으로 검증한다.

### 10-8. 접속 주소

기본 실행 주소:

```text
http://127.0.0.1:8000
```

API 문서:

```text
http://127.0.0.1:8000/docs
```

Docker Compose 실행 주소는 `http://127.0.0.1:8001`, API 문서는 `http://127.0.0.1:8001/docs`다.

---


## 11. 문서

| 문서 | 설명 |
|---|---|
| 🧾 [CHANGELOG.md](CHANGELOG.md) | 버전별 주요 기능·수정·보안 변경 기록 |
| 📡 [api-contract.md](docs/api-contract.md) | Flutter 연동용 `/chat` API 요청/응답 계약 |
| 🪪 [사용자 인증·소유권 경계](docs/architecture/auth_identity_boundary.md) | 카카오 검증, Firebase 세션 교환, HMAC 가명화, Firestore 이관 절차와 Q&A |
| 🧭 [LangGraph 상태 책임 ADR](docs/architecture/langgraph_call_flow_design.md) | 클라이언트 소유 상태, 버전 계약, 영속 checkpointer 전환 조건 |
| 📞 [Reservation LangGraph README](services/flow/reservation/README.md) | 예약 카테고리 LangGraph 통합 설계, 시나리오별 구현 요약, 테스트 결과 |
| 🎓 [Professor LangGraph README](services/flow/professor/README.md) | 교수님 카테고리 LangGraph 통합 설계, 면담 예약/과제 문의/결석 사유 전달 구현 요약, 테스트 결과 |
| 📚 [학습 가이드](docs/learning-guide.md) | 기술 선택과 구현 원칙을 질문·답 형식으로 설명 |
| 🗄 [음성 기준선 PostgreSQL 설계](docs/architecture/voice_baseline_postgresql.md) | 테이블, 행 잠금, 트랜잭션, JSON 이관 절차와 용어 설명 |
| 🐳 [AI 서버 컨테이너 실행 경계](docs/architecture/container_runtime.md) | Python 3.11 이미지, 비루트 보안, PostgreSQL→Alembic→API 순서와 컨테이너 CI |
| 📈 [LangGraph 관측성 설계](docs/architecture/langgraph_observability.md) | 노드 latency, 재시도, 계약 실패 지표, PromQL과 용어 설명 |
| 🧪 [구조화 NLU 모델 평가](evals/structured_nlu/README.md) | 16개 상세 그래프의 상태-행동 계약, 평가 데이터 작성·검수·실행 방법 |
| 🔬 [모델 평가 및 검증 이력](docs/portfolio/evaluation_history.md) | 내부 평가, 안전 및 예약 실험별 상세 결과와 근거 링크 |
| 🔊 [TTS 배역·공급자 경계](docs/architecture/tts_provider_boundary.md) | 배역 버전 2, Qwen·Bark·Voice Clone 모델 전환, 인증된 합성 API와 운영 제약 |
| 🎚️ [AI Hub 다화자 음향 기준](docs/architecture/tts_voice_reference_data.md) | 50·60대 여성 55명의 익명 집계, 균형 표본, 개인정보·라이선스 경계와 엄마 음성 선정 기준 |

---


## 12. 구현 결과 요약

| 구분 | 결과 |
|---|---|
| 서버 구조 | FastAPI 기반 `/chat` API 구성 |
| LLM 연동 | 상세 16개 로컬 Kanana 1.5 구조화 추출, 등록형 16개 OpenAI 턴 생성. 모델 변경 실험은 운영과 분리 |
| 상태 관리 | LangGraph 기반 conversationState 관리 구조 도입 |
| 적용 시나리오 | 모바일에 등록된 9개 카테고리·32개 시나리오 전체 적용 |
| 교수님 적용 범위 | 면담 예약, 과제 문의, 결석 사유 전달 |
| 응답 안정성 | 검증된 상태만 도메인 응답 정책으로 표현하고 모델 오류는 명시적으로 전달 |
| 시뮬레이션 경계 | 모든 응답에 외부 반영 없음 메타데이터를 제공하고 9개 업무 그래프는 확인 후 모의 처리 완료까지 전이 |
| 추천 답변 | 현재 상태에 맞는 recommendedReplies 생성 |
| 클라이언트 상태 유지 | 버전과 시나리오가 검증되는 scenarioState를 모바일이 보관·재전송 |
| 운영 경계 | 요청 ID, readiness 구성요소, 통일된 오류 envelope 제공 |
| 사용자 인증 | 카카오 access token 검증 후 가명 UID 기반 Firebase 세션을 발급하고 서버에서 데이터 소유권 검증 |
| 음성 데이터 영속성 | PostgreSQL 트랜잭션으로 확정 기준선과 진행 중 캘리브레이션 샘플 보존 |
| 관측성 | `/metrics`에서 LangGraph 노드·구조화 출력 재시도·계약 실패와 TTS 모델 상태·단계별 지연 Prometheus 지표 제공 |
| 한국어 단어 분석 | Kiwi 형태소 원형과 품사 계약으로 내용어·감탄사를 분리하며 분석기 장애는 503 오류와 readiness로 공개 |
| 한국어 음성 합성 | 32개 시나리오의 배역 버전 2를 Qwen3-TTS·Bark Small·엄마 Voice Clone 공급자와 인증된 WAV 계약으로 제공 |
| 테스트 검증 | 오프라인 회귀, 컨테이너·PostgreSQL 통합 검사 및 별도 실모델 평가. [검증 현황](#8-테스트-및-검증) 참조 |

<table>
  <tr>
    <td>
      <strong>✅ 구현 성과</strong><br/>
      마음콜 AI Server는 단순 LLM 응답 서버가 아니라,
      사용자의 발화를 분석하고 현재 대화 상태를 갱신하며,
      검증된 AI 응답과 추천 답변을 함께 반환하는
      <strong>상태 기반 통화 시뮬레이션 서버</strong>로 구현했습니다.
      <br/><br/>
      전체 모바일 시나리오를 기준으로 <strong>LangGraph 상태 전이</strong>,
      <strong>구조화 출력 계약 검증</strong>,
      <strong>도메인 응답 정책</strong>,
      <strong>추천 답변 생성</strong>,
      <strong>API 응답 구조</strong>를 검증했습니다.
      또한 네트워크 없이 재현 가능한 회귀 테스트와 분리된 실모델 통합 테스트를 구성하여,
      이후 다른 전화 상황으로 확장 가능한 서버 구조를 마련했습니다.
    </td>
  </tr>
</table>

---

<div align="center">

### MaeumCall AI Server

실제 전화처럼 이어지는 상태 기반 통화 연습 환경을 구현했습니다.

</div>
