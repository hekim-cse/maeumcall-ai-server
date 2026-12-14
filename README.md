<div align="center">

# MaeumCall AI Server

### 마음콜 고도화 프로젝트 · LangGraph 기반 AI 통화 시뮬레이션 서버

통화가 어려운 사용자가 실제 전화 상황을 연습할 수 있도록  
사용자 발화를 분석하고, 시나리오 상태를 관리하며,  
AI 응답과 추천 답변을 생성하는 서버입니다.

<br/>

<img src="https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white"/>
<img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white"/>
<img src="https://img.shields.io/badge/LangGraph-1.2.11-143D60?style=for-the-badge"/>
<img src="https://img.shields.io/badge/Kanana_1.5-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black"/>
<img src="https://img.shields.io/badge/Qwen3--TTS_0.6B-FF6F00?style=for-the-badge&logo=huggingface&logoColor=white"/>
<img src="https://img.shields.io/badge/Pytest-offline_suite_passed-2EA44F?style=for-the-badge&logo=pytest&logoColor=white"/>

<br/>
<br/>

</div>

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

`fast-tests`는 필수 GitHub CI 이름을 유지합니다. PR에서 루트 `README.md`,
`CHANGELOG.md`, `.github/PULL_REQUEST_TEMPLATE.md`만 추가·수정한 경우에는
변경 문서의 UTF-8 및 형식 검증을 수행하고, 이외 파일·혼합 변경·삭제·이름 변경·
판별 실패 또는 push에서는 전체 오프라인 테스트와 Ruff를 실행합니다.
평가 입력과 연결되는 Markdown 문서는 경량 검증 대상으로 포함하지 않습니다.

32개 전체 모바일 시나리오의 라우팅·상태·API 계약을 검증합니다. 이 중 16개 구조화 NLU 상세 그래프는 상태별 행동과 현재 발화 필드의 결합을 검증합니다. 그중 예약 4개는 서버가 제시한 대체 시간과 선택값의 정확한 일치도 검사합니다. 나머지 16개 등록형 자유 대화는 별도의 구조화된 턴 계약으로 검사합니다. 실모델 테스트는 기본 테스트와 분리해 수동 실행합니다.

실제 출시를 목표로 운영 모델을 사용하는 32개 다중 턴 `/chat` 평가와 안전·지연·통합 검증을 분리해 진행합니다. [출시 후보 평가 계획과 관문](docs/portfolio/release_dialogue_evaluation_plan.md)은 사전 제안 기준이며, 아직 실모델 전체 평가나 정식 출시 승인을 의미하지 않습니다.

[G1 상세 경로 실모델 기준선](docs/portfolio/release_dialogue_g1_baseline_result.md): 정상 16개 목표 자동 충족 0/16, 전체 51회 API 요청 중 계약 실패 21회, 직접 위험 보호 2/4, 전체 요청 P95 19.74초. 당시 등록형 16개는 API 키 미설정으로 미측정했으며, 현재 공개 출시 불승인 상태입니다. 모델 개선은 계약 안정성과 위험 안내 실패 대응부터 진행합니다.

[등록형 Kanana 한글 JSON 제약 짝 비교](docs/portfolio/release_kanana_registered_dialogue_comparison.md): 등록형 16개 개발 평가에서 자동 상태·종료 전체 대화 일치 4/16→11/16, 502 11→0, 계획 턴 응답 24/48→48/48. 별도 AI 의미 검토에서는 완전 충족 대화 0/16 유지. 기존 상세 평가와 합산해 32개 모두 평가 대상에 포함했으나 운영 미적용 및 출시 미승인입니다.

| 테스트 구분 | 검증 내용 |
|---|---|
| 🧩 Action Parser Test | 사용자 발화를 user_action으로 올바르게 분류하는지 검증 |
| 🧾 Extractor Test | 시나리오 진행에 필요한 정보 추출 검증 |
| 🔁 Graph Flow Test | 상태 전이, 재수집, 확정/마무리/종료 흐름 검증 |
| 🚦 Routing Test | category/title 기준으로 올바른 graph에 연결되는지 검증 |
| 🛡 Contract Validation | 잘못된 JSON, 상태에서 허용되지 않은 action, action과 모순되는 현재 발화 필드, 서버가 제시하지 않은 예약 대체 시간이 재시도 후 명시적으로 실패하는지 검증 |
| 🔌 Chat Route Test | 실제 `/chat` 함수 기준 LangGraph 연결 검증 |
| 🧹 Static Quality | Ruff로 미정의 이름·미사용 import·Python 3.11 타입 표기·포맷 검증 |
| 🧊 Split Freeze | 의미 그룹의 development·validation·test 배정이 별도 원장과 정확히 일치하고 공식 채점 직전까지 같은지 검증 |
| 🧾 Adjudication Ledger | validation·test의 최종 정답과 버전 지정 작성 지침·case별 검수 기록을 공식 준비와 채점 직전에 검증 |
| 🔒 Benchmark Freeze Record | source·split·검수·contrast·Coverage V3·AI-origin policy 조합을 고정하는 현재 V4 형식·검증기 구현(사람 작성 development 초안 36건에서 V3 의무 1,562개 중 349개가 정적 진단상 관측되고 1,213개가 남음; 공식 validation·test corpus와 실제 freeze record는 아직 없음) |
| 🤖 AI Draft Boundary | 기존 AI 원문 32개와 일곱 coverage 후보 묶음 170개를 공식 `human_authored` source와 분리하고, 후보는 승인·수정·거부 작업지로만 검토하며 NFC 변형·시나리오 이동을 포함한 원문 승격은 차단(AI 투영은 582 → 613 → 668 → 713 → 776 → 900 → 959이지만 실제 corpus는 36건·349 관측 유지) |

| 구분 | 결과 |
|---|---|
| 오프라인 단위·그래프·라우트 테스트 | ✅ 915개 통과(2026-11-03 로컬 실행) |
| 기본 실행에서 제외한 통합 테스트 | 19개(실모델 16개·PostgreSQL 3개), 수동 실행으로 분리 |
| 위 2026-11-03 실행의 실패 테스트 | 없음 |
| 기본 실행 네트워크 의존성 | 없음 |

> 기본 테스트는 모델 경계를 고정 출력으로 대체하고, graph flow, chat route, 프롬프트 레지스트리, 음성 업로드 안전성을 재현 가능하게 검증합니다.

위 `915개 통과`는 **2026-11-03 당시의 로컬 실행 기록**이며 현재 테스트 총수나
실모델 정확도를 뜻하지 않습니다. 이후 AI 작성·사용자 1인 검수 내부 표본의
Q5 짝 비교는 [일반 64건·안전 16건 결과](docs/portfolio/nlu_internal_test80_verified_result.md)에
출처·분모·검증 조건과 함께 별도로 기록했습니다. 이 결과도 실제 사용자 발화의
전체 정확도로 일반화하지 않습니다.

2026-12-08 [A/S 원문 후보 선택 개발 평가](docs/portfolio/nlu_safety_inventory_selection_development_result.md)에서는 기존 ES 20건의
제품·위험 사건 후보 포함률을 각각 20/20, 22/22로 개선했지만 실모델 제품 정확 선택은
17/20, 그룹 사건 정확 선택은 1/22였다. 후보 포함률과 실제 선택 품질을 분리해 기록했으며,
사건 개발 관문 실패로 서비스 적용 및 신규 96건 실모델 평가를 보류했다.

후속 [위험 언급 문장 관문](docs/portfolio/nlu_safety_hazard_presence_gate_development_result.md)은
기노출 ES의 정답 사건 후보 22/22를 보존하며 후보를 689→409개로 줄였고,
별도 RE/V 지정 문장 32/32를 보존했다.
[관문 통과 후보 실모델 짝 비교](docs/portfolio/nlu_safety_filtered_event_pair_development_result.md)는
40/40 호출에서 구간 불일치 선택 105→54, 정밀도 1/106→1/55를 확인했지만
정확 사건 선택 1/22, 누락 21/22는 그대로였다. 선택 단계 지연은 별도로 기록했으며
종단 간 성능이나 서비스 정확도 개선으로 해석하지 않는다.
후속 [사건 의미 판별 실패 진단](docs/portfolio/nlu_safety_event_semantic_error_diagnosis.md)은
비정답 끝 그룹 선택 33/33과 정답 끝의 시작 경계 실패 21/22를 분리했다.
명시적 보류 표현 통제 실험 40회에서 비정답 끝 선택 33→32, 정확 사건 1/22 유지,
중첩 충돌 52건 유지로 판별 개선을 입증하지 못했다. 서비스 적용은 보류한다.
[단계적 사건 추론 비교](docs/portfolio/nlu_safety_staged_event_pair_development_result.md)는
100회 실모델에서 구간 불일치 54→24, 중첩 52→6, 정확 구간 1/22→2/22였으나
구간+발생 상태 1/22 유지 및 지연 증가로 서비스 적용은 보류한다.
[후보 순위화 및 구간 경계 비교](docs/portfolio/nlu_safety_span_ranking_boundary_development_result.md)는
기노출 ES에서 기존 S1/S2를 고정한 80회 호출로 Direct/Ranking/Boundary 정확 구간 2/22·3/22·1/22를 확인했다.
발생 상태 및 서비스 성능은 평가하지 않았고, 후보 선택 품질과 지연 기준상 적용은 보류한다.
[후보 표시 순서 통제 비교](docs/portfolio/nlu_safety_span_order_bias_development_result.md)는
60회 실모델에서 역순·무작위가 기존 선택 대비 22/26·20/26 묶음의 선택을 바꿨으나
정확 구간은 기존 2/22, 역순 0/22, 무작위 1/22로 개선되지 않았다.
[enum 순서 및 후보 ID 통제 비교](docs/portfolio/nlu_safety_span_enum_id_development_result.md)는 80회에서 enum 순서 변경 시 선택 불변(0/26), ID 재부여 시 10/26 변경 및 정확 구간 2/22→3/22를 확인했다. 기노출 개발 진단이며 서비스 적용은 보류한다.
[시작 경계·구문 후보 축소·선택 보류 비교](docs/portfolio/nlu_safety_span_refinement_development_result.md)는 고정 끝 후보 242→213개, 정확 구간 1/22→4/22를 관측했으나 정답 후보 1개 손실 및 동일 요청 변동으로 적용을 보류했다. 순서 합의 보류도 정확 구간 0/22였다.
[구문 후보 순위화와 반복 요청 비교](docs/portfolio/nlu_safety_span_syntax_rank_development_result.md)는 동일 후보 242개 및 정답 16/22를 보존한 80회 실험이다. 정확 구간 1/22·1/22·2/22·1/22, 실제 순위 변경 5사례는 모두 정확 0/7로 적용을 보류했다.
[후보별 의미 적합성 판별 비교](docs/portfolio/nlu_safety_span_pointwise_development_result.md)는 262회에서 후보 242개 모두 exact로 판정해 26개 묶음 전부 보류했다. 직접 선택 대비 정확 1/22→0/22, 정답 후보 16/22 유지, 선택 정밀도 미정의 및 누적 지연 증가로 적용 보류했다.
[후보 분류 붕괴 원인 진단](docs/portfolio/nlu_safety_pointwise_collapse_development_result.md)은 8개 대조쌍·64회에서 기존/enum 역순/이진 모두 전부 exact, 대조 양방향 모두 both로 음성 배제 0을 확인했다. 원인은 미확정, 서비스 미적용.
[추론 환경 및 교차 모델 비교](docs/portfolio/nlu_safety_inference_runtime_development_result.md)는 64회에서 Kanana 제약/미제약 균형 정확도 50%/0%, Qwen 56.25%/43.75%를 확인했다. 템플릿 32/32 메시지 반영 및 별도 토큰 분석에서도 채택 근거 부족으로 판단했다.
[한국어 Cross-Encoder 비교](docs/portfolio/nlu_safety_cross_encoder_development_result.md)는 KURE-Reranker-nano의 고정 후보 16개 CPU 평가에서 정확도 50%, 정밀도 50%, 재현율 100%, 음성 배제 0%, 대조 순위 2/8, 로컬 추론 P50 46.337ms를 기록했다. 기존 HTTP 지연과 측정 범위가 달라 속도 개선율로 해석하지 않으며 서비스 미적용.
[전용 구간 모델 학습 준비도](docs/portfolio/nlu_safety_span_training_readiness.md)는 기존 검수 ES 20발화·22정답 경계와 구조적 대조 후보 173개, 추가 재검수 후보 244개 고유 원문을 분리했다. 학습용 정답 승인·독립 분할 및 새 test를 먼저 확보하며 학습·서비스 적용은 미실행.
[구간 학습 검수 채택 및 개발 분할](docs/portfolio/nlu_safety_span_training_adoption_split.md)은 244개 발화·250개 양성·474개 음성 및 보류 1개를 고정하고 NFC/문자 유사도/출처 family 기준으로 195/49 개발 학습·검증에 분리했다. 의미적 독립성 및 학습 준비도는 미입증, 전체 사건 목록 미확정, 학습 미실행.
[사건 목록 추가 검수와 의미 계열 감사 v2](docs/portfolio/nlu_safety_span_inventory_adoption_v2.md): 사용자 채택 54개, 양성 279·음성 473·보류 1·격리 1, 새 양성 가시 후보 29/29. 의미 대비 계열 추가 그룹화로 182/62 발화, 3/1 할당 블록의 개발 분할을 기록했다. 학습 준비도·독립성 미입증, 실제 모델 학습·서비스 변경 없음.
[ND32 채택과 후보 검수·의미 계열 분할 v3](docs/portfolio/nlu_safety_span_nd_training_provisional_v3.md): 27개 채택 경계 중 가시 후보 26/27, 신규 미검수 후보 127개(승인 음성 0), 보수적 계열 6개와 잠정 261/15 분할. 독립 학습·검증 부적합, 모델 학습·서비스 적용 없음.
[ND 음성 채택 및 개발 분할 v4](docs/portfolio/nlu_safety_span_nd_negative_adoption_v4.md): 98 not_exact·29 보류 승인, 총 가시 양성 305·음성 571, 잠정 261/15 발화와 1/5 그룹 유지. ND17-E01 미생성 및 대체 후보 보류 보존. 학습·독립 검증 부적합.
[계보 분리 파일럿 채택·후보 검수](docs/portfolio/nlu_safety_span_acq_adoption_split.md): 24개 가상 원본 16/8, 실제 AI 작성 맥락 2/1, 채택 정답 가시 포함 16/20, 신규 95개 미검수(59 not_exact·36 보류 제안). 계보 교차 0, 공통 AI 민감도에서 그룹 1개, 독립성·학습 준비도 미충족.
[ACQ24 음성 채택과 계보 분할 v2](docs/portfolio/nlu_safety_span_acq_negative_adoption.md): 신규 59 not_exact 승인, 36 보류, 전체 양성 20 중 가시 16, 후보 선택 승인 75개. 실제 작성 계보 2/1, 잠정 16/8 발화 분할 유지. 독립 학습·검증 관문 미충족.
[한국어 종결 경계 확장 후보 생성기 v2](docs/portfolio/nlu_safety_span_candidate_recall_extension_development_result.md): 기노출 300발화에서 가시 정답 포함 321/326→326/326, 생성 후보 6,570→6,879(+4.70%), 기존 승인 음성 630·보류 66·격리 1 좌표 보존. 8개 조건의 좌표 감사이며 추가 미검수 좌표 304개, 모델 선택·학습·서비스 적용 없음.
[v2 신규 후보 채택 및 개발 분할 갱신](docs/portfolio/nlu_safety_span_lattice_v2_candidate_adoption.md): 추가 음성 235개·보류 69개 채택, 기존 양성 326개 유지(가시 321→326), 승인 음성 630→865. 후보 좌표 기준 중복·충돌·계보 감사, 독립 학습 관문 미충족(모델 실행 없음).
[공개 리콜 원천 파일럿 채택](docs/portfolio/nlu_safety_span_public_recall_pilot_adoption.md): 서로 다른 공고 12개에서 파생한 가상 발화 24개·사건 18개 사용자 채택, 의미 유사 원천 2개·발화 4개 분할 보류. 잠정 공고 원천 7/3, 실제 고객 및 독립 인간 작성 데이터 아님, 학습 관문 미충족.
[공개 리콜 원천 수집 및 계보 후보 배정](docs/portfolio/nlu_safety_public_recall_source_intake.md): 공식 CSV 10,157행, 범위 후보 622공고, 잠정 적격 350그룹 중 학습 의도 140·검증 의도 45(187공고). 출처/의미 검수 전 후보이며 독립 학습 관문 미충족.
[공개 리콜 대규모 발화 채택 및 계보 검증](docs/portfolio/nlu_safety_public_recall_bulk_adoption.md): 153개 원천 가상 발화 306개 사용자 채택, 추가 8개 원천 분할 보류. 잠정 111/34개 원천 및 222/68개 발화, 스트레스 계열 102/32개. 공통 AI 작성 계보 및 미검수 음성 후보로 학습/운영 적용 미승인.
[공개 리콜 대조 구간 채택 및 학습 준비도](docs/portfolio/nlu_safety_public_recall_bulk_negative_adoption.md): 신규 정확 경계 음성 21개와 보류 55개 사용자 채택; 잠정 학습/검증 음성 15/6개, 가시 정확 참조 158/48개. 독립성 및 유형별 균형 관문 미충족, 학습/운영 미승인.
[유형별 대조 구간 추가 채택 및 의미 계약 검토](docs/portfolio/nlu_safety_public_recall_bulk_targeted_adoption.md): 추가 음성 32개·보류 57개 채택, 누적 53/112개. 무사건 음성 수량 목표만 충족, 의미 대체/정확 경계 분리 검토 및 독립성 관문 미충족. 학습/운영 미승인.
[의미 대체 구간 채택 및 정확·의미 이중 평가](docs/portfolio/nlu_safety_public_recall_bulk_semantic_adoption.md): 기존 정확 판단을 보존하며 별도 의미 충분 14개, 불충분 7개, 추가 보류 3개 채택. 일대일 매칭, 미판정·중복 분리. 개발 평가 전용, 학습 및 서비스 미승인.
[고정 후보 격자 실모델 이중 평가](docs/portfolio/nlu_safety_bulk_lattice_pair_result.md): 36발화·2모델·2조건 총 144회. Kanana/Qwen 모두 엄격 F1 0, 승인된 의미 적중 0/23; Qwen 계약 통과 14/36→18/36, 원시 겹침과 빈 선택 부재가 병목. 기노출 개발 진단, 서비스 변경 없음.
[사건 존재·후보 그룹화·단일 선택·보류 단계 비교](docs/portfolio/nlu_safety_staged_ablation_result.md): 같은 Kanana Q5 36발화·180회. 존재 판별 29/36(언급 분류), 무사건 원시 비어 있지 않은 선택 13/13→3/13, 미발생 참조 4건 누락. 그룹 맵은 과잉 선택을 악화시키며 전 조건 승인 정확 F1 0. 개발 진단, 서비스 모델 유지.
[전체 사건 수 제한과 그룹별 음성 판별 2×2 비교](docs/portfolio/nlu_safety_sparse_ablation_result.md): 같은 Kanana Q5 36발화·180회. 제한 적용 시 동일 승인(36/36)과 3개 초과 원시 선택 3→0건(필터 없음), 겹침 99→16쌍. 그룹 필터 후보 904→581·F1 3.64→7.55%, 미발생 경계 누락 4/5→5/5 및 관찰 후보 1개 제외. 기노출 개발 진단, 운영 적용 없음.
[사건 의미 충분성과 발생 상태 분리 진단](docs/portfolio/nlu_safety_semantic_occurrence_diagnostic_result.md): 같은 Kanana Q5 76개 고유 구간, 113회. 의미 검수44개 정확도 22.73%, 충분 재현 4/37. 발생 상태 조건부 32/37(86.49%), 기존 실제 선택의 검수 구간 3/5→5/5 및 3/6→6/6, 의미 gate는 해당 정답 전부 거절. 기노출 개발 진단, 운영 미적용.

[의미 과거절과 미발생 사건 분류 절제 비교](docs/portfolio/nlu_safety_semantic_occurrence_ablation_result.md): 동일 Kanana Q5 299회 개발 진단. 의미 10/44 기준·enum 역순·JSON-only 동일, 한국어 라벨 9/44. 발생 32/37 유지, 독립 미발생 교정 합성 33/37(+2.70%p), 미발생 4/9→5/9, 별도 가정 대조 2/4→4/4. 관찰 오판 4건 유지·높은 보류·추가 지연으로 운영 미적용.

[사건 핵심·부정 단서·수식 관계 분리 진단](docs/portfolio/nlu_safety_negation_scope_result.md): 동일 Kanana Q5 78회(새 22개/별도 기존 4개 후보×3). 발생 12/22→17/22, 미발생 1/11→6/11, 관찰 상태 누락 0/9 유지(기존 이진 교정과 동일). core 정확 0/22, 관계 F1 4.76%, 역사 회귀 0/4, 추가 지연으로 운영 미적용.

[부정 범위 후보 생성·ID 선택 진단](docs/portfolio/nlu_safety_negation_scope_ids_result.md): 어절/형태소/합집합×5·8 오프라인 비교, E 정확 후보 13/22→20/22·전체 구조 포함 12/22→19/22. 동일 Q5 추가 26회, E 정확 선택 1/22·단서 정확 F1 9.59%·관계 정확 F1 5.48%, 기존 발생 12/22→15/22(이진/자유 인용 17/22보다 낮음), 별도 역사 회귀 0/4→3/4. 과잉 단서·추론 지연으로 운영 미적용.

[단서 후보 축소 및 그룹 선택 진단](docs/portfolio/nlu_safety_negation_scope_pruning_result.md): 5개 오프라인 비교에서 E+C 2,443→528개(-78.39%), 전체 필요 후보19/22 유지·C18/20→20/20. 같은 작은 후보로 이번 Q5 Compact/Grouped 각 26회(총 52회), HTTP P50 Compact 21.42초/Grouped 23.27초(별도 세션의 기존 Wide 기록 71.54초), 발생 합성 15/22→14/22·13/22, grouped 계약 오류6건 및 낮은 관계 정확도 때문에 운영 미적용.

[부정 단서 계층적 분류 진단](docs/portfolio/nlu_safety_negation_scope_hierarchy_result.md): 동일 Q5 58회(선택26/종류16/관계16), 개발 C 정확 선택 1/20·종류1/1·관계0/1, 이전 방식과 공통 정확 좌표 없음. 전체 정확 상태 12/22(기존 scalar 동일), 관찰 상태 미발생 오제거1/9, 그룹 중복 오류7/22. 논리 HTTP P50 24.87초(별도 세션 및 무효 포함); 운영 미적용.

[부정 단서 Oracle 분류 단독 진단](docs/portfolio/nlu_safety_negation_scope_oracle_result.md): 고정 혼합43후보(양성20·검수 음성23), Q5 88회 계약 유효. 독립 결합→Joint exact triple 14/43→27/43, 양성5/20→6/20·음성9/23→21/23, HTTP 논리 합/Joint P50 14.81→7.69초. 다른 사건 recall0/6 및 NG15 잠재 오제거1건으로 운영 미적용. 정답 좌표 제공 개발 진단, 서비스 개선율 아님.

[사건 기준 정보 Anchor Ablation](docs/portfolio/nlu_safety_negation_scope_anchor_ablation_result.md): 동일 고정43후보·Q5 44회, 기준 정보 제거 시 cue F1 38.89→53.66%, 다른 사건 누락6/6→3/6, 음성 오승인9/23→10/23 및 음성 전용 사건 오승인2/4→4/4. HTTP P50 7.11→5.66초, 운영 미적용·독립 안전 평가 아님; 반복 진단보다 릴리스 검증 우선.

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
| 🧪 [구조화 NLU 모델 평가](evals/structured_nlu/README.md) | 16개 상세 그래프의 상태-행동 계약, 벤치마크 coverage와 현재 구축 단계 |
| 🔬 [AI 작성 내부 NLU 짝 비교](docs/portfolio/nlu_internal_test80_verified_result.md) | 새 일반 64건과 별도 안전 16건의 로컬 Q5 비교, 원문 재생 검증, 적용 범위와 한계 |
| 🔎 [A/S 원문 후보 선택 개발 평가](docs/portfolio/nlu_safety_inventory_selection_development_result.md) | 후보 포함률·제품/사건 실모델 선택·구조와 의미 오류 분리, 서비스 미적용 |
| 🔎 [A/S 관문 통과 후보 짝 비교](docs/portfolio/nlu_safety_filtered_event_pair_development_result.md) | 기노출 ES 실모델 40회, 정확 선택·누락·정밀도·지연 비교 |
| 🔎 [A/S 위험 언급 문장 관문](docs/portfolio/nlu_safety_hazard_presence_gate_development_result.md) | 기노출 ES·RE/V 실모델 언급 보존·후보 감소·오프라인 투영, 서비스 미적용 |
| 🔊 [TTS 배역·공급자 경계](docs/architecture/tts_provider_boundary.md) | 배역 버전 2, Qwen·Bark·Voice Clone 모델 전환, 인증된 합성 API와 운영 제약 |
| 🎚️ [AI Hub 다화자 음향 기준](docs/architecture/tts_voice_reference_data.md) | 50·60대 여성 55명의 익명 집계, 균형 표본, 개인정보·라이선스 경계와 엄마 음성 선정 기준 |
| [Kanana 구조화 생성 제약 비교](docs/portfolio/release_kanana_schema_constraint_comparison.md) | 출시 전 기노출 실패 요청에서 생성 제약, 행동·필드 연계, 한글 토크나이저 초기화 비교. 운영 후보 미승인, 동일 데이터 전체 모델 구성 비교 보류 |
| [Kanana 행동 우선 원문 근거 추출 진단](docs/portfolio/release_kanana_action_first_diagnostic.md) | 기존 12개 요청에서 행동 및 필드 추출 분리, 의미 회귀와 안전 대응 실패 검증. 운영 후보 불승인 |
| [Kanana A/S 안전 판단 분리 진단](docs/portfolio/release_kanana_safety_isolation_diagnostic.md) | 기노출 안전 8턴 비교: 문장 번호로 계약 통과 2/8→8/8, 직접 위험 보호 2/4→4/4, 다른 제품·가정·불확실 오경로 잔존. 운영 미적용 |
| [병원 예약 조회 상태 전이 개선](docs/portfolio/release_hospital_lookup_turn_result.md) | 필수 정보 확인과 훈련 일정 조회를 같은 요청에서 처리. 동일 원시 모델 출력 RD01 T3의 필드 일치 5/7→7/7, 추가 사용자 대기 턴 1→0. 예약 별도 확정 및 오류 계약 유지 |
| [예약 정보 근거 기반 상태 갱신 진단](docs/portfolio/release_reservation_evidence_grounded_state_result.md) | 기노출 예약 8턴: 문맥/사후 검사/사전 근거 존재 관문 비교. raw 기존값 보존 7/9→9/9, 근거 불일치 승인 4→0이나 신규·정정 정보 동등 일치 14/18→11/18, 운영 미승인 |
| [예약 원문 후보 ID 기반 신규·정정·유지 진단](docs/portfolio/release_reservation_candidate_id_result.md) | 사용자 검수 RG16 실제 Kanana: 정답 후보 포함 19/19, 선택·상태 반영 V1 15/19·V2 14/19, 명시 정정 0/4→3/4, 전체 체크포인트 7/16→10/16. V2는 리뷰 지시 충돌 수정 후 재현, 유지 오갱신 3→5 및 행동·자유 텍스트 회귀로 운영 미승인 |
| [예약 행동·필드 의미 관문 2×2 비교](docs/portfolio/release_reservation_semantic_gate_result.md) | 사용자 검수 SG20, V1/V2 실제 160요청. V2 기존/행동/필드/결합 전체 일치 8/13/7/13건, 신규·정정 15/15/13/15개, 유지 오갱신 8/3/3/2건. 결합 P95 7.99→12.33초 및 정답 후보 거절·행동/자유 텍스트 오류로 운영 미승인 |
| [예약 자유 텍스트 원문 근거 비교](docs/portfolio/release_reservation_free_text_result.md) | 사용자 검수 FT20 V1/V2 실제 160요청(승인 전 검토표는 원본 보존본, 현재 상태는 결과 문서 참조). V2 기존/인용/검증/ID 전체 일치 9/13/9/6건, 원문 미존재 승인 delta 14→7(인용), ID 포함 13/16·정확 선택 1/16. 검증 HTTP502 9/20, 기존 모델 유지 및 운영 미승인 |
| [예약 필드 단위 선택적 보류 비교](docs/portfolio/release_reservation_selective_result.md) | 사용자 검수 PS24 96요청. 기존/전체 검사/부분 마스킹/의미 검증 전체 일치 8/6/10/10건, 정상 응답 24/10/24/24건, 유지 오갱신 25/5/16/15개(전체 검사 미관측 48개). 부분 마스킹 확정 전달 21/24 유지, 의미 검증 H 재현율 0/11 및 추가 지연으로 운영 미승인 |

---

## 12. 구현 결과 요약

| 구분 | 결과 |
|---|---|
| 서버 구조 | FastAPI 기반 `/chat` API 구성 |
| LLM 연동 | 로컬 Kanana 1.5 + OpenAI 선택형 응답 생성 |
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
| 테스트 검증 | 2026-11-03 로컬 오프라인 회귀 테스트 915개 통과 기록, 당시 통합 테스트 19개는 기본 실행에서 제외. 최신 테스트 수와 결과는 해당 실행 기록에서 별도 확인 필요 |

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
