# G1 대화 중단 원인 감사

[운영 통합 후 G1](release_as_intake_integration.md)의 156턴 중 86턴을 시도했다. 그중 32턴이 HTTP 502와 `AI_RESPONSE_VALIDATION_FAILED`로 끝났다. 이후 실행하지 못한 70턴은 별도로 둔다. 같은 턴에서 두 번 실패해도 한 건으로 센다.

## 판정 범위

- 등록형 11건은 `e573bf6` 실측의 원래 모델 응답을 [기존 검증 규칙](https://github.com/hekim-cse/maeumcall-ai-server/blob/e573bf6/services/flow/scenario/graph.py)과 대조했다. 첫 응답 11개는 모두 JSON 파싱에 실패했다. 재시도 10개는 행동과 답변을 반환했지만 `etiquette_tip` 키가 없었다. 당시 [optional_string](https://github.com/hekim-cse/maeumcall-ai-server/blob/e573bf6/llm/structured_output.py)은 값에 null을 허용하면서 키 자체는 요구했다.
- 상세 업무 16건과 A/S 안전 5건은 당시 HTTP 요청과 오류 응답만 남았고 생성문이 없다. `5679463`에서 해당 요청의 직전 상태와 대화 이력을 그대로 넣어 Kanana로 별도 재추론했다. 따라서 이 21건의 원인은 재현 실행에서 관찰한 것이며 원래 생성문과의 동일성은 확인할 수 없다.
- 분류 기준은 재시도 출력에서 검증기가 처음 거부한 사유다. RD03과 RD04는 최초 응답에서 허용되지 않은 행동을 내고 재시도에서 행동과 필드가 충돌했다. 키 오류를 고친 뒤 드러나는 다른 오류는 이 표에 합산하지 않는다. 오류 해소만으로 필드 의미나 대화 성공이 보장되지는 않는다.

## 최종 검증 실패 분류

| 원인 | 건수 | 대화 ID |
| --- | ---: | --- |
| 등록형 JSON 파싱 실패 | 1 | RD17 |
| 등록형 조언 키 누락 | 10 | RD18, RD19, RD20, RD21, RD22, RD23, RD25, RD26, RD27, RD29 |
| 현재 상태에서 허용하지 않는 행동 | 3 | RD01, RD02, RD05 |
| 행동에 허용되지 않은 이번 턴 필드 포함 | 2 | RD03, RD04 |
| 정정 행동 없이 정정 대상 지정 | 1 | RD08 |
| 신규 정보 행동으로 기존 필드 재전송 | 4 | RD13, RD15, RS03, RS07 |
| 정정 대상 키 자체가 없음 | 2 | RD10, RD11 |
| 업무 필드 키 누락 | 9 | RD06, RD07, RD09, RD12, RD14, RD16, RS02, RS06, RS08 |
| 합계 | 32 | 등록형 원본 11건과 상세 재현 21건 |

누락된 키가 첫 거부 사유인 경우는 21/32건이다. 키를 복원할 때 값은 새로 만들어내지 않고 기존 상태와 행동 계약을 다시 확인해야 한다. RD14는 점검 후 조치 키도 없고 신규 정보에 정정 대상까지 담았다. RS02는 불꽃을 증상으로 기록하면서 안전 상태 등 다섯 키를 생략했고, RS03은 배터리 변형을 말한 턴에 이미 수집한 제품과 모델을 다시 채웠다. RS05는 HTTP 200에서 다른 제품에 경고를 낸 의미 오류로 이 표에서 제외했다.

## 감사 재현

원래 평가와 같은 로컬 Kanana로 상세 실패 21건의 기존 요청을 각각 한 차례 다시 제출했다. 각 요청에서 최초 응답과 검증 실패 후 한 번의 재시도를 수집했고 21건 모두 다시 502였다. 모델 성능 비교의 새 표본에는 포함하지 않았다.

비공개 기록 보유자는 저장소 루트에서 다음 명령으로 원문 공개나 재추론 없이 집계할 수 있다. [감사 스크립트](../../scripts/audit_release_failures.py)는 입력 세 개의 SHA-256과 실패 ID 및 순서를 검사하고 분류별 건수와 대화 ID/턴 번호만 출력한다. 입력 파일은 공개 저장소에 포함하지 않는다.

```sh
.venv/bin/python -m scripts.audit_release_failures "$HOME/.cache/maeumcall-evaluation-evidence"
```

- `release-g1-kanana-32-lr-e573bf6/raw_dialogue.jsonl`에서 HTTP 502와 계약 오류 코드를 확인한다.
- `release-g1-kanana-32-lr-e573bf6/registered_completions.jsonl`에서 동일 ID와 턴의 등록형 응답을 찾는다.
- `recovery-5679463-v1/probe.jsonl`에서 남은 각 ID의 두 번째 응답에 기록된 검증 오류를 확인한다.
