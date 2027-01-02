# 언어 모델과 출력 검증

## 모델의 역할

상세 업무의 발화 분석은 [Hugging Face 공급자](../../llm/huggingface_provider.py)의 Kanana 1.5 2.1B Instruct 2505를 사용한다. 고정 리비전은 [환경 예시](../../.env.example)에 있다. 모델은 `intent`, `user_action`과 이번 턴 필드를 반환한다. 서버는 검증된 상태에서 도메인 응답을 조립한다.

등록형 시나리오는 [구조화 대화 생성](../../services/flow/scenario/)을 사용하며 기본 제공자는 [OpenAI 클라이언트](../../llm/client.py)다. 계속·종료 행동도 계약으로 검사한다.

## 구조화 출력 검사

```mermaid
%%{init: {"theme": "neutral", "themeVariables": {"fontSize": "13px"}, "flowchart": {"nodeSpacing": 18, "rankSpacing": 24, "padding": 9, "useMaxWidth": true}}}%%
flowchart TD
    Raw["모델 원문"] --> Parse["JSON 파싱"]
    Parse --> Keys["키와 타입 및 허용 코드"]
    Keys --> Action["현재 상태의 행동과 필드 계약"]
    Action --> Source["지원 표현의 원문 근거"]
    Source --> Update["상태 갱신과 서버 응답"]
    Parse -->|"실패"| Retry["최대 한 번 재시도"]
    Keys -->|"실패"| Retry
    Action -->|"실패"| Retry
    Retry -->|"다시 검증 실패"| Error["명시적 API 오류"]
```

[공통 검증기](../../llm/structured_output.py)는 파싱 실패와 행동·필드 불일치를 구분해 재시도 지시를 만든다. 빠진 키를 채울 때 원래의 단일 값이 달라지면 거부한다. 정보 수집을 다시 요청한 응답으로 사용자 확인이나 취소를 대신할 수 없다. [실패 응답 분석](../portfolio/release_gn_contract.md)

## 원문과 상태 갱신

- **신규 정보** — 비어 있는 항목에 제안한 값을 받는다. [원문 근거 검사](../../services/flow/service_workflow/source_delta.py)는 문의 목적, 증빙 여부와 희망 조치 등 지원하는 항목을 발화와 대조한다. 검사 후 새 값이 없으면 정보 제공으로 처리하지 않는다.
- **기존값 변경** — 예약·교수 통화에서 새 값과 함께 기존값 변경이 제안되면 [필드 근거](../../llm/field_evidence.py)를 확인한다. 날짜나 수량은 표기가 달라도 같은 값일 수 있다. ‘세 명’과 ‘3명’을 구분 없이 비교하는 처리는 지원 문형에 한정한다.
- **기존값 반복** — [재배달 수집 복구](../../services/flow/service_workflow/output_recovery.py)는 모델이 그대로 되풀이한 주문 정보를 제외한다. “사진은 없어요. 재배달은 아직 생각 중이에요”를 재배달 선택으로 저장하지 않는다. 주문번호가 충돌하면 자동으로 복구하지 않는다.

[첫 턴 실측](../portfolio/release_gn_source.md) · [필드 변경 검사](../../tests/test_flat_source_delta.py) · [반복값 복구 검사](../../tests/test_followup_delta_recovery.py)

## 위험 진술의 서버 보호

A/S는 관찰된 현재 위험, 다른 기기 위험, 가정 질문과 출처 불명을 구분한다. 지원하는 위험 표현은 모델 호출 전에 보호 상태로 이동한다. [위험 판단](../../services/flow/service_workflow/hazard_evidence.py), [연결 노드](../../services/flow/service_workflow/nodes.py), [P0 평가](../portfolio/release_p0_safety.md)에 적용 범위가 있다.

## 검증 자료

- [계약 테스트](../../tests/test_structured_turn_contracts.py) — 행동과 필드 조합, 변경 대상.
- [재시도 테스트](../../tests/test_turn_repair.py) — 키 보완, 값 보존과 제어 행동 제한.
- [공통 수집 테스트](../../tests/test_workflow_source_delta.py) — 증빙과 선택의 명시적 근거.
- [구조화 NLU 평가](../../evals/structured_nlu/README.md) — 출처, 정답 검수와 평가 경계.
- [후보별 의미 적합성 판별 실험](../portfolio/nlu_safety_span_pointwise_development_result.md) — 후보 선택의 의미 판별 진단.

[설치](../setup/README.md) · [평가 안내](../evaluation/README.md) · [문서 안내](../README.md)
