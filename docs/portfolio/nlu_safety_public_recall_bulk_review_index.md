# 공개 리콜 185개 그룹과 신규 가상 발화 306개 검수 안내

2026-12-11 | 개발 전용 초안 | 사용자 채택 전, 모델·학습 미실행

## 원천 및 계보 감사

[기존 잠정 배정](nlu_safety_public_recall_source_intake.md)의 공고 187개/185그룹 전체를 동일 공식 CSV의 선택 필드 해시 및 전체 파싱 행 해시로 재검증했다. 187/187 모두 일치했고 185개 초기 의도를 보존했다. 이 수치는 개별 웹페이지 확인 187/187을 뜻하지 않는다. 연간 REST 조회가 시간 초과되었고, 공식 CSV 목록에 근거하며, 별도로 HP/Fujitsu 관련 공식 공고 4개를 개별 대조했다. 서로 다른 공고의 동일 제품/캠페인 여부가 확정되지 않아 보류를 유지한다. 기존 공개 파일럿 12개와 정확 ID 중복 0개.

원천 문구·제품·모델/발행자 비교 17,391쌍(동일 학습 의도 9,730, 동일 검증 의도 1,081, 교차 의도 6,580), 유사성 검토 대상 86쌍. 동일 제목 0개, 정규화 제품명 동일 2쌍, 제목 템플릿 일치 18쌍. 원천 감사의 보류 38개와 계보 감사의 보류 24개 합집합 44개로 기존 배정을 유지한 채 작성에서 제외했다. 보류 44개(학습 의도 34, 검증 의도 10) 및 유지 106/35개. 같은 위험 종류라는 이유로 자동 동일 계보를 확정하지 않으며 원천 의미적 독립성은 아직 미증명이다.

## 액체 누출 유형 보완

별도 공식 공고 12개(학습 의도 8, 검증 의도 4)를 추가했으며 기존 187개 및 파일럿 12개 공고 번호와 충돌하지 않는다. 실제 공식 페이지와 CSV를 대조했다. 과거 공고 10개(2015년 이전), 물/액체 유입 및 외부/내부 누출 중심, 오일 1개(학습 의도), 냉각수 0개. 전문 수중 제품 LV01/LV02는 서비스 범위 확인 전 보류한다. 역사적 자료와 실제 고객 발화를 구분한다. 별도 7개 원천 그룹은 이전 번호/범위/액체 유형 불확실성으로 생성에 사용하지 않았다.

## 가상 발화 및 사건 검수

| 범위 | 학습 의도 | 검증 의도 | 합계 |
|---|---:|---:|---:|
| 원천 그룹(기존 유지+보충) | 114 | 39 | 153 |
| 가상 발화 | 228 | 78 | 306 |
| 관찰 사건 | 91 | 22 | 113 |
| 불확실 사건 | 26 | 16 | 42 |
| 명시적 미발생 | 48 | 19 | 67 |
| 구체 위험 없음 | 63 | 21 | 84 |

222개 사건 인용이 하나의 절에 유일하게 존재하는지 전수 검사했다. 두 인용의 절 경계를 바로잡고(BRT029-A, BRT043-A), 실제 발생/불확실 및 제품 부위가 불분명한 네 건(BRT036-A, BRT049-A, BRT084-A, BRT094-A)을 독립 검수 후 의미에 맞게 수정했다. BRT084-A는 감전 여부 불확실로 변경했다. BRV004-A·LV04-A 등 실제 감각/주변 상태와 특정 제품의 위험 발생 여부를 구분하는 정답 방향은 사용자 검수 대상이다.

## 신규 발화 중복 및 의미 검수

기존 기노출 324개와 신규 306개 99,144쌍, 신규 내부 46,665쌍(교차 17,784 포함) 비교. NFC/공백 정규화 완전 중복 0, 문자 trigram Jaccard 0.30 이상 0. Kiwi 마스킹 문형 유사도 0.70 이상 과거 대비 9쌍 및 신규 내부 52쌍(그중 교차 19쌍)은 실제 원문·상황을 수동 검토했다. 61개 경고 중 4쌍 관련 교차 설계는 보수적으로 보류, 10쌍은 같은 의도의 스트레스 계열, 나머지 47쌍은 동일 사건 재서술로 확정되지 않은 일반 표현/같은 위험 범주 등의 유사성이다.

| 추가 분할 보류 원천 | 제안 |
|---|---|
| BRT005 | 전등 동작 실패 및 감전 미발생의 교차 분할 대조 설계 유사 (BRV014/BRV029). |
| BRV014 | 조명 동작 실패와 감전 미발생의 교차 분할 대조 설계 유사 (BRT005). |
| BRV029 | 일반 고장 후 감전 미발생 서술이 BRT005/BRV014 계열과 가까워 보수적 보류. |
| BRT101 | 조명 부속품 문의와 떨어지지 않았다는 교차 분할 대조 구조 유사 (BRV009). |
| BRV009 | 조명 부속품 문의와 떨어지지 않았다는 교차 분할 대조 구조 유사 (BRT101). |
| LT05 | 전기/배터리 공간의 물 유입 미발생 대조 구조가 LV01와 유사해 보수적 보류. |
| LV01 | 전문 수중 전자기기 서비스 범위 미확정, 전기 공간의 물 유입 미발생 대조 LT05와 유사. |
| LV02 | 전문 다이빙 컴퓨터 서비스 범위 미확정. LV01와 같은 broader stress family. |

보류를 제외한 발화는 222/68개(290개), 원천은 111/34개(145개)다. 같은 의도 안의 명시 스트레스 계열(유사 문형과 위험 맥락, 보충 원천 파생 관계)을 함께 묶는 민감도 계산은 102/32개다. 숫자상 예비 100/30 목표는 넘지만 실제 독립 발화 출처를 입증하지 않으며, 공통 AI 작성 계보를 한 묶음으로 보면 독립 검증을 입증할 수 없다. 검수 전 306개에는 신규 승인 음성 후보가 없고 학습/검증 할당이 확정되지 않았다.

## 검수 자료

- [185개 원천·44개 보류 및 누출 보충 검수표](nlu_safety_public_recall_bulk_source_review.md)
- [학습 의도 A 발화 106건](nlu_safety_public_recall_bulk_train_a_review.md)
- [학습 의도 B 및 누출 발화 122건](nlu_safety_public_recall_bulk_train_b_review.md)
- [검증 의도 및 누출 발화 78건](nlu_safety_public_recall_bulk_validation_review.md)

검수 후 사용자 채택한 발화/사건/보류를 고정하고 정확 구간 후보 생성 및 신규 음성 검수, 학습 준비도 재판정을 진행한다. 이번 단계에서는 원장 채택·데이터셋 확정·서비스 또는 봉인 모델 호출을 하지 않았다.

## 구조화 초안 및 감사 해시

- [bulk-authoring-roots.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/bulk-authoring-roots.v1.json): `9f6dfa4c473f87098fe1dd556f24953bbef7bf510b48c12bea75dec494ecc4ba`
- [lineage-audit.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/lineage-audit.v1.json): `ebb0e8fe01aa5f6b623e62a5e7c5f6c954d11eaa3c4e24ac3d78f000ce1ebc89`
- [liquid-supplement-roots.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/liquid-supplement-roots.v1.json): `393c55f5e2e73caff7ae3af9a6e2fa4a6173efb82ed0ba38a9fafbb62ef0bd31`
- [source-audit.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/source-audit.v1.json): `92ae203965064ec99c3b8f03099bbb56bb291fa1e4534b660a19254fc30cc473`
- [targeted-page-audit.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/targeted-page-audit.v1.json): `1db36512e3eeeabd9a33a2f424d816f2dd9852f4c7a9b64390b57b30cf06d315`
- [train-a-utterances.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/train-a-utterances.v1.json): `795baa02edbb3d771141860e76d09c7b287a9dc1d1be73f96542618e2acbbf19`
- [train-b-utterances.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/train-b-utterances.v1.json): `b457eb23b41459a5a272b7dd1eb794afcd6f2952a99ef74cebb131ff96b60ee2`
- [utterance-pre-review-audit.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/utterance-pre-review-audit.v1.json): `d4d9baab2ac510e94e69f3430dbd7a97a173227862c88589c328b12dfb4abbc6`
- [utterance-semantic-review.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/utterance-semantic-review.v1.json): `85d78c1832599692b92cfa7595963e187a62622efd1cecb352740b0257510272`
- [validation-utterances.v1.json](../../evals/structured_nlu/drafts/public_recall_bulk_review_v1/validation-utterances.v1.json): `77af0492eee7a7e67ede9b5797124d3632680f919fd648542d179a4995ec6c0e`
