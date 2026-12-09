# A/S 사건 구간 학습 데이터 계보 감사

2026-12-09 | 읽기 전용 개발 자료 감사 | 학습 및 새 모델 실행 없음

## 판정 기준

이 문서는 기존 서비스 모델을 유지하면서 사건 원문 구간 판별에 사용할 수 있는 자료의 출처와 검수 범위를 구분한다. E는 위험 사건의 원문 구간, B는 사건의 발생 주체·출처, A는 접수 제품이다. **E가 원문에 존재한다는 사실이나 B의 승인 라벨이 E의 최소·완전 경계 정답이라는 사실을 보장하지 않는다.** 검수 범위가 다른 자료는 재검수 후보로만 세며, 기존 탐색 평가 승인도 전용 모델의 학습 승인으로 확대해서 해석하지 않는다.

아래 집계는 명시적으로 노출된 개발 데이터의 구조, ID, 원문 문자열의 완전 일치 및 원문 구간의 고유 포함 여부만 확인했다. 원문과 인용문은 이 문서에 재기재하지 않는다. 대소문자·구두점·의미 중복을 정규화한 독립성 감사나 신규 사람 검수는 수행하지 않았다.

## 직접 비교 가능한 사건 구간 검수 자료

| 자료 | 원문 발화 | E 구간 | 검수 범위 |
|---|---:|---:|---|
| [ES 사건·출처 개발 자료](../../evals/structured_nlu/data/ai_heldout/as-safety-event-source-v4-exploration-reviewed.v1.json) | 20 | 22 | 사건 목록의 각 원문 구간, 발생 상태, 출처 및 관계; AI 작성·사용자 탐색 평가 검수 |
| [ES 근거 그래프 개발 라벨](../../evals/structured_nlu/data/ai_heldout/as-safety-evidence-graph-v1-development-reviewed.v1.json) | 기존 ES 20건 | 추가 0 | 동일 ES 사건에 연결 근거를 덧붙인 오버레이; 새 발화 아님 |

ES20은 단일 사건 발화 18개, 두 사건 발화 2개로 구성되며, E 구간 22개 모두 원문에 정확히 한 번 등장한다. 발생 상태는 observed 18, nonoccurring 3, uncertain 1이다. 검수 기준과 채택 시점은 [사건·출처 v4 개발 설계](nlu_safety_event_source_v4_method.md)에 기록되어 있다. ES는 이미 개발 실험에 노출되었으며 탐색용으로 승인되었으므로 독립 검증 자료가 아니며 학습 용도 역시 별도 승인·계약 확인이 필요하다.

## 관계·출처 검수 자료의 재검수 후보

### 관계 구절 자료

| 자료 | 원문 발화 | 원문에 한 번 등장하는 E 참조 | 검수 범위 |
|---|---:|---:|---|
| [RE 관계](../../evals/structured_nlu/data/ai_heldout/as-safety-relation-fresh-reviewed.v1.json) + [V 관계](../../evals/structured_nlu/data/ai_heldout/as-safety-relation-v2-fresh-reviewed.v1.json) | 32 | 별도 원문 구절 라벨 없음 | 관계·발생 상태·문장 번호 |
| [RE/V 오라클 구절 오버레이](../../evals/structured_nlu/data/ai_heldout/as-safety-oracle-relation-spans-reviewed.v1.json) | 기존 RE/V 중 24 (RE 11, V 13) | 24 | 관계 판별에 사용할 E 언급 구절; 사건 목록 완전성·최소 경계 재검수 필요 |
| [CO 문맥 소유](../../evals/structured_nlu/data/ai_heldout/as-safety-contextual-owner-reviewed.v1.json) | 14 | 14 | 대상·사건 참조·주체 참조·발생 상태·관계 |
| [NP 열린 제품 관계](../../evals/structured_nlu/data/ai_heldout/as-safety-open-product-relation-reviewed.v1.json) | 12 | 12 | 동일 |
| [BA 제품 관계](../../evals/structured_nlu/data/ai_heldout/as-safety-product-relation-reviewed.v1.json) | 12 | 12 | 동일 |

RE/V 오라클 24개 및 CO/NP/BA 38개는 상기 각 구절의 원문 고유 포함을 확인했지만, 관계 판단용 참조 구절을 E 경계 확정 정답으로 승격하지 않는다. RE/V 나머지 8개는 이 구절 확보량에 더하지 않는다.

### 출처 후보 개발 대조 자료

각 행에는 위험 사건 참조 구절 하나와 B 출처 후보 2개의 승인·미승인 라벨이 있다. 모든 자료의 provenance는 `ai_authored_user_reviewed`이다. 구절의 원문 고유 포함을 검사하였으나, 후보별 승인·미승인은 **B 출처 판단**에 대한 검수이며 E의 최소·완전 경계 정답이 아니다. 음성 B 후보를 사건 경계 음성 후보로 재사용해서는 안 된다.

| 검수 자료 | 사건 참조 행 | B 후보 라벨 | 기존 검수 주제 |
|---|---:|---:|---|
| [adjacent-pad](../../evals/structured_nlu/data/ai_heldout/as-safety-adjacent-pad-reviewed.v1.json) | 11 | 22 | 인접 기기 출처 |
| [attached-device-part-ap](../../evals/structured_nlu/data/ai_heldout/as-safety-attached-device-part-ap-reviewed.v1.json) | 10 | 20 | 연결 기기 부위 |
| [compound-change](../../evals/structured_nlu/data/ai_heldout/as-safety-compound-change-reviewed.v1.json) | 12 | 24 | 복합 변화·출처 |
| [contextual-part-cp](../../evals/structured_nlu/data/ai_heldout/as-safety-contextual-part-cp-reviewed.v1.json) | 9 | 18 | 문맥상 부위 |
| [corrected-air-outlet](../../evals/structured_nlu/data/ai_heldout/as-safety-corrected-air-outlet-reviewed.v1.json) | 10 | 20 | 송풍구 등 정정된 출처 |
| [cross-clause-correction](../../evals/structured_nlu/data/ai_heldout/as-safety-cross-clause-correction-reviewed.v1.json) | 11 | 22 | 문장 간 정정 |
| [device-context-dc](../../evals/structured_nlu/data/ai_heldout/as-safety-device-context-dc-reviewed.v1.json) | 10 | 20 | 기기 문맥 |
| [device-operation-op](../../evals/structured_nlu/data/ai_heldout/as-safety-device-operation-op-reviewed.v1.json) | 11 | 22 | 기기 동작 |
| [device-part-dp](../../evals/structured_nlu/data/ai_heldout/as-safety-device-part-dp-reviewed.v1.json) | 9 | 18 | 기기 부위 |
| [explicit-source-ep](../../evals/structured_nlu/data/ai_heldout/as-safety-explicit-source-ep-reviewed.v1.json) | 8 | 16 | 명시적 출처 |
| [incomplete-action](../../evals/structured_nlu/data/ai_heldout/as-safety-incomplete-action-reviewed.v1.json) | 9 | 18 | 불완전 동작 |
| [modified-origin](../../evals/structured_nlu/data/ai_heldout/as-safety-modified-origin-reviewed.v1.json) | 12 | 24 | 수식된 발원 |
| [multi-event-action](../../evals/structured_nlu/data/ai_heldout/as-safety-multi-event-action-reviewed.v1.json) | 11 | 22 | 복수 사건 후속 행동 |
| [source-scope-sq](../../evals/structured_nlu/data/ai_heldout/as-safety-source-scope-sq-reviewed.v1.json) | 9 | 18 | 출처 범위 |
| [surface-nominal-sn](../../evals/structured_nlu/data/ai_heldout/as-safety-surface-nominal-sn-reviewed.v1.json) | 9 | 18 | 표면·명사구 |
| [temporal-action](../../evals/structured_nlu/data/ai_heldout/as-safety-temporal-action-reviewed.v1.json) | 12 | 24 | 시간 표현·후속 행동 |
| [wire-coordination](../../evals/structured_nlu/data/ai_heldout/as-safety-wire-coordination-reviewed.v1.json) | 13 | 26 | 전원선·사건 경계 |
| [witnessed-origin](../../evals/structured_nlu/data/ai_heldout/as-safety-witnessed-origin-reviewed.v1.json) | 12 | 24 | 목격 문장 발원 |
| 합계 | 188 | 376 | 182개 고유 발화, 고유 사건 참조 188개 |

## 중복 및 확보량의 해석

| 범주 | 고유 발화 | 고유 원문 발화-구절 쌍 | 용도 |
|---|---:|---:|---|
| ES | 20 | 22 | 직접 비교 가능한 기존 사건 구간 검수; 학습 용도 별도 확정 |
| RE/V 오라클 구절 | 24 | 24 | 경계·전체 목록 재검수 |
| CO/NP/BA 관계 참조 | 38 | 38 | 경계·전체 목록 재검수 |
| 18개 출처 대조 자료 | 182 | 188 | 경계·전체 목록 재검수 |
| 합계 | 264 | 272 | 최대 기존 원문 구절 확보량, 학습 샘플 수가 아님 |

18개 출처 대조 파일의 188행은 원문 문자열 기준 182개 고유 발화로 환원된다(중복 원문 행 6개). 각 원문-사건 구절 쌍 188개는 서로 다르다. 따라서 다중 E 구절이 있는 원문에서 한 E의 후보가 다른 E의 정답일 수 있으므로, 원문 단위 전체 사건 목록 검수 및 분할이 필요하다. 네 범주 사이 완전 동일 원문 교집합은 0이었다. 이 검사로 의미적 변형 및 공통 상황 템플릿 중복까지 배제했다고 주장하지 않는다.

기존 20 ES 외 244개 고유 발화의 250개 참조 구절은 **재검수 작업량의 상한 후보**로서, 최종 정답 E 구절 수 또는 신규 독립 사례 수가 아니다. 특히 기존 376개 B 후보 승인 라벨은 위 E 후보 수에 합산하지 않는다. 사건·관계 문장 번호 또는 최종 경로만 검수한 사례도 E 경계 정답 수에서 제외한다. 과거 모델 출력이나 규칙의 판단 결과를 정답으로 승격하지 않는다.

## 봉인 자료 경계

TX·GB 봉인 자료는 기존 [사건·출처 개발 설계](nlu_safety_event_source_v4_method.md) 및 [전이 개발 감사](nlu_safety_transfer_development_audit.md)의 후보 선택 제한에 따라 열지 않았고 학습 가능량에 포함하지 않았다. 그 외 미노출·동결된 평가 세트도 원문·정답 본문을 확인하거나 재사용하지 않았다. 추가 학습·독립 검증 데이터가 필요하면 기노출 자료 재검수와 별도로 사용자 승인 아래 새 발화·전체 사건 구절을 확정하되, 개발 후보 선택과 독립 평가를 분리한다.
