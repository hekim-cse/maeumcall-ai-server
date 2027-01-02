# 대화와 저장 오류 진단

## 확인했는데 예약 가능 시각이 나오지 않을 때

먼저 응답의 `conversationState`와 `scenarioState.availability_status`를 함께 본다. `confirming_info`에 머물렀다면 조회 행동이 선택됐는지 확인한다. `reservation_unavailable`이면 조회는 끝났으므로 대안 목록을 확인한다.

병원과 식당은 허용하지 않는 행동으로 요청이 실패했고 미용실과 스터디룸은 조회가 시작되지 않았다. [예약 단계별 처리](../architecture/README.md)와 [실측 원인](../portfolio/release_gn_lookup.md)을 비교할 수 있다.

## JSON은 유효한데 요청이 실패한 경우

15개 실패 요청을 재현하자 응답 30개 모두 파싱됐지만, 현재 단계에서 허용하지 않는 행동과 기존값 재제출 등으로 실패했다.

[검증기](../../llm/structured_output.py)는 키·타입, 행동과 필드 조합, 재시도에서 변경할 수 있는 범위를 나눠 검사한다. 재시도 후에도 실패하면 상태를 보존하고 [오류 코드](../api-contract.md#오류-응답)를 확인한다. [원인 분류와 재현](../portfolio/release_gn_contract.md), [PR #241](https://github.com/hekim-cse/maeumcall-ai-server/pull/241)에 구현과 한계를 기록했다.

## 입력하지 않은 정보로 다음 단계에 진입한 경우

상세 업무의 첫 턴에 날짜와 시각, 구체적 질문, 증빙 여부와 재배달 희망을 추정한 사례가 나왔다. 필수 항목이 채워져 서버가 너무 일찍 확인 단계로 이동했다. 이후 수집값을 원문 근거와 대조하고 근거가 부족하면 공란 또는 보류로 유지했다.

또 이름을 제공한 다음 턴에서 모델이 기존 날짜와 시술을 바꾸기도 했다. 같은 갱신기에서 신규 수집과 기존값 변경을 구분하고, 변경에는 해당 필드의 원문 근거를 확인하도록 보완했다. 문자열 일치만으로는 시각·수량 정규화를 놓쳐 동치 비교와 필드별 부정 범위 테스트를 추가했다.

변경 결과는 [전체 평가](../portfolio/release_gn_source.md), 구현은 [필드 근거 검사](../../llm/field_evidence.py)와 [개발 PR #242](https://github.com/hekim-cse/maeumcall-ai-server/pull/242)에서 확인한다.

## 위험 처리가 모델 실패에 막힌 경우

제품명 오인과 출력 계약 실패로 실제 위험 턴이 보호 상태에 도달하지 못했다. 지원하는 실제 위험은 모델 전에 서버가 판별하도록 연결했다. 동시에 다른 기기의 위험, 가정 질문과 출처 불명도 나눴다.

[P0 실험](../portfolio/release_p0_safety.md) 뒤 [가정형 질문 실험](../portfolio/release_hq.md)을 진행한 이유는 위험 오판을 피했어도 사용자의 질문에 답하지 않는 문제가 남았기 때문이다. 보호 상태 도달과 응답 의미를 각각 확인하고 지원하지 않는 표현은 한계로 기록한다.

## 음성 기준선의 메모리와 파일 저장 한계

기존 JSON 파일과 프로세스 메모리는 재시작과 다중 프로세스에서 진행 중 샘플을 보존하기 어려웠다. 확정 기준선 저장과 샘플 삭제도 원자적으로 묶이지 않았다. PostgreSQL의 사용자별 행 잠금과 트랜잭션으로 이를 연결했다. 파일 이관은 dry-run과 적용을 분리하고 전체 실패 시 롤백한다.

[저장 설계](../architecture/voice_baseline_postgresql.md), [실제 DB 테스트](../../tests/integration/test_postgres_baseline_repository.py)에 동시 쓰기와 확정·삭제 경계를 남겼다.

[평가 이력](../portfolio/evaluation_history.md) · [문서 안내](../README.md)
