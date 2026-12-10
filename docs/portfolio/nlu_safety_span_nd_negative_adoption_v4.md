# ND32 음성 후보 채택 및 의미 계열 분할 v4

2026-12-10 | 기노출 개발 자료 | 학습·모델 호출·서비스 변경 없음

## 검수 채택

사용자는 [음성 후보 최종 검수 제안](nlu_safety_span_nd_negative_decision_review.md)의 98개 not_exact와 29개 hold를 모두 채택했다. 기존 [ND32 원문 및 정답](nlu_safety_span_new_independent_training_review.md), [후보 상세 작업지](nlu_safety_span_nd_candidate_negative_review.md), [v3 잠정 분할](nlu_safety_span_nd_training_provisional_v3.md)은 그대로 보존한다.

- not_exact 98개는 채택된 사건의 정확 구간과 일치하지 않는 명시 검수 대조 후보이다. 위험 자체가 없음이라는 의미의 음성은 아니다.
- 보류 29개는 의미가 유지되는 대체 경계, 별도 사건 가능성, 정정 및 보조 근거가 포함될 수 있어 의미 라벨 공란으로 유지하고 후보 선택 분할에서 제외한다.
- ND17-E01의 기존 정답(사료 통 아래에서 하얀 연무가 올라왔다고 하더라고요)과 발생 상태를 그대로 보존한다. 후보 격자에는 미생성됐으므로 후보 선택 분할에서 제외한다. ND17-NP01 대체 후보 역시 보류로 유지한다.
- 기존 TR170-E02-HN01 보류 1개 및 TR179-E01-HN01 격리 1개 유지. 새로운 미표기 후보를 음성으로 자동 승인하지 않는다.

| 후보 경계 원장 | v3 | v4 |
|---|---:|---:|
| 기존 TR 승인 양성 (가시 격자) | 279 | 279 |
| ND 승인 양성 (전체/가시) | 27/26 | 27/26 |
| 총 후보 선택 양성 | 305 | 305 |
| 기존 TR 승인 음성 | 473 | 473 |
| ND 승인 음성 | 0 | 98 |
| 총 승인 음성 | 473 | 571 |
| ND 미검수 | 127 | 0 |
| ND 보류 | 0 | 29 |
| 전체 승인 후보 선택 샘플 | 778 | 876 |

## 의미 계열 개발 분할

의미·문형 그룹의 입력인 276개 발화와 기존 그룹 연결은 변경하지 않았다. 레이블 채택에 맞춰 기존 v3의 분할 별 후보 ID만 갱신한다.

| 항목 | 잠정 학습 분할 | 잠정 검증 분할 |
|---|---:|---:|
| 발화 | 261 | 15 |
| 승인 양성 | 293 | 12 |
| TR 승인 음성 | 457 | 16 |
| ND 신규 승인 음성 | 76 | 22 |
| 전체 승인 음성 | 533 | 38 |
| 전체 승인 샘플 | 826 | 50 |
| ND 보류 | 28 | 1 |
| 보수적 할당 블록 | 1 | 5 |

동일 AI 배치를 하나로 묶는 민감도 분할은 268/8발화이며 검증에 ND 사례가 없다는 문제를 보존한다. 양성 297/8 및 음성 555/16, ND 보류 29/0으로 갱신한다.

승인 후보 수가 증가했지만, 독립적인 학습·검증 원문 계열과 신규 미노출 test가 충분하지 않다. **모델 학습을 시작할 근거로 삼지 않는다.** 기존 모델 및 봉인 데이터는 변경하지 않는다. 향후 데이터 수집 설계는 서로 다른 제품명만 바꾸는 방식이나 같은 대조 구문의 반복 대신 새로운 상황·표현·작성 배치, 발생 상태, 경계 의미 및 분할 적합성을 고려해야 한다.

## 재현 및 근거

- [검수 결정표](nlu_safety_span_nd_negative_decision_review.md) SHA-256: `c5fc83bd26e91ca16b354859f2e85fcd9f807799f5d9e8fdc6dc7f4f02d3b6ad`
- [ND v1 초안 원장](../../evals/structured_nlu/data/ai_heldout/as-safety-span-training-nd-adopted.v1.json) SHA-256: `02148e2397802f6577d0945a479c88958021b850054d40e27bcace9ca325a960`
- [ND v2 채택 원장](../../evals/structured_nlu/data/ai_heldout/as-safety-span-training-nd-adopted.v2.json) SHA-256: `bf4deffdbb8d12918005c376faf01d086f40c8e767f5509f18d7e863da521fa7`
- [v3 잠정 분할](../../evals/structured_nlu/data/ai_heldout/as-safety-span-training-split.v3.json) SHA-256: `8e8c35cb74439e5f357f61f3e4dc7ad654093fa6eaaca304ea779de84abb4637`
- [v4 분할](../../evals/structured_nlu/data/ai_heldout/as-safety-span-training-split.v4.json) SHA-256: `8e62b5e9b1490609eb3104796778cee8b29edd83c86e82ccfbe1320f29582df4`

```sh
python -m scripts.as_safety_training_nd_review --check
python -m scripts.as_safety_training_nd_semantic_audit --check
python -m scripts.as_safety_training_split_v3 --check
python -m scripts.as_safety_training_nd_adoption --check
python -m scripts.as_safety_training_split_v4 --check
```

원문·후보 좌표 및 결정 ID를 독립 대조하며, 이전 양성/후보 격자와 분할은 보존한다. 신규 음성은 실모델 점수 기반 채굴 결과가 아니며 정적 구간 검수만 수행했다.
