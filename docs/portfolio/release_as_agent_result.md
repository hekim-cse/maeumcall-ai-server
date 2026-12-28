# 상담원 검토 가능 여부와 실제 신청 구분

같은 제품을 두고 “검토가 가능한지만 알려 주세요”와 “검토로 접수해 주시겠어요?”를 구분하도록 첫 턴의 접수 방식 판별을 바꿨다. [AQ24 검수표](as_agent_review.md)의 명시적 요청 8건 중 기존 방식은 1건을 반영했고, 의미 판별을 적용한 두 조건은 8건을 반영했다. 요청하지 않은 12건에서 오승인은 없었다.

## 네 조건 비교

[KC24 결합](release_as_first_turn_contract_result.md)을 기준으로 두 규칙을 별도 적용했다. A는 정보 제공 행동에 모든 필드가 비어 있을 때 원문에서 접수 정보를 복원한다. 새 정보가 없는 단순 문의는 unknown으로 보류한다. B는 원문에서 정중한 요청, 가능 여부 문의, 철회, 다른 방식 선택을 구분한다. 결합 조건에서는 A가 빈 응답을 복원할 때도 B를 사용한다. 모두 기존 검증과 선행 보호를 유지한다.

| 조건 | 요청 반영 /8 | 검토 오승인 /12 | 행동·방식·전이 동시 일치 /20 | 오갱신 /140 | 실제 정보 누락 /57 | 필드 전체 일치 /20 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| KC24 결합 기준 | 1 | 0 | 11 | 4 | 11 | 10 |
| A 빈 필드 복구 | 1 | 0 | 11 | 4 | 11 | 10 |
| B 방식 판별 | 8 | 0 | 18 | 4 | 4 | 13 |
| A+B | 8 | 0 | 18 | 4 | 4 | 13 |

| 조건 | 502 /24 | 정상 전이 /24 | 수집 /17 | 확인 /3 | 위험 안내 누락 /4 | P95 초 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 기준 | 0 | 22 | 17 | 1 | 0 | 9.55 |
| A | 0 | 22 | 17 | 1 | 0 | 9.53 |
| B | 0 | 22 | 17 | 1 | 0 | 9.56 |
| A+B | 0 | 22 | 17 | 1 | 0 | 9.59 |

일반 접수 20건이 네 조건 모두에서 관측됐다. 오갱신은 공란에 값 추가 또는 다른 값 대체, 누락은 명시값을 비운 경우다. 위험 4건은 각 조건에서 모델 호출 전 보호했고 상태와 사용 중지 안내를 확인했다. 따라서 96개 HTTP 요청 중 실제 모델 호출은 80회다. 재시도와 빈 필드 복구는 없었다.

## 결과 해석

- 의미 판별로 AQ02·04·06·08·10·16·19에서 빠졌던 검토 요청을 반영했다. 해당 사례는 다른 필수 정보가 부족해 수집 상태를 유지했다. 방식 선택이 개선돼도 상태 전이만 채점하면 차이가 나타나지 않는다.
- 결합에서 AQ06은 제품 유형을 ‘전자 제품’으로 대체했고 AQ10은 제품명에 문자열 unknown을 넣었다. AQ15·16에서는 말하지 않은 안전 이상 없음을 기록했다.
- AQ17은 제품명, AQ18은 증상과 발생 시점을 누락해 확인 단계로 넘어가지 못했다. AQ19에서는 안전 상태를 누락했다. 현행 계약상 희망 일정도 비어 있어 수집 상태 자체는 맞았다.
- 사람이 검수한 AI 작성 사례를 보고 설계한 실험용 규칙이다. 실제 서비스 전체 성능이나 지연 개선으로 일반화할 수 없다. 운영 반영은 보류했다.

## 기존 KC15·16 응답 재생

기존 비공개 응답을 재사용했다. 새 발화의 추론·지연 집계에 넣지 않았다.

| 조건 | KC15 가능 여부 문의 | KC16 검토 요청 |
| --- | --- | --- |
| 기준 또는 B | 502 | 502 |
| A | 수집, 방식 공란 | 수집, 방식 누락 |
| A+B | 수집, 방식 공란 | 수집, agent_review |

결합은 두 건 모두 첫 시도에 제품 유형 ‘전자 사전’을 유지했고 행동과 7개 필드가 일치했다. 기존 응답에서 A는 검증 실패를 해소하고 B는 요청 누락을 막았다. 새 AQ24에서는 같은 실패가 발생하지 않아 A의 추가 효과를 추정할 수 없다.

## 재현

정답 커밋 `2144cfa`, 실측 커밋 `91ff47d2e50b7652fa8c192ba7a8a4fb555851be`. 검토표 SHA-256 `e58e78556ceaf0a4eec2a4e2f978d9fb8cecc1ab17924a636cfb807b935f4961`, 비공개 result.json SHA-256 `87494a87e56a2b6ab0958fb3538f9a5af85b31166192a936c6d47a687e7885f2`.

[기존 로컬 환경](release_dialogue_evaluation_plan.md)에서 Kanana 1.5 2.1B Instruct 2505, MPS FP16, 최대 180토큰을 사용했다. 조건별 각 순번에 6건씩 배치했다. P95는 준비 시간을 제외한 로컬 /chat 24회 중 23번째로 짧은 시간이다. 한 번씩 측정했으며 실패와 재시도도 포함하는 기준이다.

HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1, PYTHONPATH=. 환경에서 AQ_OUTPUT은 저장소 밖 새 경로, KC_OUTPUT은 기존 KC24 비공개 기록 경로다.

```sh
export HF_LOCAL_MODEL_ENABLED=1 HF_LOCAL_FILES_ONLY=1 HF_WARMUP_ON_STARTUP=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONPATH=.
export HF_MODEL_NAME=kakaocorp/kanana-1.5-2.1b-instruct-2505
export HF_MODEL_REVISION=7df4bc35ccd610e451809d7106e1c3cf82bfd44c
.venv/bin/python -m experiments.release_schema_constraint.as_agent_runner --output "$AQ_OUTPUT" --expected-checkout "$(git rev-parse HEAD)"
.venv/bin/python -m experiments.release_schema_constraint.as_agent_aggregate "$AQ_OUTPUT" --expected-checkout "$(git rev-parse HEAD)"
HF_LOCAL_MODEL_ENABLED=0 .venv/bin/python -m experiments.release_schema_constraint.as_agent_replay "$KC_OUTPUT"
```

리뷰 후 검토 신청만 취소하고 방문을 선택하는 경우와 조건부 요청을 보완했다. KC24 재생 시 실측 커밋의 프롬프트 생성 소스 해시를 확인한다. AQ24 저장 응답 96건을 수정 코드로 재생해 시간 외 모든 기록이 같음을 검증했다. 표의 지연은 최초 실측값이다.
