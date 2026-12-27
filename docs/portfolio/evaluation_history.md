# 모델 평가 및 검증 이력

[프로젝트 README](../../README.md) | [구조화 NLU 평가 안내](../../evals/structured_nlu/README.md) | [출시 차단 이슈 #193](https://github.com/hekim-cse/maeumcall-ai-server/issues/193)

이 문서는 개발 과정의 실험 근거와 당시의 판단을 보존하기 위한 평가 이력입니다. 루트 README에는 현재 구현 및 검증 상태의 요약만 유지합니다. 이하 기록은 각 실행 시점의 고정 데이터·모델·분모·조건에 한정되며, 최신 테스트 수나 실제 사용자 전체 정확도·출시 승인을 의미하지 않습니다.

## 빠른 탐색

| 영역 | 근거 문서 |
| --- | --- |
| 출시 기준 및 기준선 | [출시 후보 평가 계획](release_dialogue_evaluation_plan.md), [상세 경로 G1 기준선](release_dialogue_g1_baseline_result.md), [등록형 비교](release_kanana_registered_dialogue_comparison.md) |
| 내부 NLU 검증 | [일반 64건·안전 16건 결과](nlu_internal_test80_verified_result.md), [과거 실제 실행 이력](../../evals/structured_nlu/results/README.md) |
| A/S 안전 판단 | [A/S 사건·출처·부정 범위 개발 기록](#as-안전-및-구조화-nlu-개발-평가-기록) |
| 예약 상태 갱신 | [출시 및 예약 개발 평가 표](#출시-및-예약-개발-평가-기록) |

## 오프라인 회귀 검증의 과거 기록

| 실행 시점 | 결과 | 범위 |
| --- | --- | --- |
| 2026-11-03 | 로컬 915개 통과 | 당시 통합 테스트 19개(실모델 16개, PostgreSQL 3개)는 기본 실행에서 제외, 실패 없음 |
| 2026-12-15 | [PR #204 fast-tests](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/49369518498) 6,656개 통과, 29개 건너뜀, 19개 deselected | 병합 전 커밋 6d19db7, GitHub 오프라인 테스트·Ruff. core-container 및 postgres-integration 별도 통과. 모델 정확도 아님 |

다음 표는 기존 루트 README에서 이동한 당시 벤치마크 준비 상태의 설명입니다. 현재 작성·검수·봉인 정책 및 실행 절차는 [구조화 NLU 평가 안내](../../evals/structured_nlu/README.md)를 따릅니다.

| 항목 | 당시 기록 |
| --- | --- |
| 🔒 Benchmark Freeze Record | source·split·검수·contrast·Coverage V3·AI-origin policy 조합을 고정하는 현재 V4 형식·검증기 구현(사람 작성 development 초안 36건에서 V3 의무 1,562개 중 349개가 정적 진단상 관측되고 1,213개가 남음; 공식 validation·test corpus와 실제 freeze record는 아직 없음) |
| 🤖 AI Draft Boundary | 기존 AI 원문 32개와 일곱 coverage 후보 묶음 170개를 공식 `human_authored` source와 분리하고, 후보는 승인·수정·거부 작업지로만 검토하며 NFC 변형·시나리오 이동을 포함한 원문 승격은 차단(AI 투영은 582 → 613 → 668 → 713 → 776 → 900 → 959이지만 실제 corpus는 36건·349 관측 유지) |

## A/S 안전 및 구조화 NLU 개발 평가 기록

`915개 통과`는 **2026-11-03 당시의 로컬 실행 기록**이며 현재 테스트 총수나
실모델 정확도를 뜻하지 않습니다. 이후 AI 작성·사용자 1인 검수 내부 표본의
Q5 짝 비교는 [일반 64건·안전 16건 결과](nlu_internal_test80_verified_result.md)에
출처·분모·검증 조건과 함께 별도로 기록했습니다. 이 결과도 실제 사용자 발화의
전체 정확도로 일반화하지 않습니다.

2026-12-08 [A/S 원문 후보 선택 개발 평가](nlu_safety_inventory_selection_development_result.md)에서는 기존 ES 20건의
제품·위험 사건 후보 포함률을 각각 20/20, 22/22로 개선했지만 실모델 제품 정확 선택은
17/20, 그룹 사건 정확 선택은 1/22였다. 후보 포함률과 실제 선택 품질을 분리해 기록했으며,
사건 개발 관문 실패로 서비스 적용 및 신규 96건 실모델 평가를 보류했다.

후속 [위험 언급 문장 관문](nlu_safety_hazard_presence_gate_development_result.md)은
기노출 ES의 정답 사건 후보 22/22를 보존하며 후보를 689→409개로 줄였고,
별도 RE/V 지정 문장 32/32를 보존했다.
[관문 통과 후보 실모델 짝 비교](nlu_safety_filtered_event_pair_development_result.md)는
40/40 호출에서 구간 불일치 선택 105→54, 정밀도 1/106→1/55를 확인했지만
정확 사건 선택 1/22, 누락 21/22는 그대로였다. 선택 단계 지연은 별도로 기록했으며
종단 간 성능이나 서비스 정확도 개선으로 해석하지 않는다.
후속 [사건 의미 판별 실패 진단](nlu_safety_event_semantic_error_diagnosis.md)은
비정답 끝 그룹 선택 33/33과 정답 끝의 시작 경계 실패 21/22를 분리했다.
명시적 보류 표현 통제 실험 40회에서 비정답 끝 선택 33→32, 정확 사건 1/22 유지,
중첩 충돌 52건 유지로 판별 개선을 입증하지 못했다. 서비스 적용은 보류한다.
[단계적 사건 추론 비교](nlu_safety_staged_event_pair_development_result.md)는
100회 실모델에서 구간 불일치 54→24, 중첩 52→6, 정확 구간 1/22→2/22였으나
구간+발생 상태 1/22 유지 및 지연 증가로 서비스 적용은 보류한다.
[후보 순위화 및 구간 경계 비교](nlu_safety_span_ranking_boundary_development_result.md)는
기노출 ES에서 기존 S1/S2를 고정한 80회 호출로 Direct/Ranking/Boundary 정확 구간 2/22·3/22·1/22를 확인했다.
발생 상태 및 서비스 성능은 평가하지 않았고, 후보 선택 품질과 지연 기준상 적용은 보류한다.
[후보 표시 순서 통제 비교](nlu_safety_span_order_bias_development_result.md)는
60회 실모델에서 역순·무작위가 기존 선택 대비 22/26·20/26 묶음의 선택을 바꿨으나
정확 구간은 기존 2/22, 역순 0/22, 무작위 1/22로 개선되지 않았다.
[enum 순서 및 후보 ID 통제 비교](nlu_safety_span_enum_id_development_result.md)는 80회에서 enum 순서 변경 시 선택 불변(0/26), ID 재부여 시 10/26 변경 및 정확 구간 2/22→3/22를 확인했다. 기노출 개발 진단이며 서비스 적용은 보류한다.
[시작 경계·구문 후보 축소·선택 보류 비교](nlu_safety_span_refinement_development_result.md)는 고정 끝 후보 242→213개, 정확 구간 1/22→4/22를 관측했으나 정답 후보 1개 손실 및 동일 요청 변동으로 적용을 보류했다. 순서 합의 보류도 정확 구간 0/22였다.
[구문 후보 순위화와 반복 요청 비교](nlu_safety_span_syntax_rank_development_result.md)는 동일 후보 242개 및 정답 16/22를 보존한 80회 실험이다. 정확 구간 1/22·1/22·2/22·1/22, 실제 순위 변경 5사례는 모두 정확 0/7로 적용을 보류했다.
[후보별 의미 적합성 판별 비교](nlu_safety_span_pointwise_development_result.md)는 262회에서 후보 242개 모두 exact로 판정해 26개 묶음 전부 보류했다. 직접 선택 대비 정확 1/22→0/22, 정답 후보 16/22 유지, 선택 정밀도 미정의 및 누적 지연 증가로 적용 보류했다.
[후보 분류 붕괴 원인 진단](nlu_safety_pointwise_collapse_development_result.md)은 8개 대조쌍·64회에서 기존/enum 역순/이진 모두 전부 exact, 대조 양방향 모두 both로 음성 배제 0을 확인했다. 원인은 미확정, 서비스 미적용.
[추론 환경 및 교차 모델 비교](nlu_safety_inference_runtime_development_result.md)는 64회에서 Kanana 제약/미제약 균형 정확도 50%/0%, Qwen 56.25%/43.75%를 확인했다. 템플릿 32/32 메시지 반영 및 별도 토큰 분석에서도 채택 근거 부족으로 판단했다.
[한국어 Cross-Encoder 비교](nlu_safety_cross_encoder_development_result.md)는 KURE-Reranker-nano의 고정 후보 16개 CPU 평가에서 정확도 50%, 정밀도 50%, 재현율 100%, 음성 배제 0%, 대조 순위 2/8, 로컬 추론 P50 46.337ms를 기록했다. 기존 HTTP 지연과 측정 범위가 달라 속도 개선율로 해석하지 않으며 서비스 미적용.
[전용 구간 모델 학습 준비도](nlu_safety_span_training_readiness.md)는 기존 검수 ES 20발화·22정답 경계와 구조적 대조 후보 173개, 추가 재검수 후보 244개 고유 원문을 분리했다. 학습용 정답 승인·독립 분할 및 새 test를 먼저 확보하며 학습·서비스 적용은 미실행.
[구간 학습 검수 채택 및 개발 분할](nlu_safety_span_training_adoption_split.md)은 244개 발화·250개 양성·474개 음성 및 보류 1개를 고정하고 NFC/문자 유사도/출처 family 기준으로 195/49 개발 학습·검증에 분리했다. 의미적 독립성 및 학습 준비도는 미입증, 전체 사건 목록 미확정, 학습 미실행.
[사건 목록 추가 검수와 의미 계열 감사 v2](nlu_safety_span_inventory_adoption_v2.md): 사용자 채택 54개, 양성 279·음성 473·보류 1·격리 1, 새 양성 가시 후보 29/29. 의미 대비 계열 추가 그룹화로 182/62 발화, 3/1 할당 블록의 개발 분할을 기록했다. 학습 준비도·독립성 미입증, 실제 모델 학습·서비스 변경 없음.
[ND32 채택과 후보 검수·의미 계열 분할 v3](nlu_safety_span_nd_training_provisional_v3.md): 27개 채택 경계 중 가시 후보 26/27, 신규 미검수 후보 127개(승인 음성 0), 보수적 계열 6개와 잠정 261/15 분할. 독립 학습·검증 부적합, 모델 학습·서비스 적용 없음.
[ND 음성 채택 및 개발 분할 v4](nlu_safety_span_nd_negative_adoption_v4.md): 98 not_exact·29 보류 승인, 총 가시 양성 305·음성 571, 잠정 261/15 발화와 1/5 그룹 유지. ND17-E01 미생성 및 대체 후보 보류 보존. 학습·독립 검증 부적합.
[계보 분리 파일럿 채택·후보 검수](nlu_safety_span_acq_adoption_split.md): 24개 가상 원본 16/8, 실제 AI 작성 맥락 2/1, 채택 정답 가시 포함 16/20, 신규 95개 미검수(59 not_exact·36 보류 제안). 계보 교차 0, 공통 AI 민감도에서 그룹 1개, 독립성·학습 준비도 미충족.
[ACQ24 음성 채택과 계보 분할 v2](nlu_safety_span_acq_negative_adoption.md): 신규 59 not_exact 승인, 36 보류, 전체 양성 20 중 가시 16, 후보 선택 승인 75개. 실제 작성 계보 2/1, 잠정 16/8 발화 분할 유지. 독립 학습·검증 관문 미충족.
[한국어 종결 경계 확장 후보 생성기 v2](nlu_safety_span_candidate_recall_extension_development_result.md): 기노출 300발화에서 가시 정답 포함 321/326→326/326, 생성 후보 6,570→6,879(+4.70%), 기존 승인 음성 630·보류 66·격리 1 좌표 보존. 8개 조건의 좌표 감사이며 추가 미검수 좌표 304개, 모델 선택·학습·서비스 적용 없음.
[v2 신규 후보 채택 및 개발 분할 갱신](nlu_safety_span_lattice_v2_candidate_adoption.md): 추가 음성 235개·보류 69개 채택, 기존 양성 326개 유지(가시 321→326), 승인 음성 630→865. 후보 좌표 기준 중복·충돌·계보 감사, 독립 학습 관문 미충족(모델 실행 없음).
[공개 리콜 원천 파일럿 채택](nlu_safety_span_public_recall_pilot_adoption.md): 서로 다른 공고 12개에서 파생한 가상 발화 24개·사건 18개 사용자 채택, 의미 유사 원천 2개·발화 4개 분할 보류. 잠정 공고 원천 7/3, 실제 고객 및 독립 인간 작성 데이터 아님, 학습 관문 미충족.
[공개 리콜 원천 수집 및 계보 후보 배정](nlu_safety_public_recall_source_intake.md): 공식 CSV 10,157행, 범위 후보 622공고, 잠정 적격 350그룹 중 학습 의도 140·검증 의도 45(187공고). 출처/의미 검수 전 후보이며 독립 학습 관문 미충족.
[공개 리콜 대규모 발화 채택 및 계보 검증](nlu_safety_public_recall_bulk_adoption.md): 153개 원천 가상 발화 306개 사용자 채택, 추가 8개 원천 분할 보류. 잠정 111/34개 원천 및 222/68개 발화, 스트레스 계열 102/32개. 공통 AI 작성 계보 및 미검수 음성 후보로 학습/운영 적용 미승인.
[공개 리콜 대조 구간 채택 및 학습 준비도](nlu_safety_public_recall_bulk_negative_adoption.md): 신규 정확 경계 음성 21개와 보류 55개 사용자 채택; 잠정 학습/검증 음성 15/6개, 가시 정확 참조 158/48개. 독립성 및 유형별 균형 관문 미충족, 학습/운영 미승인.
[유형별 대조 구간 추가 채택 및 의미 계약 검토](nlu_safety_public_recall_bulk_targeted_adoption.md): 추가 음성 32개·보류 57개 채택, 누적 53/112개. 무사건 음성 수량 목표만 충족, 의미 대체/정확 경계 분리 검토 및 독립성 관문 미충족. 학습/운영 미승인.
[의미 대체 구간 채택 및 정확·의미 이중 평가](nlu_safety_public_recall_bulk_semantic_adoption.md): 기존 정확 판단을 보존하며 별도 의미 충분 14개, 불충분 7개, 추가 보류 3개 채택. 일대일 매칭, 미판정·중복 분리. 개발 평가 전용, 학습 및 서비스 미승인.
[고정 후보 격자 실모델 이중 평가](nlu_safety_bulk_lattice_pair_result.md): 36발화·2모델·2조건 총 144회. Kanana/Qwen 모두 엄격 F1 0, 승인된 의미 적중 0/23; Qwen 계약 통과 14/36→18/36, 원시 겹침과 빈 선택 부재가 병목. 기노출 개발 진단, 서비스 변경 없음.
[사건 존재·후보 그룹화·단일 선택·보류 단계 비교](nlu_safety_staged_ablation_result.md): 같은 Kanana Q5 36발화·180회. 존재 판별 29/36(언급 분류), 무사건 원시 비어 있지 않은 선택 13/13→3/13, 미발생 참조 4건 누락. 그룹 맵은 과잉 선택을 악화시키며 전 조건 승인 정확 F1 0. 개발 진단, 서비스 모델 유지.
[전체 사건 수 제한과 그룹별 음성 판별 2×2 비교](nlu_safety_sparse_ablation_result.md): 같은 Kanana Q5 36발화·180회. 제한 적용 시 동일 승인(36/36)과 3개 초과 원시 선택 3→0건(필터 없음), 겹침 99→16쌍. 그룹 필터 후보 904→581·F1 3.64→7.55%, 미발생 경계 누락 4/5→5/5 및 관찰 후보 1개 제외. 기노출 개발 진단, 운영 적용 없음.
[사건 의미 충분성과 발생 상태 분리 진단](nlu_safety_semantic_occurrence_diagnostic_result.md): 같은 Kanana Q5 76개 고유 구간, 113회. 의미 검수44개 정확도 22.73%, 충분 재현 4/37. 발생 상태 조건부 32/37(86.49%), 기존 실제 선택의 검수 구간 3/5→5/5 및 3/6→6/6, 의미 gate는 해당 정답 전부 거절. 기노출 개발 진단, 운영 미적용.

[의미 과거절과 미발생 사건 분류 절제 비교](nlu_safety_semantic_occurrence_ablation_result.md): 동일 Kanana Q5 299회 개발 진단. 의미 10/44 기준·enum 역순·JSON-only 동일, 한국어 라벨 9/44. 발생 32/37 유지, 독립 미발생 교정 합성 33/37(+2.70%p), 미발생 4/9→5/9, 별도 가정 대조 2/4→4/4. 관찰 오판 4건 유지·높은 보류·추가 지연으로 운영 미적용.

[사건 핵심·부정 단서·수식 관계 분리 진단](nlu_safety_negation_scope_result.md): 동일 Kanana Q5 78회(새 22개/별도 기존 4개 후보×3). 발생 12/22→17/22, 미발생 1/11→6/11, 관찰 상태 누락 0/9 유지(기존 이진 교정과 동일). core 정확 0/22, 관계 F1 4.76%, 역사 회귀 0/4, 추가 지연으로 운영 미적용.

[부정 범위 후보 생성·ID 선택 진단](nlu_safety_negation_scope_ids_result.md): 어절/형태소/합집합×5·8 오프라인 비교, E 정확 후보 13/22→20/22·전체 구조 포함 12/22→19/22. 동일 Q5 추가 26회, E 정확 선택 1/22·단서 정확 F1 9.59%·관계 정확 F1 5.48%, 기존 발생 12/22→15/22(이진/자유 인용 17/22보다 낮음), 별도 역사 회귀 0/4→3/4. 과잉 단서·추론 지연으로 운영 미적용.

[단서 후보 축소 및 그룹 선택 진단](nlu_safety_negation_scope_pruning_result.md): 5개 오프라인 비교에서 E+C 2,443→528개(-78.39%), 전체 필요 후보19/22 유지·C18/20→20/20. 같은 작은 후보로 이번 Q5 Compact/Grouped 각 26회(총 52회), HTTP P50 Compact 21.42초/Grouped 23.27초(별도 세션의 기존 Wide 기록 71.54초), 발생 합성 15/22→14/22·13/22, grouped 계약 오류6건 및 낮은 관계 정확도 때문에 운영 미적용.

[부정 단서 계층적 분류 진단](nlu_safety_negation_scope_hierarchy_result.md): 동일 Q5 58회(선택26/종류16/관계16), 개발 C 정확 선택 1/20·종류1/1·관계0/1, 이전 방식과 공통 정확 좌표 없음. 전체 정확 상태 12/22(기존 scalar 동일), 관찰 상태 미발생 오제거1/9, 그룹 중복 오류7/22. 논리 HTTP P50 24.87초(별도 세션 및 무효 포함); 운영 미적용.

[부정 단서 Oracle 분류 단독 진단](nlu_safety_negation_scope_oracle_result.md): 고정 혼합43후보(양성20·검수 음성23), Q5 88회 계약 유효. 독립 결합→Joint exact triple 14/43→27/43, 양성5/20→6/20·음성9/23→21/23, HTTP 논리 합/Joint P50 14.81→7.69초. 다른 사건 recall0/6 및 NG15 잠재 오제거1건으로 운영 미적용. 정답 좌표 제공 개발 진단, 서비스 개선율 아님.

[사건 기준 정보 Anchor Ablation](nlu_safety_negation_scope_anchor_ablation_result.md): 동일 고정43후보·Q5 44회, 기준 정보 제거 시 cue F1 38.89→53.66%, 다른 사건 누락6/6→3/6, 음성 오승인9/23→10/23 및 음성 전용 사건 오승인2/4→4/4. HTTP P50 7.11→5.66초, 운영 미적용·독립 안전 평가 아님; 반복 진단보다 릴리스 검증 우선.


## 출시 및 예약 개발 평가 기록

- [G1 상세 경로 실모델 기준선](release_dialogue_g1_baseline_result.md): 정상 16개 목표 자동 충족 0/16, 51회 API 중 계약 실패 21회, 직접 위험 보호 2/4, P95 19.74초. 당시 등록형 16개 미측정.
- [등록형 Kanana 한글 JSON 제약 짝 비교](release_kanana_registered_dialogue_comparison.md): 자동 상태·종료 전체 대화 일치 4/16→11/16, 502 11→0, 계획 턴 응답 24/48→48/48. 별도 AI 의미 검토 완전 충족 0/16 유지. 운영 미적용, 출시 미승인.
- [A/S 안전 경로 비교](release_as_safety_route_result.md) — AS24 개발 평가. 위험 안내 누락 4/8 → 2/8, 오경고 4/12 → 2/12, 2턴 502 15/24 → 6/24. 첫 턴 오경고 6/24와 제품명 일치 0/24로 운영 적용 보류
- [A/S 첫 턴 비교](release_as_first_turn_result.md) — FP24 개발 평가. 결합 조건에서 제품명 20/20, 안전 공란 16/16, 위험 누락 0/4, 502 0/24. AS01·13 보호 복구. 미입력 필드 생성과 P95 9.72초로 운영 적용 보류

| 결과 문서 | 평가 요약 |
| --- | --- |
| 🔬 [AI 작성 내부 NLU 짝 비교](nlu_internal_test80_verified_result.md) | 새 일반 64건과 별도 안전 16건의 로컬 Q5 비교, 원문 재생 검증, 적용 범위와 한계 |
| 🔎 [A/S 원문 후보 선택 개발 평가](nlu_safety_inventory_selection_development_result.md) | 후보 포함률·제품/사건 실모델 선택·구조와 의미 오류 분리, 서비스 미적용 |
| 🔎 [A/S 관문 통과 후보 짝 비교](nlu_safety_filtered_event_pair_development_result.md) | 기노출 ES 실모델 40회, 정확 선택·누락·정밀도·지연 비교 |
| 🔎 [A/S 위험 언급 문장 관문](nlu_safety_hazard_presence_gate_development_result.md) | 기노출 ES·RE/V 실모델 언급 보존·후보 감소·오프라인 투영, 서비스 미적용 |
| [Kanana 구조화 생성 제약 비교](release_kanana_schema_constraint_comparison.md) | 출시 전 기노출 실패 요청에서 생성 제약, 행동·필드 연계, 한글 토크나이저 초기화 비교. 운영 후보 미승인, 동일 데이터 전체 모델 구성 비교 보류 |
| [Kanana 행동 우선 원문 근거 추출 진단](release_kanana_action_first_diagnostic.md) | 기존 12개 요청에서 행동 및 필드 추출 분리, 의미 회귀와 안전 대응 실패 검증. 운영 후보 불승인 |
| [Kanana A/S 안전 판단 분리 진단](release_kanana_safety_isolation_diagnostic.md) | 기노출 안전 8턴 비교: 문장 번호로 계약 통과 2/8→8/8, 직접 위험 보호 2/4→4/4, 다른 제품·가정·불확실 오경로 잔존. 운영 미적용 |
| [병원 예약 조회 상태 전이 개선](release_hospital_lookup_turn_result.md) | 필수 정보 확인과 훈련 일정 조회를 같은 요청에서 처리. 동일 원시 모델 출력 RD01 T3의 필드 일치 5/7→7/7, 추가 사용자 대기 턴 1→0. 예약 별도 확정 및 오류 계약 유지 |
| [예약 정보 근거 기반 상태 갱신 진단](release_reservation_evidence_grounded_state_result.md) | 기노출 예약 8턴: 문맥/사후 검사/사전 근거 존재 관문 비교. raw 기존값 보존 7/9→9/9, 근거 불일치 승인 4→0이나 신규·정정 정보 동등 일치 14/18→11/18, 운영 미승인 |
| [예약 원문 후보 ID 기반 신규·정정·유지 진단](release_reservation_candidate_id_result.md) | 사용자 검수 RG16 실제 Kanana: 정답 후보 포함 19/19, 선택·상태 반영 V1 15/19·V2 14/19, 명시 정정 0/4→3/4, 전체 체크포인트 7/16→10/16. V2는 리뷰 지시 충돌 수정 후 재현, 유지 오갱신 3→5 및 행동·자유 텍스트 회귀로 운영 미승인 |
| [예약 행동·필드 의미 관문 2×2 비교](release_reservation_semantic_gate_result.md) | 사용자 검수 SG20, V1/V2 실제 160요청. V2 기존/행동/필드/결합 전체 일치 8/13/7/13건, 신규·정정 15/15/13/15개, 유지 오갱신 8/3/3/2건. 결합 P95 7.99→12.33초 및 정답 후보 거절·행동/자유 텍스트 오류로 운영 미승인 |
| [예약 자유 텍스트 원문 근거 비교](release_reservation_free_text_result.md) | 사용자 검수 FT20 V1/V2 실제 160요청(승인 전 검토표는 원본 보존본, 현재 상태는 결과 문서 참조). V2 기존/인용/검증/ID 전체 일치 9/13/9/6건, 원문 미존재 승인 delta 14→7(인용), ID 포함 13/16·정확 선택 1/16. 검증 HTTP502 9/20, 기존 모델 유지 및 운영 미승인 |
| [예약 필드 단위 선택적 보류 비교](release_reservation_selective_result.md) | 사용자 검수 PS24 96요청. 기존/전체 검사/부분 마스킹/의미 검증 전체 일치 8/6/10/10건, 정상 응답 24/10/24/24건, 유지 오갱신 25/5/16/15개(전체 검사 미관측 48개). 부분 마스킹 확정 전달 21/24 유지, 의미 검증 H 재현율 0/11 및 추가 지연으로 운영 미승인 |
| [예약 의미 적합성·확정성 계층 분류](release_reservation_hierarchy_result.md) | 사용자 검수 HB16 고정 후보 24개, 104회 생성: 배치/개별/독립 이진/순차 이진 정확 14/14/9/9개, R/H 오승인 6/4/13/13개(16개 중). 모든 조건 사전 관문 미달로 운영 미승인 |
| [예약 필드 역할과 확정 표현 비교](release_reservation_role_commitment_result.md) | RC16 고정 후보 24개, 생성 128회. 기존/역할/확정/결합 오승인 16/14/14/13개(16개 중), 정확 승인 8/8 유지, 정확 보류 0/1/1/1개(8개 중). 사전 기준 미달 |
| [예약 후보별 근거 선택](release_reservation_candidate_evidence_result.md) | EV16 고정 후보 24개, 128회 생성. 이진/역할/확정/결합 오승인 14/14/15/16개(16개 중), 정확 승인 7/7/8/8개(8개 중), 정확 보류 전 조건 0/8. 운영 적용 보류 |
| [예약 근거 순서와 공란 표기 비교](release_reservation_evidence_order_result.md) | ON16 고정 후보 24개. 원문/역순 null과 원문/역순 문자열 오승인 15/15/1/1개(16개 중), 정확 승인 8/8/2/1개(8개 중), 103회 생성. 운영 적용 보류 |
| [예약 4개 시나리오 필드 재확인](release_reservation_multiturn_reconfirm_result.md) | MU12 기존 Kanana, 전체 턴 상태 성공 4/12 → 4/12, 첫 턴 오갱신 2/8 → 1/8, 필드 재확인 0/4 → 3/4. 운영 적용 보류 |
| [예약 정정과 필드 근거 검증](release_reservation_transition_evidence_result.md) | TC12 현재·전이·근거·결합 비교. 502 2/19 / 2/19 / 2/19 / 2/19, 정정 9/12 / 9/12 / 9/12 / 9/12, 전체 턴 성공 5/12 / 5/12 / 9/12 / 9/12. 개발 평가 |
| [예약 계약 복구와 구절 선택](release_reservation_contract_recovery_result.md) | XR16 현재·복구·구절·결합 비교. 502 2/20 / 1/20 / 2/20 / 1/20, 정정 13/16 / 13/16 / 14/16 / 15/16, 전체 턴 성공 2/16 / 2/16 / 2/16 / 3/16. 개발 평가 |
| [예약 앞 문장 참조와 필드 근거](release_reservation_cross_sentence_result.md) | CS24 기준·참조·근거·결합 비교. 502 2/28 / 0/28 / 2/28 / 0/28, 정정 14/20 / 16/20 / 7/20 / 13/20, 전체 턴 성공 9/24 / 15/24 / 11/24 / 17/24. 개발 평가 |
| [명시적 예약 정정과 담당자 호칭](release_reservation_correction_honorific_result.md) | EC·EH 예약 개발 평가. 결합 조건에서 정정 0/12 → 9/12, 담당자 저장값 정확 일치 3/6 → 6/6, 대화 성공 6/22 → 18/22. 502는 조건마다 3/25 |
| [예약 시각 정정과 대안 선택 계약](release_reservation_time_contract_result.md) | RT20 4조건 개발 평가. 결합 조건 502 7/23 → 4/24, 시간 정정 9/12 → 10/12. 보류 오갱신 4/8, 대안 0/4. 이전 EC 502 3건은 저장 응답 재생에서 200으로 복구 |
| [예약 대안 선택과 철회 검증](release_reservation_alternative_selection_result.md) | AT24 개발 평가. 서버 검증·복구만 적용해 대안 선택 2/12 → 12/12, 502 16/25 → 2/28. RT 502 네 건은 저장 응답 재생에서 200으로 복구 |
| [목록 밖 예약 시각 문의의 intent 복구](release_reservation_other_time_intent_result.md) | OT24 개발 평가. 목록 밖 정상 전이 6/8 → 7/8, 502 7/24 → 6/24. AT03·04는 저장 응답 재생에서 200으로 복구 |
| [예약 시각 확인·철회 재문의 전이](release_reservation_reask_hold_result.md) | QH24 개발 평가. 정상 전이 15/24 → 21/24, 잘못된 재문의(관측) 6/13 → 0/13, 철회 오갱신(관측) 3/3 → 0/3, 502 3/24 유지 |
| [병원 예약 확인·철회 의도 오류 복구](release_reservation_hospital_502_result.md) | HZ18 개발 평가. 502 7/18 → 5/18, 정상 전이 8/18 → 10/18, 실제 문의 3/5·수락 2/4 유지. 잘못된 재문의와 철회 오갱신은 같은 한 건이며 운영 적용은 보류 |
| [예약 시간 문의 철회 처리](release_reservation_inquiry_withdrawal_result.md) | HW24 개발 평가. 철회 오갱신(상태 관측) 2/2 → 0/2, 정상 문의 5/12·수락 1/6·502 9/24 유지. 철회 4건 중 2건은 양쪽 모두 502 |
| [예약 502 원인별 복구](release_reservation_validation_failures_result.md) | VF24 개발 평가. 502 7/24 → 3/24, 정상 문의 3/12 → 7/12, 수락 3/4 유지. HZ·HW 저장 502 13건은 결합 조건에서 모두 복구 |
| [예약 행동 복구와 문의 철회](release_reservation_action_withdrawal_result.md) | VR24 개발 평가. 502 12/24 → 8/24, 정상 전이 6/24 → 15/24, 철회 보존 1/8 → 8/8. VF 실패 4건은 결합 조건에서 저장 응답 재생 일치 |
| [예약 문의 근거와 행동·필드 충돌 복구](release_reservation_inquiry_recovery_result.md) | RQ24 개발 평가. 502 10/24 → 5/24, 정상 문의 5/12 → 10/12, 수락·철회 보존 각 4/6 유지. VR 502 8건 중 7건은 저장 응답 재생에서 복구 |
| [예약 문의·수락·철회 범위](release_reservation_final_scope_result.md) | FS24 개발 평가. 정상 전이 11/24 → 21/24, 502 5/24 → 2/24, 철회 보존 4/6 → 6/6. RQ 실패 6건은 저장 응답 재생에서 복구 |

## 구조화 NLU 안내에서 이전한 보조 관측 기록

아래는 기존 평가 README 상단의 설명을 보존한 참고 기록입니다. 앞의 A/S 이력과 동일한 실험의 보조 수치 및 실행 범위를 포함하므로 합산하지 않습니다.

<details>
<summary>종전 구조화 NLU 평가 README의 상세 관측 펼치기</summary>

2026-12-08 [A/S 원문 후보 선택 개발 평가](nlu_safety_inventory_selection_development_result.md)는
기노출 ES에서 후보 포함률(제품 20/20, 사건 22/22)과 모델 선택(제품 17/20, 그룹 사건 1/22)을 분리했다.
사건 의미 판별 실패로 서비스 통합과 신규 내부 96건 평가를 보류했다.

[위험 언급 문장 관문 개발 결과](nlu_safety_hazard_presence_gate_development_result.md)는
어휘 단서와 실모델 언급·불확실을 합집합으로 보존해 ES 사건 후보 22/22와
RE/V 지정 위험 문장 32/32를 유지했다. 이전 선택의 오프라인 투영은 새 사건 선택 실험이 아니다.

[실모델 후보 짝 비교](nlu_safety_filtered_event_pair_development_result.md)는
별도 고정 V2 40회에서 정확 사건 선택 1/22 유지, 구간 불일치 105→54를 확인했다.
관문 비용을 합한 종단 간 성능은 실측하지 않았고 서비스 통합은 보류한다.

[사건 의미 판별 실패 진단 및 명시적 보류 비교](nlu_safety_event_semantic_error_diagnosis.md)는
비정답 끝 그룹 선택 33/33과 정답 시작 경계 실패 21/22를 분리했고,
보류 표현만 바꾼 실모델 40회에서도 정확 사건 1/22 및 중첩 충돌 52건을 개선하지 못했다.

[단계적 사건 추론 실모델 비교](nlu_safety_staged_event_pair_development_result.md)는
기존 20회·개선 80회에서 중첩 충돌 52→6, 구간 불일치 54→24를 확인했으나
구간+발생 상태 1/22 유지, 의미 판별 후보 4개 소실 및 지연 증가로 개발 관문을 통과하지 못했다.

[후보 순위화 및 구간 경계 실모델 비교](nlu_safety_span_ranking_boundary_development_result.md)는
기존 S1/S2로 후보 293개, 정답 18/22를 동일하게 유지한 80회 비교에서 직접 2/22, 순위화 Top1 3/22, 경계 분리 1/22를 얻었다.
Top3 포함 5/18은 진단 지표이며 발생 상태·서비스 정확도는 평가하지 않았다.

[후보 표시 순서 통제 비교](nlu_safety_span_order_bias_development_result.md)는
같은 스키마·후보·S1/S2 상태를 유지한 60회에서 역순·무작위가 기존 대비 22/26·20/26 선택을 바꿨으나
정확 구간은 2/22·0/22·1/22였다. 프롬프트 표시 순서 효과만 검증했고 서비스 적용은 보류한다.
[enum 순서 및 후보 ID 통제 비교](nlu_safety_span_enum_id_development_result.md)는 같은 S1/S2 및 후보를 사용한 80회에서 enum 단독 변경을 통제했다. enum 역순·무작위는 정규화 선택 불변, ID 재부여는 10/26 변경, 정확 구간 2/22→3/22였으며 서비스 적용은 보류한다.
[시작 경계·구문 후보 축소·선택 보류 비교](nlu_safety_span_refinement_development_result.md)는 이전 실모델 끝 선택을 고정한 80회 비교다. 구문 축소 242→213개, 포함 정답 16→15, 정확 구간 1/22→4/22이나 동일 요청 변동이 관찰되어 적용 보류했다. 순서 합의는 정확 구간 0/22였다.
[구문 후보 순위화와 반복 요청 비교](nlu_safety_span_syntax_rank_development_result.md)는 고정 끝 후보 242개·정답 16/22를 보존한다. 기존·반복·순위·반복 정확 1/22·1/22·2/22·1/22, 동일 요청 반복 선택 변동 1/26 및 2/26; 실제 순위 변경 사례 정확 0/7 유지. 서비스 미적용.
[후보별 의미 적합성 판별 비교](nlu_safety_span_pointwise_development_result.md)는 20회 직접 선택 및 242회 개별 판별에서 모든 후보 exact, 비정답 226개 모두 통과, 26개 묶음 동률로 보류했다. 정확 1/22→0/22 및 누락 21/22→22/22. 서비스 미적용.
[후보 분류 붕괴 원인 진단](nlu_safety_pointwise_collapse_development_result.md)은 고정 대조쌍 8개·64회 비교로 enum 역순/이진에서도 exact만, 두 후보 대조에서도 both만 출력됨을 확인했다. 모든 조건 균형 정확도 50%, 원인 미확정.
[추론 환경 및 교차 모델 비교](nlu_safety_inference_runtime_development_result.md)는 같은 16개 후보·64 생성 요청에서 Kanana 50%/0%, Qwen 56.25%/43.75%를 측정했다. 형식 오류 13건, 템플릿 32/32 반영, 토큰 API 64/64 및 별도 분석 51/51 유효 라벨 정렬을 확인했다. 서비스 미적용.
[한국어 Cross-Encoder 비교](nlu_safety_cross_encoder_development_result.md)는 KURE에서 독립 16/16 출력 유효, 정확도 50%, 정밀도 50%, 재현율 100%, 음성 배제 0%, 순위 2/8을 확인했다. CPU 로컬 지연과 #167 HTTP 지연 분리, 서비스 미적용.
[전용 구간 학습 준비도](nlu_safety_span_training_readiness.md)는 ES 원시 후보 689개/정답 22개/동일 끝 대조 기회 173개 및 고정 범위 242/16/136을 재산출하고, 추가 재검수 원문 244개를 학습 라벨과 분리했다. 학습·새 테스트 호출 없음.
[구간 학습 검수 채택 및 개발 분할](nlu_safety_span_training_adoption_split.md): 기존 초안 244개, 250 exact·474 not_exact·1 보류로 채택 원장 고정, 정규화 중복 0·유사 링크 116·할당 블록 9, 그룹 비교차 195/49 분할. 전체 사건 목록 미확정, 신규 모델 호출·학습·독립 test 없음.
[사건 목록 추가 검수와 의미 계열 감사 v2](nlu_safety_span_inventory_adoption_v2.md): 사용자 채택 54개, 양성 279·음성 473·보류 1·격리 1, 새 양성 가시 후보 29/29. 의미 대비 계열 추가 그룹화로 182/62 발화, 3/1 할당 블록의 개발 분할을 기록했다. 학습 준비도·독립성 미입증, 실제 모델 학습·서비스 변경 없음.
[ND32 채택과 후보 검수·의미 계열 분할 v3](nlu_safety_span_nd_training_provisional_v3.md): 27개 채택 경계 중 가시 후보 26/27, 신규 미검수 후보 127개(승인 음성 0), 보수적 계열 6개와 잠정 261/15 분할. 독립 학습·검증 부적합, 모델 학습·서비스 적용 없음.
[ND 음성 채택 및 개발 분할 v4](nlu_safety_span_nd_negative_adoption_v4.md): 98 not_exact·29 보류 승인, 총 가시 양성 305·음성 571, 잠정 261/15 발화와 1/5 그룹 유지. ND17-E01 미생성 및 대체 후보 보류 보존. 학습·독립 검증 부적합.
[계보 분리 파일럿 채택·후보 검수](nlu_safety_span_acq_adoption_split.md): 24개 가상 원본 16/8, 실제 AI 작성 맥락 2/1, 채택 정답 가시 포함 16/20, 신규 95개 미검수(59 not_exact·36 보류 제안). 계보 교차 0, 공통 AI 민감도에서 그룹 1개, 독립성·학습 준비도 미충족.
[ACQ24 음성 채택과 계보 분할 v2](nlu_safety_span_acq_negative_adoption.md): 신규 59 not_exact 승인, 36 보류, 전체 양성 20 중 가시 16, 후보 선택 승인 75개. 실제 작성 계보 2/1, 잠정 16/8 발화 분할 유지. 독립 학습·검증 관문 미충족.
[한국어 종결 경계 확장 후보 생성기 v2](nlu_safety_span_candidate_recall_extension_development_result.md): 기노출 300발화에서 가시 정답 포함 321/326→326/326, 생성 후보 6,570→6,879(+4.70%), 기존 승인 음성 630·보류 66·격리 1 좌표 보존. 8개 조건의 좌표 감사이며 추가 미검수 좌표 304개, 모델 선택·학습·서비스 적용 없음.
[v2 신규 후보 채택 및 개발 분할 갱신](nlu_safety_span_lattice_v2_candidate_adoption.md): 추가 음성 235개·보류 69개 채택, 기존 양성 326개 유지(가시 321→326), 승인 음성 630→865. 후보 좌표 기준 중복·충돌·계보 감사, 독립 학습 관문 미충족(모델 실행 없음).
[공개 리콜 원천 파일럿 채택](nlu_safety_span_public_recall_pilot_adoption.md): 서로 다른 공고 12개에서 파생한 가상 발화 24개·사건 18개 사용자 채택, 의미 유사 원천 2개·발화 4개 분할 보류. 잠정 공고 원천 7/3, 실제 고객 및 독립 인간 작성 데이터 아님, 학습 관문 미충족.
[공개 리콜 원천 수집 및 계보 후보 배정](nlu_safety_public_recall_source_intake.md): 공식 CSV 10,157행, 범위 후보 622공고, 잠정 적격 350그룹 중 학습 의도 140·검증 의도 45(187공고). 출처/의미 검수 전 후보이며 독립 학습 관문 미충족.
[공개 리콜 대규모 발화 채택 및 계보 검증](nlu_safety_public_recall_bulk_adoption.md): 153개 원천 가상 발화 306개 사용자 채택, 추가 8개 원천 분할 보류. 잠정 111/34개 원천 및 222/68개 발화, 스트레스 계열 102/32개. 공통 AI 작성 계보 및 미검수 음성 후보로 학습/운영 적용 미승인.
[공개 리콜 대조 구간 채택 및 학습 준비도](nlu_safety_public_recall_bulk_negative_adoption.md): 신규 정확 경계 음성 21개와 보류 55개 사용자 채택; 잠정 학습/검증 음성 15/6개, 가시 정확 참조 158/48개. 독립성 및 유형별 균형 관문 미충족, 학습/운영 미승인.
[유형별 대조 구간 추가 채택 및 의미 계약 검토](nlu_safety_public_recall_bulk_targeted_adoption.md): 추가 음성 32개·보류 57개 채택, 누적 53/112개. 무사건 음성 수량 목표만 충족, 의미 대체/정확 경계 분리 검토 및 독립성 관문 미충족. 학습/운영 미승인.
[의미 대체 구간 채택 및 정확·의미 이중 평가](nlu_safety_public_recall_bulk_semantic_adoption.md): 기존 정확 판단을 보존하며 별도 의미 충분 14개, 불충분 7개, 추가 보류 3개 채택. 일대일 매칭, 미판정·중복 분리. 개발 평가 전용, 학습 및 서비스 미승인.
[고정 후보 격자 실모델 이중 평가](nlu_safety_bulk_lattice_pair_result.md): 36발화·2모델·2조건 총 144회. Kanana/Qwen 모두 엄격 F1 0, 승인된 의미 적중 0/23; Qwen 계약 통과 14/36→18/36, 원시 겹침과 빈 선택 부재가 병목. 기노출 개발 진단, 서비스 변경 없음.
[사건 존재·후보 그룹화·단일 선택·보류 단계 비교](nlu_safety_staged_ablation_result.md): 같은 Kanana Q5 36발화·180회. 존재 판별 29/36(언급 분류), 무사건 원시 비어 있지 않은 선택 13/13→3/13, 미발생 참조 4건 누락. 그룹 맵은 과잉 선택을 악화시키며 전 조건 승인 정확 F1 0. 개발 진단, 서비스 모델 유지.
[전체 사건 수 제한과 그룹별 음성 판별 2×2 비교](nlu_safety_sparse_ablation_result.md): 같은 Kanana Q5 36발화·180회. 제한 적용 시 동일 승인(36/36)과 3개 초과 원시 선택 3→0건(필터 없음), 겹침 99→16쌍. 그룹 필터 후보 904→581·F1 3.64→7.55%, 미발생 경계 누락 4/5→5/5 및 관찰 후보 1개 제외. 기노출 개발 진단, 운영 적용 없음.
[사건 의미 충분성과 발생 상태 분리 진단](nlu_safety_semantic_occurrence_diagnostic_result.md): 같은 Kanana Q5 76개 고유 구간, 113회. 의미 검수44개 정확도 22.73%, 충분 재현 4/37. 발생 상태 조건부 32/37(86.49%), 기존 실제 선택의 검수 구간 3/5→5/5 및 3/6→6/6, 의미 gate는 해당 정답 전부 거절. 기노출 개발 진단, 운영 미적용.

[의미 과거절과 미발생 사건 분류 절제 비교](nlu_safety_semantic_occurrence_ablation_result.md): 동일 Kanana Q5 299회 개발 진단. 의미 10/44 기준·enum 역순·JSON-only 동일, 한국어 라벨 9/44. 발생 32/37 유지, 독립 미발생 교정 합성 33/37(+2.70%p), 미발생 4/9→5/9, 별도 가정 대조 2/4→4/4. 관찰 오판 4건 유지·높은 보류·추가 지연으로 운영 미적용.

[사건 핵심·부정 단서·수식 관계 분리 진단](nlu_safety_negation_scope_result.md): 동일 Kanana Q5 78회(새 22개/별도 기존 4개 후보×3). 발생 12/22→17/22, 미발생 1/11→6/11, 관찰 상태 누락 0/9 유지(기존 이진 교정과 동일). core 정확 0/22, 관계 F1 4.76%, 역사 회귀 0/4, 추가 지연으로 운영 미적용.

[부정 범위 후보 생성·ID 선택 진단](nlu_safety_negation_scope_ids_result.md): 어절/형태소/합집합×5·8 오프라인 비교, E 정확 후보 13/22→20/22·전체 구조 포함 12/22→19/22. 동일 Q5 추가 26회, E 정확 선택 1/22·단서 정확 F1 9.59%·관계 정확 F1 5.48%, 기존 발생 12/22→15/22(이진/자유 인용 17/22보다 낮음), 별도 역사 회귀 0/4→3/4. 과잉 단서·추론 지연으로 운영 미적용.

[단서 후보 축소 및 그룹 선택 진단](nlu_safety_negation_scope_pruning_result.md): 5개 오프라인 비교에서 E+C 2,443→528개(-78.39%), 전체 필요 후보19/22 유지·C18/20→20/20. 같은 작은 후보로 이번 Q5 Compact/Grouped 각 26회(총 52회), HTTP P50 Compact 21.42초/Grouped 23.27초(별도 세션의 기존 Wide 기록 71.54초), 발생 합성 15/22→14/22·13/22, grouped 계약 오류6건 및 낮은 관계 정확도 때문에 운영 미적용.

[부정 단서 계층적 분류 진단](nlu_safety_negation_scope_hierarchy_result.md): 동일 Q5 58회(선택26/종류16/관계16), 개발 C 정확 선택 1/20·종류1/1·관계0/1, 이전 방식과 공통 정확 좌표 없음. 전체 정확 상태 12/22(기존 scalar 동일), 관찰 상태 미발생 오제거1/9, 그룹 중복 오류7/22. 논리 HTTP P50 24.87초(별도 세션 및 무효 포함); 운영 미적용.

[부정 단서 Oracle 분류 단독 진단](nlu_safety_negation_scope_oracle_result.md): 고정 혼합43후보(양성20·검수 음성23), Q5 88회 계약 유효. 독립 결합→Joint exact triple 14/43→27/43, 양성5/20→6/20·음성9/23→21/23, HTTP 논리 합/Joint P50 14.81→7.69초. 다른 사건 recall0/6 및 NG15 잠재 오제거1건으로 운영 미적용. 정답 좌표 제공 개발 진단, 서비스 개선율 아님.

[사건 기준 정보 Anchor Ablation](nlu_safety_negation_scope_anchor_ablation_result.md): 동일 고정43후보·Q5 44회, 기준 정보 제거 시 cue F1 38.89→53.66%, 다른 사건 누락6/6→3/6, 음성 오승인9/23→10/23 및 음성 전용 사건 오승인2/4→4/4. HTTP P50 7.11→5.66초, 운영 미적용·독립 안전 평가 아님; 반복 진단보다 릴리스 검증 우선.

</details>
