# 교수님 통화 시나리오

## 목적과 적용 범위

면담 예약, 과제 문의, 결석 사유 전달을 서로 다른 상태·필드 계약으로 처리하는 세부 통화 시뮬레이션입니다. 실제 교수님 일정 등록, 수업 시스템 조회, 출결 처리는 수행하지 않습니다.

| 시나리오 | 필수 정보 | 업무 디렉터리 |
| --- | --- | --- |
| 면담 예약 | 목적(`appointment_purpose`), 날짜(`date`), 시간(`time`), 학생 이름(`user_name`) | [appointment/](appointment/) |
| 과제 문의 | 수업명(`course_name`), 과제 주제(`assignment_topic`), 구체적 질문(`question`), 학생 이름 | [assignment/](assignment/) |
| 결석 사유 전달 | 수업명(`class_name`), 결석 날짜(`absence_date`), 사유(`absence_reason`), 학생 이름 | [absence/](absence/) |

## 처리 구조 및 계약

```text
사용자 발화
  → Kanana 구조화 출력
  → 현재 상태·행동별 JSON 키와 필드 계약 검증
  → 필수 정보 확인 및 상태 전이
  → 교수님 응답 정책과 추천 답변
  → scenarioState 반환
```

[공통 그래프 조립기](common/graph.py)는 `extract_info`, `decide_state`, `generate_response`, `attach_replies` 순서만 정의합니다. 각 시나리오가 자체 정보 추출, 상태 판단, 응답 및 추천 답변을 제공합니다.

모델은 이번 턴에 사용자가 제공한 값과 `user_action`을 구조화합니다. 서버는 허용된 행동과 필드 타입을 검증하고 해당 필드만 상태에 병합합니다. 일반 수집에서 null인 값은 이전값을 유지합니다. 명시적 변경 행동은 지정 필드를 갱신하거나 null로 초기화해 재수집할 수 있습니다.

계약 위반은 오류 원인을 포함해 한 번 재요청하고, 반복 실패는 HTTP 502 `AI_RESPONSE_VALIDATION_FAILED`로 반환합니다. 모델이 오류를 반환한 경우 임의의 정보로 업무를 진행하지 않습니다.

## 대표 상태 흐름

| 업무 | 상태 전이 |
| --- | --- |
| 면담 예약 | `collecting_appointment_info` → `confirming_info` → `appointment_confirmed` → `closing` → `END` |
| 과제 문의 | `collecting_assignment_info` → `answering_assignment_question` → `closing` → `END` |
| 결석 사유 전달 | `collecting_absence_info` → `confirming_absence_info` → `absence_noted` → `closing` → `END` |

- 면담 예약과 결석 사유 전달은 필수 정보가 수집된 뒤 별도의 사용자 확인을 받아 완료 상태로 이동합니다. 확인 단계에서 단일 필드 변경 요청을 받으면 해당 필드를 수정하고, 누락된 경우 다시 수집합니다.
- 과제 문의의 후속 질문 행동(`ask_follow_up`)은 과제 주제와 질문만 이번 턴 필드로 허용합니다. 제공된 값을 병합하며 수업명·학생 이름은 유지합니다. 실제 수업 공지를 조회하거나 그 내용을 근거 없이 생성하는 흐름이 아닙니다.
- 결석 사유 전달은 다른 수업과의 혼동을 줄이기 위해 수업명을 필수 필드로 검증합니다. 상태의 `absence_noted`는 훈련상 전달 완료입니다.

교수님 역할의 응답은 시나리오별 `response_policy.py`가 검증된 상태를 기반으로 구성합니다. 생성 문장이 상태 전이를 다시 결정하지 않습니다.

## 검증

저장소 루트에서 다음 테스트를 실행합니다.

```bash
python -m pytest tests/test_professor_*.py
```

주요 검증 범위는 필수 정보 수집, 부분 갱신, 단일 필드 변경, 후속 질문, 상태별 허용 행동, 오류 전파, 완료·마무리·종료 및 모바일 `scenarioState` 보존입니다. 기본 테스트의 상태 전이·계약 검증과 실제 모델 평가 결과는 구분합니다.

## 관련 문서

- [공통 LangGraph 실행 구조](../README.md)
- [프로젝트 실행 및 테스트 안내](../../../README.md)
- [대화 상태 책임 및 설계 ADR](../../../docs/architecture/langgraph_call_flow_design.md)
- [실모델 및 개발 평가 이력](../../../docs/portfolio/evaluation_history.md)
