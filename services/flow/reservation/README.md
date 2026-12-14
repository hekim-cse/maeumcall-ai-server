# 예약 통화 시나리오

## 목적과 적용 범위

병원, 식당, 미용실, 스터디룸 예약을 업무별 상태 그래프로 처리합니다. 예약 가능 여부와 확정은 훈련 일정표를 기반으로 하는 시뮬레이션이며 외부 예약 시스템에서 실제 예약을 생성하지 않습니다.

| 시나리오 | 필수 정보 | 업무 디렉터리 |
| --- | --- | --- |
| 병원 예약 | 진료과(`department`), 날짜(`date`), 시간(`time`), 예약자 이름(`user_name`) | [hospital/](hospital/) |
| 식당 예약 | 날짜, 시간, 인원(`party_size`), 예약자 이름 | [restaurant/](restaurant/) |
| 미용실 예약 | 날짜, 시간, 시술(`service_type`), 디자이너(`designer`), 예약자 이름 | [hair_salon/](hair_salon/) |
| 스터디룸 예약 | 날짜, 시작 시간(`start_time`), 이용 시간(`duration`), 인원, 예약자 이름 | [study_room/](study_room/) |

예약자 이름은 수집하지만 현재 훈련 업무에 필요하지 않은 전화번호는 필수 정보에 포함하지 않습니다.

## 처리 구조 및 계약

```text
사용자 발화
  → Kanana 구조화 출력
  → 현재 상태·행동별 JSON 키와 필드 계약 검증
  → 필수 정보 확인 및 상태 전이
  → 필요한 경우 훈련 일정 조회
  → 서버 응답 정책과 추천 답변
  → scenarioState 반환
```

식당·미용실·스터디룸은 [공통 그래프 조립기](common/graph_builder.py)의 노드 구성과 가용성 조회 분기를 공유합니다. 병원은 필드 수집 상태와 조회 전이가 달라 [독립 그래프](hospital/graph.py)를 사용합니다.

| 구성 요소 | 책임 |
| --- | --- |
| `llm_structured.py` | 사용자 발화에서 이번 턴 값 및 `user_action` 추출, JSON·허용 행동·필드 계약 검사 |
| `nodes.py`, `policy.py` | 필드 병합과 재수집, 조회 및 다음 상태 결정 |
| `availability.py`, [common/availability_provider.py](common/availability_provider.py) | 버전 지정 훈련 일정표의 가능 여부와 대안 조회 |
| `response_policy.py` | 서버 상태를 사용자 안내 문장으로 구성 |
| `response.py` | 모바일 요청 경계와 버전 지정 상태 응답 구성 |

일반 정보 수집에서 이번 턴의 null 값은 이전값을 유지합니다. 변경 행동에서 지정된 필드는 다시 수집할 수 있으며, 일정 조회에 영향을 주는 정보가 바뀌면 관련 가용성 상태도 초기화합니다.

## 대표 상태 흐름

```text
정보 수집
  → confirming_info
  → 서버 내부 가용성 조회
  ├─ reservation_available
  │    → 별도 사용자 확정 → reservation_confirmed
  └─ reservation_unavailable
       → 사용자 대안 선택/다른 일정 요청
  → closing
  → END
```

- 병원은 누락 필드에 따라 `asking_department`, `asking_date`, `asking_time`, `asking_user_name`을 별도로 사용합니다. 필수 정보 확인이 검증된 뒤 동일 요청에서 내부 `reservation_lookup`을 수행합니다. 기존 앱의 `checking_availability` 상태는 호환 입력으로 유지하며 `lookup_availability` 행동에서 조회합니다. 상세 근거는 [병원 예약 상태 설계](../../../docs/architecture/hospital_reservation_state_design.md)에 기록합니다.
- 식당·미용실·스터디룸은 `collecting_reservation_info`와 `checking_availability` 상태를 사용하며 가용성 조회 구간을 동일 요청 내부에서 실행합니다.
- 예약 가능 안내 또는 대안 시간 선택은 예약 완료와 다릅니다. 예약 자체는 후속 사용자 확정을 거쳐 완료 상태가 됩니다.

## 훈련 일정의 책임 경계

기본 일정은 [예약 가용성 카탈로그](../../../data/reservation_availability_catalog.json)의 명시적인 요청 시간과 가능 슬롯에서 확인합니다.

- 목록에 없는 요청 시간을 예약 가능으로 간주하지 않습니다. 대안 시간이 있으면 그중에서 선택하게 하고, 없는 경우 다른 일정 확인을 요청합니다.
- 대안 선택은 서버가 안내한 후보와 일치해야 합니다. 모델이 임의로 생성한 새로운 시간을 가능 시간으로 채택하지 않습니다.
- 가용성 공급자 응답은 서버 내부에서 검증됩니다. 모바일은 서버가 조립한 `scenarioState`를 이어 보내며, 공급자 원본을 별도로 외부 입력으로 제공하지 않습니다.
- `RESERVATION_AVAILABILITY_CATALOG_PATH`로 훈련 일정표를 지정할 수 있습니다. 카탈로그가 없거나 스키마가 유효하지 않으면 `AVAILABILITY_PROVIDER_CONFIGURATION_ERROR`로 처리합니다.

## 검증

저장소 루트에서 기본 예약 그래프·라우팅·구조화 검증 테스트를 실행합니다.

```bash
python -m pytest tests/test_hospital_reservation_*.py \
  tests/test_restaurant_reservation_*.py \
  tests/test_hair_salon_reservation_*.py \
  tests/test_study_room_reservation_*.py \
  tests/test_reservation_graph_routing.py
```

주요 검증 범위는 정보 수집과 재수집, 부분 상태 보존, 일정 조회, 대안 선택 계약, 예약 확정 및 종료 처리, 잘못된 모델 출력의 재요청·명시적 실패입니다.

원문 인용, 필드 단위 마스킹, 의미 검증 등 추가 성능 개선은 별도 개발 평가에서 비교하며, 현재 운영 경로에 적용된 기능으로 해석하지 않습니다. 실제 모델의 오갱신률·보류율·응답 지연 비교는 [필드 단위 선택적 보류 개발 결과](../../../docs/portfolio/release_reservation_selective_result.md)와 [평가 이력](../../../docs/portfolio/evaluation_history.md)에 기록합니다.

## 관련 문서

- [공통 LangGraph 실행 구조](../README.md)
- [상태 책임 ADR](../../../docs/architecture/langgraph_call_flow_design.md)
- [프로젝트 실행 및 테스트 안내](../../../README.md)
