# A/S 위험 출처와 접수 제품의 관계 개발 평가

사용자 검수 [BA01–BA12](nlu_safety_product_relation_pair_review.md)를 `cff69a5`의 [정답 파일](../../evals/structured_nlu/data/ai_heldout/as-safety-product-relation-reviewed.v1.json)에 고정했다. 두 규칙에 원문과 검수된 A·E·B 구절만 제공했다. 기준선은 접수 대상 명칭이 B에 포함되면 current, 이외는 unknown을 출력하는 단순 문자열 규칙이다. 과거 실모델 결과와 동일한 실행 방식이 아니다.

| 지표 | 기준선 | 관계 규칙 |
| --- | ---: | ---: |
| BA 전체 관계 일치 | 5/12 | 12/12 |
| BA current | 2/6 | 6/6 |
| BA other | 0/3 | 3/3 |
| BA unknown | 3/3 | 3/3 |
| BA 대비쌍 | 1/6 | 6/6 |
| BA 관찰된 현재 위험 관계 누락 | 4/5 | 0/5 |
| BA 다른/불명 출처의 current 오판 | 0/6 | 0/6 |
| RE/V 전체 관계 일치 | 8/22 | 22/22 |
| RE/V current | 8/16 | 16/16 |
| RE/V other | 0/6 | 6/6 |
| RE/V 관찰된 현재 위험 관계 누락 | 6/13 | 0/13 |
| RE/V 대비쌍 | 0/3 | 3/3 |

명시된 제품 이름, 소유자, 전용 부속품, 실제 작동 대상, 앞 문장의 제한된 지시 관계를 판별하고 소속 불확실 문구를 구분했다. 제한적인 제품·부위 어휘와 문형을 사용하는 개발 후보로, 목록 외 제품 및 복수 실체에 대한 일반화는 추가 검증이 필요하다. 발생 불확실과 소속 불확실을 분리하고, BA11에서 current로 판정하더라도 위험 발생 자체를 확정하지 않는다.

원문 구절을 검수값으로 제공한 조건부 관계 개발 관문에서 과거 RE/V의 관계 기준(현재 15/16 이상, 관찰된 현재 13/13, 다른 제품 6/6, 대비쌍 3/3)을 충족했다. 서비스 전체 관문은 아직 평가하지 않았다. 다음 단계는 실제 추출 결과 E/B와 제품 관계를 연결하고, 미노출 신규 발화에서 관계 및 최종 안전 경로를 측정하는 것이다.

[후보별 결과](../../evals/structured_nlu/results/as-safety-product-relation-evaluation.v1.json)는 `python -m experiments.as_safety_product_relation_evaluation`으로 재현한다. 모델 호출 및 클라우드 실행은 없다.
