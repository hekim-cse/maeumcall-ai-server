# ACQ24 후보 음성 채택과 계보 분할 v2

2026-12-10 | AI 작성·사용자 채택 개발 자료 | 학습·모델 호출 미실행

## 검수 결정

사용자는 [후보 95개 검수표](nlu_safety_span_acq_candidate_negative_review.md)의 음성 59개 및 보류 36개를 제안대로 채택했다. [원문·사건 구간 채택 및 v1 분할](nlu_safety_span_acq_adoption_split.md) 및 고정 후보 격자는 보존한다.

| 항목 | 학습 의도 | 검증 의도 | 합계 |
|---|---:|---:|---:|
| 발화 | 16 | 8 | 24 |
| 채택 사건 구간 전체 | 14 | 6 | 20 |
| 가시 후보 포함 양성 | 11 | 5 | 16 |
| 미생성 양성 | 3 | 1 | 4 |
| 승인 음성 | 40 | 19 | 59 |
| 보류 | 23 | 13 | 36 |
| 후보 선택용 승인 샘플 | 51 | 24 | 75 |
| 미검수 후보 | 0 | 0 | 0 |

not_exact는 기존 채택 정확 경계와 일치하지 않는 명시 검수 후보다. 위험 존재 여부의 음성이라는 의미가 아니다. 보류 36개는 의미 라벨 공란 및 후보 선택 대상 제외로 유지한다. 전체 20개 기존 정답 인용 및 발생 상태, 6개 무사건 발화 판단은 그대로 보존한다.

AT05-E01, AT10-E01, AT11-E02, AV03-E01은 기존 고정 후보 격자 미생성 상태 및 후보 선택 제외를 유지한다. 정답을 후보 형태에 맞춰 자동 수정하거나 허용 대체 경계로 승격하지 않는다.

## 계보 기반 분할 갱신

v1의 사전 배정 16/8 발화 및 실제 작성 맥락 2/1, 계보 교차 0, 공통 AI 계보 민감도 분석에서 24개 단일 그룹이라는 결과는 그대로 보존한다. 새로 승인한 후보 ID만 각각 원본 발화가 속한 같은 분할에 배정한다. 기존 TR/ND 276개 및 v4 분할, 기존 봉인 평가 자료를 변경하거나 합치지 않았다.

전체 사건 완전성 및 의미적 독립성·학습 준비도는 미충족으로 유지한다. 양성·음성 후보가 늘어도 독립 출처의 표본 수가 자동으로 증가하지는 않는다. 실제 학습이나 모델 평가를 실행하지 않았다.

## 다음 개발 단계

새 후보 생성 방식은 정확 정답 인용을 수정하지 않고 생성기에서 누락된 4개의 원인을 분석한다. 원문을 기준으로 한 구조적 처리를 비교하고 기존 TR/ND 및 파일럿의 고정 참조 좌표에 대한 생성 포함과 예산 내 가시 포함, 후보 수와 길이 및 기존 정답 회귀를 분리해 측정한다. 동일 기노출 자료 검증은 개발 진단이다. 기존 봉인 자료나 서비스 모델은 변경·호출하지 않는다.

## 재현

- [채택 원장 v2](../../evals/structured_nlu/data/ai_heldout/as-safety-span-acquisition-pilot-adopted.v2.json) SHA-256: `3b8727b33c05cbbfcd1c49cfa34ea31360d55864c702ad9c73bdddf8fe1b163b`
- [분할 v2](../../evals/structured_nlu/data/ai_heldout/as-safety-span-acquisition-pilot-split.v2.json) SHA-256: `883deb29eaec0815a8f83c3bf8ba17cf53b83ae4ce4706c6241582a186bbae0d`
- [검수표](nlu_safety_span_acq_candidate_negative_review.md) SHA-256: `538840fe85f8ca59d9f6f9aa892850a585e19d94a5b4958ec7db0c22d2dc4f41`

```sh
python -m scripts.as_safety_training_acq_review --check
python -m scripts.as_safety_training_acq_split --check
python -m scripts.as_safety_training_acq_adoption --check
python -m scripts.as_safety_training_acq_split_v2 --check
```
