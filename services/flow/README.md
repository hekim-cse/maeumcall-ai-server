# LangGraph 대화 흐름

## 목적과 적용 범위

`services/flow`는 등록된 32개 통화 시나리오의 실행 경로를 선택하고, 사용자 발화에 따른 대화 상태와 다음 응답을 구성하는 애플리케이션 계층입니다.

| 실행 유형 | 시나리오 | 실행 모델 |
| --- | --- | --- |
| 상세형(detailed), 16개 | 예약 4개, 교수님 3개, 배달 3개, 시청 3개, 고객센터 3개 | 로컬 Kanana의 구조화된 정보 추출과 업무별 상태 그래프 |
| 등록형(registered), 16개 | 가족, 친구, 연인, 회사 | OpenAI의 구조화된 다음 발화 생성과 공통 상태 그래프 |

[중앙 레지스트리](registry.py)는 `category`와 `title`의 정규화된 키를 기준으로 실행 유형을 결정합니다. 표시용 선행 이모지와 공백, 유니코드 표기를 정규화하되, 키워드 추론으로 다른 시나리오에 연결하지 않습니다. 등록되지 않은 요청은 `422 UNSUPPORTED_SCENARIO`를 반환합니다.

## 처리 구조

```text
POST /chat
  → 중앙 레지스트리
  → 클라이언트 상태 계약 검증
  ├─ 상세형: 정보 추출 → JSON/행동/필드 검증 → 상태 전이 → 응답 정책
  └─ 등록형: 다음 발화 생성 → 행동/응답 검증 → 상태 전이
  → ChatResponse 구성
```

상세형 그래프는 검증된 이번 턴 필드와 행동만 상태 전이에 사용합니다. 예약 가능 여부처럼 서버가 결정해야 하는 사실은 별도 도메인 정책에 맡깁니다. 등록형 그래프는 다음 객체의 행동과 응답을 함께 검증하고, `action=end`일 때 종료 상태와 `shouldEndCall`을 설정합니다.

```json
{
  "action": "continue",
  "response": "상대 역할의 다음 발화",
  "etiquette_tip": null
}
```

## 디렉터리 역할

| 경로 | 책임 |
| --- | --- |
| [registry.py](registry.py) | 시나리오 등록 및 실행 유형 선택 |
| [common/](common/) | 시나리오 키, 버전 지정 상태, 도메인 상태 검증 및 공통 응답 조립 |
| [scenario/](scenario/) | 등록형 시나리오 설정과 공통 실행 그래프 |
| [service_workflow/](service_workflow/) | 배달·시청·고객센터 9개 시나리오의 공통 실행 코드 |
| [delivery/](delivery/), [cityhall/](cityhall/), [support/](support/) | 각 업무의 필드·상태·응답 정책 계약 |
| [reservation/](reservation/README.md) | 병원·식당·미용실·스터디룸 예약 |
| [professor/](professor/README.md) | 면담 예약·과제 문의·결석 사유 전달 |

배달·시청·고객센터는 공통 실행 코드를 사용하면서도 시나리오별 계약에 따라 독립 그래프를 컴파일합니다. A/S 접수에서 안전 이상으로 검증된 값은 `safety_action_required` 보호 상태로 전환되어 일반 진단과 접수를 중단합니다.

교수님 시나리오는 네 단계의 그래프 조립 구조를 공유합니다. 식당·미용실·스터디룸 예약은 가용성 조회를 포함한 공통 그래프 조립 구조를 사용하고, 병원 예약은 별도의 상태 분기와 그래프를 유지합니다.

상세 시나리오의 주요 파일 책임은 다음과 같습니다.

| 파일 | 책임 |
| --- | --- |
| `state.py` | 그래프 내 공유 상태 타입 |
| `llm_structured.py` | JSON 키, 현재 상태의 허용 행동 및 이번 턴 필드 계약 검증 |
| `nodes.py`, `policy.py` | 정보 병합, 필수 정보 확인 및 다음 상태 결정 |
| `graph.py` | 노드와 조건부 분기 구성 |
| `response_policy.py`, `generation.py` | 검증된 서버 상태에 기반한 응답 문장 생성 |
| `replies.py` 또는 노드의 답변 정책 | 상태별 추천 답변 구성 |
| `response.py` | 요청·상태·응답 변환 및 시나리오 실행 계약 |

## 상태 및 오류 계약

모바일 클라이언트는 서버가 반환한 `scenarioState`를 후속 요청에 전달합니다. 현재 `state_version`은 2이며 서버는 시나리오 키, 상태 버전, 허용 상태와 필드 및 `conversationState` 일치 여부를 검사합니다. 서버 영속 체크포인터를 동시에 사용하지 않는 이유는 [상태 책임 ADR](../../docs/architecture/langgraph_call_flow_design.md)에 기록합니다.

| 상황 | 처리 |
| --- | --- |
| 모델/필수 키 미설정 | HTTP 503, `AI_PROVIDER_UNAVAILABLE` |
| 모델 호출 실패 | HTTP 502, `AI_PROVIDER_EXECUTION_FAILED` |
| JSON 또는 필드 계약 위반 | 오류 원인을 포함해 한 번 재요청, 총 최대 2회 생성 |
| 재요청 후에도 계약 위반 | HTTP 502, `AI_RESPONSE_VALIDATION_FAILED` |
| 미등록 시나리오 또는 유효하지 않은 클라이언트 상태 | HTTP 422, 사유별 오류 코드 |
| 이미 종료된 통화에 새 메시지 요청 | HTTP 409, `CONVERSATION_ALREADY_ENDED` |

## 검증과 관측

기본 테스트는 모델 호출 경계를 모의 객체로 대체해 라우팅, 상태 전이, 필드 병합·재수집 및 API 오류 계약을 검증합니다. 실제 모델이 필요한 통합 테스트는 기본 실행에서 제외됩니다.

저장소 루트에서 공통 흐름 관련 테스트를 실행할 수 있습니다.

```bash
python -m pytest tests/test_flow_registry.py \
  tests/test_scenario_state_contract.py tests/test_scenario_conversation_graph.py
python -m pytest tests -m graph_flow
```

- 노드 단위 지연·오류 등 실행 지표: [관측 설계](../../docs/architecture/langgraph_observability.md)
- 기본 실행 환경 및 전체 테스트: [프로젝트 README](../../README.md)
- 실모델 개발 진단, 내부 평가 및 남은 안전·정확도 한계: [평가 이력](../../docs/portfolio/evaluation_history.md)

모의 상태 전이 테스트의 통과는 실제 모델의 발화 이해 정확도나 서비스 출시 승인과 별개의 근거입니다.
