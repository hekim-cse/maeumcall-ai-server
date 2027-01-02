# 시스템 설계와 대화 상태

## 한 턴의 처리 순서

[레지스트리](../../services/flow/registry.py)가 분류와 제목을 조합해 그래프를 선택한다. 예약 4개, 교수 통화 3개, 배달·시청·고객센터 9개는 상세 업무다. 나머지 16개는 모델이 응답과 계속·종료 행동을 함께 제안하는 등록형이다.

앱은 직전 응답을 보관하고 서버가 다음 상태를 결정한다. [상태 계약](../../services/flow/common/state_contract.py)은 다른 시나리오의 상태, 지원하지 않는 버전과 잘못된 상태 조합을 거부한다. 사용자별 음성 기준선과 측정 샘플은 PostgreSQL에 별도로 저장한다.

## 병원 예약에서 조회와 수락이 갈리는 지점

```mermaid
%%{init: {"theme":"neutral","themeVariables":{"fontSize":"13px"},"flowchart":{"nodeSpacing":16,"rankSpacing":20,"padding":8}}}%%
flowchart TB
    Collect["필수 정보 수집"] --> Check["예약 정보 확인"]
    Check -->|"조건 확인"| Lookup["가능 여부 조회"]
    Lookup -->|"가능"| Offer["시각 제시"]
    Lookup -->|"불가"| Alt["대안 안내"]
    Alt -->|"대안 선택"| Offer
    Offer -->|"수락"| Done["예약 확정"]
```

1. 진료과·날짜·시각·이름이 모이면 `confirming_info`에서 내용을 확인한다. [확인 로직](../../services/flow/reservation/common/confirmation.py)이 명시적인 동의를 인식하면 병원은 `confirm_reservation_info`, 나머지 예약은 `confirm`을 사용한다.
2. [일정 공급자](../../services/flow/reservation/common/availability_provider.py)가 훈련용 시간표를 조회한다. 조회 중의 `reservation_lookup`은 서버 내부 단계다. 예약할 수 없으면 대안을 제시하고 선택 후에도 별도 수락을 받는다.
3. `reservation_available`에서 제안한 시각을 수락하면 병원은 `confirm_available_time`, 나머지는 `confirm_reservation`으로 처리한다. [구어체 판별](../../services/flow/reservation/common/spoken_confirmation.py)은 시각뿐 아니라 발화에 포함된 이용 시간도 대조한다. 예를 들어 저장한 60분은 한 시간과 같다.

## 예약 조건이 바뀌면

오후 3시가 가능하다는 답을 들은 뒤 날짜를 바꾸면 이전 날짜의 조회 결과를 쓸 수 없다. [병원 노드](../../services/flow/reservation/hospital/nodes.py)는 변경할 값을 다시 수집하고 [초기화 함수](../../services/flow/reservation/hospital/policy.py)로 가용 여부와 사유, 제안·선택 시각, 대안 목록과 확정 여부를 비운다. 이름을 새로 알려 주는 턴에서 날짜까지 변경하려는 제안은 [필드 갱신 규칙](../llm/README.md#원문과-상태-갱신)으로 검사한다.

[조회와 수락 회귀 테스트](../../tests/test_reservation_explicit_confirmation.py) · [예약 후속 턴 테스트](../../tests/test_reservation_followup.py)

## 코드 구성

- `routes/`, `schemas/`는 요청과 응답의 입출력 계약을 담당한다.
- `services/flow/`는 시나리오 레지스트리와 도메인별 그래프를 담는다.
- `llm/`은 모델 호출과 구조화 출력 검증을 담당한다.
- `services/tts/`는 합성 공급자와 실행 수명을 관리한다.
- `core/`, `services/baseline_store.py`, `migrations/`는 공통 설정, 저장과 스키마 이력을 담당한다.
- `evals/`, `experiments/`, `scripts/`는 고정 평가 자료, 비교 조건과 실행 도구를 담는다.

도메인별 구성과 흐름은 [서비스 안내](../../services/flow/README.md), [예약](../../services/flow/reservation/README.md), [교수 통화](../../services/flow/professor/README.md)에서 이어진다.

## 설계 근거

- [LangGraph 전체 흐름](langgraph_call_flow_design.md) — 상세 흐름과 등록형의 처리 경계.
- [병원 예약 상태 설계](hospital_reservation_state_design.md) — 수집, 확인, 가용성, 변경과 종료.
- [음성 기준선 PostgreSQL](voice_baseline_postgresql.md) — 메모리·JSON 저장의 한계와 행 잠금, 확정·삭제의 원자성.
- [인증과 소유권](auth_identity_boundary.md) — 카카오 토큰 검증과 내부 UID, 사용자 데이터 접근.
- [관측성](langgraph_observability.md) — 노드 지연과 계약 오류의 계측.
- [컨테이너 실행](container_runtime.md) — 핵심 이미지와 모델 실행 이미지의 구분.

[문서 안내](../README.md) · [대표 README](../../README.md)
