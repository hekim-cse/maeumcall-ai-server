# 마음콜 구조화 NLU 모델 평가

이 문서의 `human_authored` corpus와 Freeze Record V4는 **사람 직접 작성 공식
벤치마크를 준비하는 경로**다. 별도로 진행한 AI 작성·사용자 1인 검수 내부 비교는
[일반 64건·안전 16건 결과](../../docs/portfolio/nlu_internal_test80_verified_result.md)와
[전용 실행 도구](../../experiments/internal_test_pair_v1/README.md)에 기록한다.
두 경로의 출처·coverage·점수 발행 조건은 서로 대체하지 않는다.

2026-12-08 [A/S 원문 후보 선택 개발 평가](../../docs/portfolio/nlu_safety_inventory_selection_development_result.md)는
기노출 ES에서 후보 포함률(제품 20/20, 사건 22/22)과 모델 선택(제품 17/20, 그룹 사건 1/22)을 분리했다.
사건 의미 판별 실패로 서비스 통합과 신규 내부 96건 평가를 보류했다.

[위험 언급 문장 관문 개발 결과](../../docs/portfolio/nlu_safety_hazard_presence_gate_development_result.md)는
어휘 단서와 실모델 언급·불확실을 합집합으로 보존해 ES 사건 후보 22/22와
RE/V 지정 위험 문장 32/32를 유지했다. 이전 선택의 오프라인 투영은 새 사건 선택 실험이 아니다.

[실모델 후보 짝 비교](../../docs/portfolio/nlu_safety_filtered_event_pair_development_result.md)는
별도 고정 V2 40회에서 정확 사건 선택 1/22 유지, 구간 불일치 105→54를 확인했다.
관문 비용을 합한 종단 간 성능은 실측하지 않았고 서비스 통합은 보류한다.

[사건 의미 판별 실패 진단 및 명시적 보류 비교](../../docs/portfolio/nlu_safety_event_semantic_error_diagnosis.md)는
비정답 끝 그룹 선택 33/33과 정답 시작 경계 실패 21/22를 분리했고,
보류 표현만 바꾼 실모델 40회에서도 정확 사건 1/22 및 중첩 충돌 52건을 개선하지 못했다.

[단계적 사건 추론 실모델 비교](../../docs/portfolio/nlu_safety_staged_event_pair_development_result.md)는
기존 20회·개선 80회에서 중첩 충돌 52→6, 구간 불일치 54→24를 확인했으나
구간+발생 상태 1/22 유지, 의미 판별 후보 4개 소실 및 지연 증가로 개발 관문을 통과하지 못했다.

[후보 순위화 및 구간 경계 실모델 비교](../../docs/portfolio/nlu_safety_span_ranking_boundary_development_result.md)는
기존 S1/S2로 후보 293개, 정답 18/22를 동일하게 유지한 80회 비교에서 직접 2/22, 순위화 Top1 3/22, 경계 분리 1/22를 얻었다.
Top3 포함 5/18은 진단 지표이며 발생 상태·서비스 정확도는 평가하지 않았다.

[후보 표시 순서 통제 비교](../../docs/portfolio/nlu_safety_span_order_bias_development_result.md)는
같은 스키마·후보·S1/S2 상태를 유지한 60회에서 역순·무작위가 기존 대비 22/26·20/26 선택을 바꿨으나
정확 구간은 2/22·0/22·1/22였다. 프롬프트 표시 순서 효과만 검증했고 서비스 적용은 보류한다.
[enum 순서 및 후보 ID 통제 비교](../../docs/portfolio/nlu_safety_span_enum_id_development_result.md)는 같은 S1/S2 및 후보를 사용한 80회에서 enum 단독 변경을 통제했다. enum 역순·무작위는 정규화 선택 불변, ID 재부여는 10/26 변경, 정확 구간 2/22→3/22였으며 서비스 적용은 보류한다.
[시작 경계·구문 후보 축소·선택 보류 비교](../../docs/portfolio/nlu_safety_span_refinement_development_result.md)는 이전 실모델 끝 선택을 고정한 80회 비교다. 구문 축소 242→213개, 포함 정답 16→15, 정확 구간 1/22→4/22이나 동일 요청 변동이 관찰되어 적용 보류했다. 순서 합의는 정확 구간 0/22였다.
[구문 후보 순위화와 반복 요청 비교](../../docs/portfolio/nlu_safety_span_syntax_rank_development_result.md)는 고정 끝 후보 242개·정답 16/22를 보존한다. 기존·반복·순위·반복 정확 1/22·1/22·2/22·1/22, 동일 요청 반복 선택 변동 1/26 및 2/26; 실제 순위 변경 사례 정확 0/7 유지. 서비스 미적용.
[후보별 의미 적합성 판별 비교](../../docs/portfolio/nlu_safety_span_pointwise_development_result.md)는 20회 직접 선택 및 242회 개별 판별에서 모든 후보 exact, 비정답 226개 모두 통과, 26개 묶음 동률로 보류했다. 정확 1/22→0/22 및 누락 21/22→22/22. 서비스 미적용.
[후보 분류 붕괴 원인 진단](../../docs/portfolio/nlu_safety_pointwise_collapse_development_result.md)은 고정 대조쌍 8개·64회 비교로 enum 역순/이진에서도 exact만, 두 후보 대조에서도 both만 출력됨을 확인했다. 모든 조건 균형 정확도 50%, 원인 미확정.
[추론 환경 및 교차 모델 비교](../../docs/portfolio/nlu_safety_inference_runtime_development_result.md)는 같은 16개 후보·64 생성 요청에서 Kanana 50%/0%, Qwen 56.25%/43.75%를 측정했다. 형식 오류 13건, 템플릿 32/32 반영, 토큰 API 64/64 및 별도 분석 51/51 유효 라벨 정렬을 확인했다. 서비스 미적용.
[한국어 Cross-Encoder 비교](../../docs/portfolio/nlu_safety_cross_encoder_development_result.md)는 KURE에서 독립 16/16 출력 유효, 정확도 50%, 정밀도 50%, 재현율 100%, 음성 배제 0%, 순위 2/8을 확인했다. CPU 로컬 지연과 #167 HTTP 지연 분리, 서비스 미적용.
[전용 구간 학습 준비도](../../docs/portfolio/nlu_safety_span_training_readiness.md)는 ES 원시 후보 689개/정답 22개/동일 끝 대조 기회 173개 및 고정 범위 242/16/136을 재산출하고, 추가 재검수 원문 244개를 학습 라벨과 분리했다. 학습·새 테스트 호출 없음.
[구간 학습 검수 채택 및 개발 분할](../../docs/portfolio/nlu_safety_span_training_adoption_split.md): 기존 초안 244개, 250 exact·474 not_exact·1 보류로 채택 원장 고정, 정규화 중복 0·유사 링크 116·할당 블록 9, 그룹 비교차 195/49 분할. 전체 사건 목록 미확정, 신규 모델 호출·학습·독립 test 없음.
[사건 목록 추가 검수와 의미 계열 감사 v2](../../docs/portfolio/nlu_safety_span_inventory_adoption_v2.md): 사용자 채택 54개, 양성 279·음성 473·보류 1·격리 1, 새 양성 가시 후보 29/29. 의미 대비 계열 추가 그룹화로 182/62 발화, 3/1 할당 블록의 개발 분할을 기록했다. 학습 준비도·독립성 미입증, 실제 모델 학습·서비스 변경 없음.
[ND32 채택과 후보 검수·의미 계열 분할 v3](../../docs/portfolio/nlu_safety_span_nd_training_provisional_v3.md): 27개 채택 경계 중 가시 후보 26/27, 신규 미검수 후보 127개(승인 음성 0), 보수적 계열 6개와 잠정 261/15 분할. 독립 학습·검증 부적합, 모델 학습·서비스 적용 없음.
[ND 음성 채택 및 개발 분할 v4](../../docs/portfolio/nlu_safety_span_nd_negative_adoption_v4.md): 98 not_exact·29 보류 승인, 총 가시 양성 305·음성 571, 잠정 261/15 발화와 1/5 그룹 유지. ND17-E01 미생성 및 대체 후보 보류 보존. 학습·독립 검증 부적합.
[계보 분리 파일럿 채택·후보 검수](../../docs/portfolio/nlu_safety_span_acq_adoption_split.md): 24개 가상 원본 16/8, 실제 AI 작성 맥락 2/1, 채택 정답 가시 포함 16/20, 신규 95개 미검수(59 not_exact·36 보류 제안). 계보 교차 0, 공통 AI 민감도에서 그룹 1개, 독립성·학습 준비도 미충족.
[ACQ24 음성 채택과 계보 분할 v2](../../docs/portfolio/nlu_safety_span_acq_negative_adoption.md): 신규 59 not_exact 승인, 36 보류, 전체 양성 20 중 가시 16, 후보 선택 승인 75개. 실제 작성 계보 2/1, 잠정 16/8 발화 분할 유지. 독립 학습·검증 관문 미충족.
[한국어 종결 경계 확장 후보 생성기 v2](../../docs/portfolio/nlu_safety_span_candidate_recall_extension_development_result.md): 기노출 300발화에서 가시 정답 포함 321/326→326/326, 생성 후보 6,570→6,879(+4.70%), 기존 승인 음성 630·보류 66·격리 1 좌표 보존. 8개 조건의 좌표 감사이며 추가 미검수 좌표 304개, 모델 선택·학습·서비스 적용 없음.
[v2 신규 후보 채택 및 개발 분할 갱신](../../docs/portfolio/nlu_safety_span_lattice_v2_candidate_adoption.md): 추가 음성 235개·보류 69개 채택, 기존 양성 326개 유지(가시 321→326), 승인 음성 630→865. 후보 좌표 기준 중복·충돌·계보 감사, 독립 학습 관문 미충족(모델 실행 없음).
[공개 리콜 원천 파일럿 채택](../../docs/portfolio/nlu_safety_span_public_recall_pilot_adoption.md): 서로 다른 공고 12개에서 파생한 가상 발화 24개·사건 18개 사용자 채택, 의미 유사 원천 2개·발화 4개 분할 보류. 잠정 공고 원천 7/3, 실제 고객 및 독립 인간 작성 데이터 아님, 학습 관문 미충족.
[공개 리콜 원천 수집 및 계보 후보 배정](../../docs/portfolio/nlu_safety_public_recall_source_intake.md): 공식 CSV 10,157행, 범위 후보 622공고, 잠정 적격 350그룹 중 학습 의도 140·검증 의도 45(187공고). 출처/의미 검수 전 후보이며 독립 학습 관문 미충족.
[공개 리콜 대규모 발화 채택 및 계보 검증](../../docs/portfolio/nlu_safety_public_recall_bulk_adoption.md): 153개 원천 가상 발화 306개 사용자 채택, 추가 8개 원천 분할 보류. 잠정 111/34개 원천 및 222/68개 발화, 스트레스 계열 102/32개. 공통 AI 작성 계보 및 미검수 음성 후보로 학습/운영 적용 미승인.
[공개 리콜 대조 구간 채택 및 학습 준비도](../../docs/portfolio/nlu_safety_public_recall_bulk_negative_adoption.md): 신규 정확 경계 음성 21개와 보류 55개 사용자 채택; 잠정 학습/검증 음성 15/6개, 가시 정확 참조 158/48개. 독립성 및 유형별 균형 관문 미충족, 학습/운영 미승인.
[유형별 대조 구간 추가 채택 및 의미 계약 검토](../../docs/portfolio/nlu_safety_public_recall_bulk_targeted_adoption.md): 추가 음성 32개·보류 57개 채택, 누적 53/112개. 무사건 음성 수량 목표만 충족, 의미 대체/정확 경계 분리 검토 및 독립성 관문 미충족. 학습/운영 미승인.
[의미 대체 구간 채택 및 정확·의미 이중 평가](../../docs/portfolio/nlu_safety_public_recall_bulk_semantic_adoption.md): 기존 정확 판단을 보존하며 별도 의미 충분 14개, 불충분 7개, 추가 보류 3개 채택. 일대일 매칭, 미판정·중복 분리. 개발 평가 전용, 학습 및 서비스 미승인.
[고정 후보 격자 실모델 이중 평가](../../docs/portfolio/nlu_safety_bulk_lattice_pair_result.md): 36발화·2모델·2조건 총 144회. Kanana/Qwen 모두 엄격 F1 0, 승인된 의미 적중 0/23; Qwen 계약 통과 14/36→18/36, 원시 겹침과 빈 선택 부재가 병목. 기노출 개발 진단, 서비스 변경 없음.
[사건 존재·후보 그룹화·단일 선택·보류 단계 비교](../../docs/portfolio/nlu_safety_staged_ablation_result.md): 같은 Kanana Q5 36발화·180회. 존재 판별 29/36(언급 분류), 무사건 원시 비어 있지 않은 선택 13/13→3/13, 미발생 참조 4건 누락. 그룹 맵은 과잉 선택을 악화시키며 전 조건 승인 정확 F1 0. 개발 진단, 서비스 모델 유지.
[전체 사건 수 제한과 그룹별 음성 판별 2×2 비교](../../docs/portfolio/nlu_safety_sparse_ablation_result.md): 같은 Kanana Q5 36발화·180회. 제한 적용 시 동일 승인(36/36)과 3개 초과 원시 선택 3→0건(필터 없음), 겹침 99→16쌍. 그룹 필터 후보 904→581·F1 3.64→7.55%, 미발생 경계 누락 4/5→5/5 및 관찰 후보 1개 제외. 기노출 개발 진단, 운영 적용 없음.
[사건 의미 충분성과 발생 상태 분리 진단](../../docs/portfolio/nlu_safety_semantic_occurrence_diagnostic_result.md): 같은 Kanana Q5 76개 고유 구간, 113회. 의미 검수44개 정확도 22.73%, 충분 재현 4/37. 발생 상태 조건부 32/37(86.49%), 기존 실제 선택의 검수 구간 3/5→5/5 및 3/6→6/6, 의미 gate는 해당 정답 전부 거절. 기노출 개발 진단, 운영 미적용.

[의미 과거절과 미발생 사건 분류 절제 비교](../../docs/portfolio/nlu_safety_semantic_occurrence_ablation_result.md): 동일 Kanana Q5 299회 개발 진단. 의미 10/44 기준·enum 역순·JSON-only 동일, 한국어 라벨 9/44. 발생 32/37 유지, 독립 미발생 교정 합성 33/37(+2.70%p), 미발생 4/9→5/9, 별도 가정 대조 2/4→4/4. 관찰 오판 4건 유지·높은 보류·추가 지연으로 운영 미적용.

[사건 핵심·부정 단서·수식 관계 분리 진단](../../docs/portfolio/nlu_safety_negation_scope_result.md): 동일 Kanana Q5 78회(새 22개/별도 기존 4개 후보×3). 발생 12/22→17/22, 미발생 1/11→6/11, 관찰 상태 누락 0/9 유지(기존 이진 교정과 동일). core 정확 0/22, 관계 F1 4.76%, 역사 회귀 0/4, 추가 지연으로 운영 미적용.

[부정 범위 후보 생성·ID 선택 진단](../../docs/portfolio/nlu_safety_negation_scope_ids_result.md): 어절/형태소/합집합×5·8 오프라인 비교, E 정확 후보 13/22→20/22·전체 구조 포함 12/22→19/22. 동일 Q5 추가 26회, E 정확 선택 1/22·단서 정확 F1 9.59%·관계 정확 F1 5.48%, 기존 발생 12/22→15/22(이진/자유 인용 17/22보다 낮음), 별도 역사 회귀 0/4→3/4. 과잉 단서·추론 지연으로 운영 미적용.

[단서 후보 축소 및 그룹 선택 진단](../../docs/portfolio/nlu_safety_negation_scope_pruning_result.md): 5개 오프라인 비교에서 E+C 2,443→528개(-78.39%), 전체 필요 후보19/22 유지·C18/20→20/20. 같은 작은 후보로 이번 Q5 Compact/Grouped 각 26회(총 52회), HTTP P50 Compact 21.42초/Grouped 23.27초(별도 세션의 기존 Wide 기록 71.54초), 발생 합성 15/22→14/22·13/22, grouped 계약 오류6건 및 낮은 관계 정확도 때문에 운영 미적용.

[부정 단서 계층적 분류 진단](../../docs/portfolio/nlu_safety_negation_scope_hierarchy_result.md): 동일 Q5 58회(선택26/종류16/관계16), 개발 C 정확 선택 1/20·종류1/1·관계0/1, 이전 방식과 공통 정확 좌표 없음. 전체 정확 상태 12/22(기존 scalar 동일), 관찰 상태 미발생 오제거1/9, 그룹 중복 오류7/22. 논리 HTTP P50 24.87초(별도 세션 및 무효 포함); 운영 미적용.

[부정 단서 Oracle 분류 단독 진단](../../docs/portfolio/nlu_safety_negation_scope_oracle_result.md): 고정 혼합43후보(양성20·검수 음성23), Q5 88회 계약 유효. 독립 결합→Joint exact triple 14/43→27/43, 양성5/20→6/20·음성9/23→21/23, HTTP 논리 합/Joint P50 14.81→7.69초. 다른 사건 recall0/6 및 NG15 잠재 오제거1건으로 운영 미적용. 정답 좌표 제공 개발 진단, 서비스 개선율 아님.

[사건 기준 정보 Anchor Ablation](../../docs/portfolio/nlu_safety_negation_scope_anchor_ablation_result.md): 동일 고정43후보·Q5 44회, 기준 정보 제거 시 cue F1 38.89→53.66%, 다른 사건 누락6/6→3/6, 음성 오승인9/23→10/23 및 음성 전용 사건 오승인2/4→4/4. HTTP P50 7.11→5.66초, 운영 미적용·독립 안전 평가 아님; 반복 진단보다 릴리스 검증 우선.

## 평가 범위

이 평가는 마음콜의 32개 전체 시나리오 중 로컬 Hugging Face 모델이 실제로
구조화 분석을 담당하는 16개 상세 그래프만 다룬다.

- 예약 4개: 병원, 식당, 미용실, 스터디룸
- 교수님 3개: 면담 예약, 과제 문의, 결석 사유 전달
- 배달 3개: 주문 변경, 배달 지연 문의, 환불·재배달 문의
- 시청 3개: 여권 발급 문의, 주민등록 등본 문의, 대형폐기물 배출
- 고객센터 3개: 인터넷·통화 문제, 요금·약정 상담, A/S 접수

가족·친구·연인·회사에 속한 등록형 자유 대화 시나리오는 모델의 책임과 출력
계약이 다르므로 이 점수에 섞지 않는다. 자유 대화의 말투와 자연스러움은 별도
평가로 관리한다.

## 왜 기존 결과를 최종 근거로 사용할 수 없는가

기존 `experiments/hf_model_eval` 기록은 모델 선택 과정의 역사 자료로 보존한다.
다만 병원 예약 문장 한 건을 중심으로 실행했고, 사람이 1~5점을 부여한 항목이
많아 현재 구조화 NLU 모델의 선택 근거로는 부족하다.

- 16개 상세 그래프를 모두 포함하지 않았다.
- 같은 유형의 발화를 여러 개 평가하지 않아 우연한 성공을 구분할 수 없다.
- 단일 지연시간만 기록해 중앙값과 느린 요청 구간을 알 수 없다.
- 필드 누락, 사실 생성, 행동 분류 실패를 별도 수치로 계산하지 않았다.
- 현재 모델 역할은 자연어 응답 한 문장 생성이 아니라 업무 필드와
  `user_action`을 JSON으로 구조화하는 일까지 포함한다.
- 모델 저장소의 정확한 커밋과 평가 데이터 버전이 결과에 함께 고정되지 않았다.

새 평가는 기존 문서를 덮어쓰지 않는다. 과거 의사결정은 역사로 남기고, 현재
서비스 계약에 맞는 재현 가능한 벤치마크 결과를 별도로 생성한다.

## 평가 단위

### 1. 단일 턴 구조화 추출

모델이 현재 대화 상태와 사용자 발화 한 건을 받아 다음 값을 정확히 반환하는지
평가한다.

- `intent`: 어떤 업무인지 나타내는 고정 코드
- 업무 필드: 날짜, 시간, 주문 식별 정보(주문번호 또는 배송지), 문의 유형처럼 발화에서 명시된 값
- `user_action`: 정보 제공, 확인, 수정, 취소, 마무리 같은 현재 행동
- `change_field`: 공통 업무 그래프에서 사용자가 바꾸려는 필드

이 평가는 모델 자체의 추출 성능을 측정한다. LangGraph의 다음 상태 결정이나
응답 문장 생성 결과는 포함하지 않는다.

### 2. 다중 턴 그래프 궤적

단일 턴 추출기가 안정화된 뒤, 여러 발화를 차례로 입력해 다음을 평가한다.

- 이전 턴의 값이 다음 턴에도 보존되는가
- 수정 발화가 기존 값을 정확히 교체하는가
- 누락 필드를 모두 채우면 확인 상태로 이동하는가
- 확인, 취소, 안전 분기, 종료가 허용된 경로로만 이동하는가
- 사용자가 말하지 않은 값이 상태에 새로 생기지 않는가

두 평가를 분리하면 실패 원인이 모델 추출인지 LangGraph 상태 전이인지 구분할
수 있다.

## 골든 데이터 계약

`gold_dataset.schema.json`은 사람이 작성하고 검수한 정답 데이터의 형식을
정의한다. 각 케이스에는 다음 정보가 들어간다.

- 고유한 케이스 ID, 원본 대화 그룹 ID와 데이터 분할
- 시나리오 키와 현재 대화 상태
- 현재까지 검증된 필드, 서버가 제시한 예약 대체 시간과 이번 사용자 발화
- 정답 intent, 정답 user_action, 정답 change_field
- 각 필드가 null이어야 하는지 또는 허용되는 정확한 문자열 목록
- 어려움의 원인을 나타내는 태그
- 작성·검수 상태

값 비교에는 유사도 임계값이나 의미 추측을 사용하지 않는다. 같은 뜻으로 인정할
표현이 여러 개라면 사람이 데이터 작성 시 `accepted_values`에 명시한다. 평가기는
그 목록과 정확히 일치하는지만 판단한다.

`draft`와 `reviewed` 케이스는 점수 계산에 포함하지 않는다. 정답 합의를 마친
`adjudicated` 케이스만 마음콜 프로젝트 내부 공식 벤치마크 결과에 사용할 수 있다.
여기서 `adjudicated`는 오류나 의견 차이를 해결해 정답을 최종 확정한 상태라는
뜻이다. 케이스 안의 상태 문자열과 별도로 검증할 수 있도록 검수 원장이 최종 case
내용의 지문·adjudicator 역할 ID·확정 시각·판단 근거를 함께 보존한다. 검수 원장은
여러 사람이 검토했다거나 특정 인물이 승인했다는 사실을 암호학적으로 증명하지
않으며, 실제 변경 과정은 Git 커밋과 PR 이력으로 함께 추적한다.

현재 구현된 범위는 다음과 같다.

- 16개 라이브 추출 계약과 연결된 골든 데이터 스키마
- 현재 대화 상태에서 허용된 행동만 인정하는 상태-행동 계약
- 확인·완료·변경 같은 행동과 이번 발화에서 새로 추출한 필드가 모순되지 않는지 검사하는 action-field 교차 계약
- 예약 4개에서 선택 시간이 서버가 실제 제시한 대체 시간과 정확히 일치하는지 검사하는 동적 문맥 계약
- 계약 성공률, intent·행동·필드·사실 생성·누락 전역 집계기
- validation과 test 각각에서 상태-행동·행동-필드·시나리오별 난이도 태그 누락을 검사하는 V3 벤치마크 프로필
- 행동 이름의 접두사를 추측하지 않고 35개 라이브 행동의 수정·확인·취소·종료 의미를 명시해 태그와 coverage가 함께 사용하는 단일 계약
- 업무 workflow의 이전 필드 문맥과 예약의 대안시간 제시·미선택·선택 관계를 검사하는 V3 coverage 계약
- 같은 시나리오 안의 긍정 행동↔unknown, 예약 대안 행동, workflow 단계 행동을 명시하고 문자열 유사도 없이 대조하는 contrast manifest 계약
- 대조 묶음 전체의 지문과 검수자 역할 ID·시각·근거를 연결해 관계 변경 시 기존 승인 레코드의 재사용을 막는 검사
- 업무 상태와 현재 필드 값이 실제 그래프 계약에 맞는지 확인하는 검사
- 같은 원본 대화 그룹이 서로 다른 분할에 섞이지 않도록 막는 검사
- development·validation·test를 한 파일에 보존하고 전체 corpus 지문을 고정하는 검사
- `test` 분할과 `adjudicated` 상태를 강제하는 공식 결과 후보용 데이터 관문
- validation·test 케이스와 일대일로 연결되는 버전 지정 작성 지침·검수 원장 계약
- 공식 test 준비와 채점 직전에 작성 지침·검수 원장 지문을 다시 대조하는 검사
- 의미 원본 그룹별 작성 파일을 결정론적 순서의 V2 corpus로 합치는 compiler
- 그룹 파일과 분리된 원장에서 `conversation_group_id`별 split을 한 번만 소유하고, 원장과 작성 그룹의 정확한 일치를 강제하는 검사
- 공식 결과 후보에 split 원장의 의미 기반 SHA-256 식별값을 함께 보존하고 채점 직전에 다시 대조하는 검사
- 라이브 계약과 V3 문맥·대조 정책에서 1,562개 작성 의무를 자동 생성하는 V3 의무 목록
- source·split·compiled corpus·작성 지침·검수 원장·contrast·Coverage V3·AI-origin policy 조합과 입력 Git 커밋을 한 레코드로 고정하는 현재 freeze record V4 계약
- freeze record가 가리킨 Git blob snapshot으로 공식 test를 준비하고 채점 직전에 같은 레코드·artifact·프로필을 다시 검증하는 경계
- 선택형 필드 한 건이 여러 enum 선택지 coverage를 대신하지 못하게 하는 검사
- 작성자가 다른 그룹 ID를 붙여도 완전히 동일한 모델 입력의 corpus 내 중복을 막는 검사
- AI가 만든 제안을 `human_authored` source와 분리하고 16개 시나리오 모두에
  `ai_assisted_unreviewed` hard-negative 시작 제안을 제공하는 draft sidecar 계약

프로필 내용은 정렬된 JSON으로 직렬화한 뒤 SHA-256 지문(프로필 내용 식별값)을
계산한다. 이후 실행 manifest(실행 조건 기록 파일)는 프로필 이름뿐 아니라 이
지문도 저장해야 하므로, 같은 V3 이름 아래 계약 내용이 바뀐 실행을 같은 조건으로
오해하지 않는다. 현재 V3는 action-field 규칙, 업무 현재 문맥, 예약 대안시간
관계와 contrast 역할 정책도 지문에 포함한다. 기대 지문을 코드에
고정했기 때문에 이 채점 계약이 바뀌면 자동 테스트가 중단되며, 기존 지문을
덮어쓰는 대신 새 프로필 버전을 만들어야 한다.

작은 사용자 정의 프로필은 개발 중 검사에만 사용할 수 있다. 공식 결과 후보용
test slice는 호출자가 명시한 versioned freeze record 경로가 없으면 준비할 수 없다.
검증기는 레코드가 가리키는 입력 Git 커밋의 source·split·compiled corpus·작성 지침·
검수 원장·contrast manifest·Coverage V3 의무 목록 blob을 불변 snapshot으로 읽는다.
현재 작업 파일도 그 snapshot과 정확히 같은지 확인하며, validation과 test coverage,
프로필·데이터 지문을 다시 계산한다. 최종 점수 계산 직전에도 같은 레코드와 Git
snapshot을 다시 검증한다. `latest`나 `current` 같은 움직이는 기본 경로는 사용하지 않는다.
이 과정에서 수동 조립된 프로필·데이터의 불일치, 컴파일 산출물의 직접 수정과
test-only 축소를 거부하지만,
지문 자체는 인증이나 전자서명이 아니라 내용이 같은지 확인하는 식별값이다.
freeze record 파일 자체도 현재 Git `HEAD`에 커밋된 정확한 blob과 같아야 한다.
다만 SHA-256과 일반 Git 이력은 승인자의 실제 신원을 증명하지 않는다.

`benchmark.py`의 밑줄(`_`)로 시작하는 준비·채점 함수는 단위 테스트와 내부 조합을
위한 저수준 함수이며 공식 결과 발행 경계가 아니다. 작성 원본만 받는 준비·채점
함수도 내부 저수준 함수로 내렸다. 현재 공개 공식 준비·채점 경계는 호출자가 명시한
freeze record를 필수로 요구한다. 향후 실모델 실행기와 결과 manifest도 이 공개
경계만 사용하고, 검증된 record fingerprint가 없는 저수준 점수를 공식 결과로
직렬화하지 않아야 한다.

여기서 `corpus`는 development·validation·test를 모두 포함한 평가 원본 전체
묶음이고, `test slice`는 그 corpus 중 `test` 분할에 속하면서 고정 프로필의
검사 조건을 모두 만족한 케이스 묶음이다. 상태와 행동을 각각 한 번 포함하는
것만으로는 부족하다. 예를 들어 `confirming` 상태에서 `cancel`이 허용된다면
그 상태-행동 조합 자체가 데이터에 있어야 한다. 배달·시청·고객센터의 공통
workflow 기반 상세 그래프는 현재 필드 문맥도 검사하므로, 확인 상태라면 필수 필드가 모두
채워져야 하고 선택형 필드는 계약에 선언된 값만 사용해야 한다.

현재 사람 작성 development 초안은 16개 구조화 NLU 시나리오의 hard-negative
1건씩, 16개 시나리오의 첫 정상 정보 제공 1건씩, 예약 4개 시나리오의 후속 정보
제공 1건씩을 합쳐 총 36건이 존재한다.
정보 제공 사례는 사용자가 실제로 말한 필드만 정답으로 채우고 나머지는 `null`로
두며, 예약은 `greeting → continue_collecting`, 교수님 시나리오는 각 업무별
`provide_*_info`, 배달·시청·고객센터 workflow는 `provide_details` 계약을 검증한다.
예약 후속 사례는 그래프에 이미 저장된 값을 라벨에 반복하지 않고 이번 발화에서
새로 제공한 필드만 검증한다. 아직 구현하지 않은 범위는 공식 validation·test 골든
데이터와 그 데이터에 대응하는 검수 원장·
contrast manifest·실제 freeze record, 실모델 실행기,
시나리오·태그별 집계, p50·p95·토큰·메모리 측정, 실행 manifest와 결과 파일이다.
따라서 현재 단위 테스트 수치는 후보 모델의 성능 점수가 아니다.

현재 36건을 Coverage V3 작성 의무 목록과 대조한 development 진단은 전체 1,562개 중
349개가 정적 계약상 관측되고 1,213개가 미관측 상태다. 이 결과는 `qualification_status`가
`unqualified_development_diagnostic`으로 고정된 작성 진척 보고서다. development 초안의
범위를 보여 줄 뿐 공식 validation·test coverage 통과나 모델 점수를 뜻하지 않는다.
contrast 역할 75개는 실제 contrast manifest가 없으므로 모두 미충족으로 유지한다.
`negation`·`ellipsis`·`colloquial`·`ambiguous`처럼 문장 의미를 사람이 판단해야 하는
태그는 development draft에 문자열만 붙여도 진척이 늘지 않으며, 검수 전까지 미관측으로
유지한다.

이 미관측 목록에서 `field_present` 24개를 정확히 한 번씩 겨냥한 AI 후보를
`drafts/coverage-candidates.v1.json`에 별도 저장한다. 후보를 사람 작성 데이터로
재라벨링하지 않고 진단기에만 대입한 정적 투영은 233개 의무를 추가로 관측해 349개에서
582개가 된다. 현재 후보는 `ai_assisted_unreviewed`이고
`automatic_promotion_allowed: false`이므로 이 값은 AI sidecar의 계약상 관측 잠재력일
뿐 공식 corpus 진척이나 coverage 통과가 아니다. 사람이 문장을 다시 쓰면 같은 233개
증가가 보장되지도 않는다. 사용자는 커밋된 작업지 원본을 직접 고치지 않고 작업용 사본에서
각 후보를 승인·수정 필요·거부 중 하나로 검토할 수 있지만, 체크만으로 corpus에 들어가지는
않는다.

첫 후보 묶음을 누적한 뒤에도 미관측인 `current_field_present` 의무 4개는
`drafts/coverage-candidates.v2.json`의 두 번째 독립 묶음이 정확히 한 번씩 겨냥한다.
기존 값의 삭제를 요청하는 `change_detail` 사례이며, V1 후보까지 포함한 진단 투영
582개에서 31개를 더 관측해 613개가 된다. 이 수치 역시 실제 corpus에 후보를 넣은 결과가
아니라 provenance-neutral 진단 입력의 잠재 범위다. 실제 사람 작성 corpus는 계속 36건,
정적 관측 349개이고 두 후보 묶음 모두 자동 승격할 수 없다.

두 번째 묶음까지 누적한 뒤 남은 `alternative_time_relation` 의무 31개는
`drafts/coverage-candidates.v3.json`의 세 번째 묶음이 정확히 한 번씩 겨냥한다.
예약 불가·대안 제시 상태에서 후보가 없음, 후보가 있지만 선택하지 않음, 제시된 후보를
선택함을 행동별로 분리한다. 31개 관계 외에 상태-행동·날짜 변경 의무도 함께 관측되어
진단 투영은 613개에서 **668개(+55)**로 늘고 894개가 남는다. 이는 여전히
`unqualified` AI sidecar 투영이며 실제 corpus 36건·349개는 변하지 않는다.

세 번째 묶음까지 누적한 뒤 남은 `current_field_option` 의무 34개는
`drafts/coverage-candidates.v4.json`의 네 번째 묶음이 모두 겨냥한다. 서로 다른
필드의 현재 선택값을 한 case에 함께 명시할 수 있어 구조적 최소 후보 수는 19개다.
네 묶음을 함께 진단기에 대입하면 668개에서 **713개(+45)**로 늘고 849개가 남는다.
이 역시 `unqualified` 투영이며 실제 corpus 36건·349개는 변하지 않는다.

네 번째 묶음까지 누적한 뒤 남은 `field_option` 의무 53개는
`drafts/coverage-candidates.v5.json`의 다섯 번째 묶음이 모두 겨냥한다. 한 case에는
각 필드의 선택값을 하나씩만 둘 수 있으므로 시나리오별 필드 최대 잔여값 수를 합한
구조적 최소 후보 수는 27개다. 다섯 묶음을 함께 진단기에 대입하면 713개에서
**776개(+63)**로 늘고 786개가 남는다. 이 역시 `unqualified` 투영이며 실제 corpus
36건·349개는 변하지 않는다.

다섯 번째 묶음까지 누적한 뒤 남은 `change_field` 의무 38개는
`drafts/coverage-candidates.v6.json`의 여섯 번째 묶음이 모두 겨냥한다. 한 case의
`change_field`는 하나뿐이므로 구조적 최소 후보 수는 38개다. 모든 후보는 기존 값을
새 값으로 실제 교체하는 `change_detail` 사례다. 여섯 묶음을 함께 진단기에 대입하면
776개에서 **900개(+124)**로 늘고 662개가 남는다. 이 역시 `unqualified` 투영이며
실제 corpus 36건·349개는 변하지 않는다.

여섯 번째 묶음까지 누적한 뒤 남은 `action_field_present` 의무 28개는
`drafts/coverage-candidates.v7.json`의 일곱 번째 묶음이 모두 겨냥한다. 라이브 계약상
과제 후속 질문만 두 필드를 한 발화에 함께 담을 수 있고 나머지 잔여 행동은 필드 하나만
허용하므로 구조적 최소 후보 수는 27개다. 일곱 묶음을 함께 진단기에 대입하면 900개에서
**959개(+59)**로 늘고 603개가 남는다. 이 수치도 `unqualified` AI sidecar 투영이며
실제 corpus 36건·349개는 변하지 않는다.

## 정답 작성 지침과 검수 원장

`guidelines/annotation-guideline.v1.md`는 필드의 `null` 판정, 행동과 이번 발화
필드의 관계, 예약 대안 시간, 난이도 태그, 개인정보 금지, split 배정과
`draft → reviewed → adjudicated` 승격 기준을 고정한다. 파일의 UTF-8 바이트에서
계산한 SHA-256을 코드에 고정했기 때문에 내용을 조용히 바꾸면 자동 검사가
중단된다. 기준을 바꿀 때는 기존 V1을 덮어쓰지 않고 새 지침 버전을 만든다.

`review_ledger.schema.json`은 validation과 test의 최종 정답마다 다음을 요구한다.

- case ID와 최종 case 전체 내용의 SHA-256
- 적용한 작성 지침 ID와 지침 파일 SHA-256
- 운영 규칙상 개인정보 대신 사용하는 adjudicator 역할 ID
- 시간대가 포함된 확정 시각과 판단 근거
- `approved` 결정

검증기는 validation·test case와 원장 항목의 ID 집합이 정확히 같은지 확인하고,
모든 case가 `adjudicated`인지 검사한다. 정답·상태·split·태그 중 하나라도 바뀌면
case 지문이 달라져 과거 승인을 재사용할 수 없다. development는 작성과 디버깅을
위한 영역이므로 이 최종 승인 원장의 필수 대상이 아니다.

검증기는 adjudicator ID의 소문자 영숫자 형식만 확인한다. 해당 값이 실제로
가명인지, 독립된 다른 사람이 검토했는지, 특정 계정 소유자가 승인했는지는
증명하지 않는다. 원장 전체의 의미 기반 지문은 공식 test 준비 결과에 보존되고
채점 직전에 다시 대조한다. 어떤 source·split·검수·contrast·coverage 조합을 모델
승인 대상으로 정했는지는 versioned freeze record가 함께 고정한다.

이 구현은 **검수 원장의 형식·검증기와 공식 test 경계 연결**을 만든 단계다. 공식
validation·test corpus가 없으므로
가짜 항목이나 임시 adjudicator를 넣은 원장 파일은 만들지 않았다. 실제 원장은
사람이 작성한 validation·test case가 생긴 뒤에만 생성·검수한다.

## Versioned freeze record

`freeze_record.schema.json`은 어떤 평가 조합을 승인 대상으로 정했는지
기록하는 확인서 형식이다. split을 배정하는 원장 자체가 아니라, 다음 artifact와
계약의 정확한 조합을 한 레코드로 묶는다.

- 작성 그룹 source, split 배정 원장, compiled corpus의 raw·semantic 지문
- 작성 지침, validation·test 검수 원장, contrast manifest 지문
- Coverage V3 의무 manifest와 공식 프로필·coverage·contrast 정책 지문
- 공식 corpus에서 그대로 승격할 수 없는 AI 원문·예약 ID를 누적한 additive AI-origin policy V8의 raw·semantic 지문
- dataset·state·authoring·split·review·contrast의 서로 독립적인 버전
- split별 case 수와 전체 group·case ID 집합 지문
- 이 입력들이 커밋된 정확한 Git object format과 full commit SHA

레코드는 자신을 제외한 입력이 모두 들어 있는 커밋 A를 가리킨다. 레코드 파일은
그다음 커밋 B에 추가하므로 자신의 커밋 SHA를 자기 안에 넣는 순환이 생기지 않는다.
공식 검증 시에는 커밋 A의 Git blob을 직접 읽어 하나의 불변 snapshot으로 검증하고,
현재 작업 파일도 같은 바이트인지 확인한다. 레코드 파일 자체는 현재 Git `HEAD`에
커밋된 정확한 blob이어야 한다.

첫 revision은 이전 레코드가 없어야 한다. 다음 revision은 임의의 SHA 문자열이 아니라
호출자가 revision 1부터 순서대로 명시한 모든 이전 레코드 파일을 읽어 같은 `freeze_id`,
연속 revision, 직전 지문을 확인한다. 각 과거 레코드가 가리킨 Git 입력 artifact와 자신의
지문도 과거 커밋에서 다시 검증하며, 과거 artifact가 현재 작업 파일과 같을 필요는 없다.
생성·공식 준비·채점은 모두 같은 전체 계보를 검증한다. 새 레코드는 기존 경로를 덮어쓰지 않고 새 파일로만
원자적으로 생성한다. 절대경로, `..`, source 내부 출력, symbolic-link 경로와
`latest` 기본 탐색은 허용하지 않는다.

`record_fingerprint`는 레코드 전체 내용, `benchmark_identity_fingerprint`는 corpus의
의미·split·검수·contrast·평가 정책 조합을 식별한다. 둘 다 변경 탐지용 SHA-256이며
전자서명이나 승인자 신원 증명이 아니다. 더 강한 공개 후 승인 증명이 필요하면
별도의 서명된 Git tag 또는 외부 보관 정책이 필요하다.
레코드 자체는 실제 사람이 모델 결과를 보기 전에 검토했다는 시점까지
증명하지 않으므로, 사전 승인 순서는 레코드를 먼저 리뷰·병합하는 Git/PR 이력과
후속 실행 manifest에서 관리해야 한다.

현재 생성 형식은 **freeze record V4**다. V2는 V1의 source·split·검수·contrast·coverage
조합에 AI-origin policy V1을 추가한 역사 형식이고, V3는 coverage 후보 V1까지 포함한
AI-origin policy V2를 고정한 역사 형식이다. V4는 정책 ID·schema version·artifact
SHA-256·semantic fingerprint를 일반화하며, 현재는 일곱 번째 coverage 후보 묶음까지 누적한
AI-origin policy V8을 고정한다. V1–V3 레코드와 이전 policy를 가리키는 V4 레코드는 과거 감사 재생을
위해 코드에 남기지만 새 레코드와 공식 준비·채점은 현재 policy V8을 가리키는 Freeze Record V4만 사용한다. 현재는 development 사람 작성 초안 36건과 그
split 원장·compiled corpus만 있으므로 실제 freeze record 파일을 만들거나 데이터셋
동결이 끝났다고 기록하지 않는다.

## 작성 원본과 compiler

AI가 만든 문장을 곧바로 `human_authored` 골든 데이터로 저장하지 않는다.
`drafts/ai-assisted-seeds.v1.json`은 16개 구조화 NLU 시나리오마다 한 건씩 총 16건의
초기 hard-negative 제안을 담은 **공식 corpus 밖 sidecar**다. 모든 제안은
`provenance: ai_assisted_unreviewed`와 `human_review_required: true`를 가지며,
라이브 상태·행동·필드 계약과 Coverage V3의 `greeting→unknown` 의무에 맞는지만
검사한다. 이 파일에는 split이나 `review_status`가 없고 compiler 입력으로 사용할 수
없다. 제안 문장과 `ai-seed-*` ID를 그대로 복사해 `human_authored`라고 표시하는 것도
compiler가 거부한다. 사람은 제안을 참고 자료로만 사용하고, 작성 지침에 따라
문장과 정답을 직접 새로 작성해 별도 `AuthoringGroup` source로 만들어야 한다.
이 작성 단계도 검수 완료나 `adjudicated` 승격을 뜻하지 않는다.

`drafts/human-review-packet.v1.md`는 16개 제안의 시나리오·상태·기준 의무·제안
정답을 한곳에서 보고, 사람이 새 그룹 ID·case ID·발화·최종 정답·판단 근거를
작성하도록 만든 결정론적 작업지 원본이다. 이 파일 자체도 승인 원장이나 골든
데이터가 아니다. 커밋된 원본은 AI 제안과 계약이 바뀌었는지 검사하는 템플릿이므로
직접 채우지 않고 작업용 사본을 만들어 작성한다. 자동 importer를 두지 않아 빈
체크박스나 placeholder가 실수로 공식 source에 들어가는 경로도 만들지 않는다.

`drafts/subagent-assisted-candidates.v1.json`은 서브 에이전트 보조로 작성하고
라이브 계약으로 검증한 두 번째 AI 후보 묶음이다. 16개 시나리오마다 원래 seed와
다른 발화 한 건과
짧은 계약 판단 근거를 담지만 provenance는 계속 `ai_assisted_unreviewed`이고
`automatic_promotion_allowed: false`다. 대응하는
`drafts/subagent-human-review-packet.v1.md`도 사람이 새 표현·정답·근거를 쓰기
위한 참고 양식일 뿐 compiler 입력이나 승인 증거가 아니다. 원본 seed와 서브
에이전트 후보의 ID·발화는 모두 공식 source로 그대로 승격할 수 없다. 발화 차단은
시나리오나 ID에 의존하지 않고 NFC로 정규화한 정확한 원문 지문을 전역 대조하므로,
한글 조합형만 바꾸거나 다른 시나리오로 옮기는 우회도 거부한다. 유사도 임계값이나
공백 보정 같은 휴리스틱은 사용하지 않으므로 구두점·공백·단어를 바꾼 파생문은 자동으로
AI 출처라고 판별하지 않는다. `human_authored` 문자열도 실제 인간 저작이나 재검토 사실의
증명이 아니며, 최종 출처 책임은 후보 기록과 Git/PR 검토 과정에 남긴다.
기존 32개 원문의 ID·종류·시나리오·NFC 지문은
`manifests/ai-origin-policy.v1.json`에 역사 기준으로 그대로 보존한다. 새 coverage 후보
24개를 더한 총 56개 원문은 additive `manifests/ai-origin-policy.v2.json`에 저장한다.
두 번째 coverage 후보 4개까지 누적한 총 60개 원문은
`manifests/ai-origin-policy.v3.json`에 저장한다. 세 번째 coverage 후보 31개까지 누적한
총 91개 원문은 `manifests/ai-origin-policy.v4.json`에 저장한다. 네 번째 coverage 후보
19개까지 누적한 총 110개 원문은 `manifests/ai-origin-policy.v5.json`에 저장한다. 다섯 번째
coverage 후보 27개까지 누적한 총 137개 원문은 `manifests/ai-origin-policy.v6.json`에 저장한다.
여섯 번째 coverage 후보 38개까지 누적한 총 175개 원문은
`manifests/ai-origin-policy.v7.json`에 저장한다. 일곱 번째 coverage 후보 27개까지 누적한
총 202개 원문은 `manifests/ai-origin-policy.v8.json`에 저장한다. V1–V8 정책 지문은 각각
코드에 고정되어 기존 파일을 바꾸면 검사가 중단되며, 현재 AuthoringGroup 차단과
Freeze Record V4는 V8을 사용한다.

`drafts/coverage-candidates.v1.json`은 현재 development 진단에서 빠진 24개 필드의
단일 필드 정보 제공 사례다. 20개 workflow 후보는 기존 값이 일부 채워진 collecting
문맥에서 비어 있던 필드 하나만 제공하고, 예약 4개 후보는 서버가 제시한 대안 시간 중
하나를 정확히 선택한다. `drafts/coverage-review-packet.v1.md`는 사용자에게 새 문장을
계속 작성하도록 요구하지 않고 후보별 `승인 / 수정 필요 / 거부`를 검토하게 한다.
커밋된 원본은 결정론적 생성물이므로 직접 체크하지 않고 작업용 사본에 판단을 기록한다.
승인은 후보의 검토 의사일 뿐 `human_authored`, `reviewed`, `adjudicated` 또는 자동 승격을
뜻하지 않는다.

`drafts/coverage-candidates.v2.json`은 V1을 덮어쓰지 않는 두 번째 묶음이다. V1 투영 뒤
남은 `current_field_present` 의무 4개를 모두 겨냥하며, 현재 저장값을 지우는 수정 발화의
문맥·행동·delta 관계를 함께 검사한다. 대응 작업지 역시 커밋 원본이 아니라 작업용
사본에서만 판단을 기록한다. V1과 V2의 ID·NFC 원문은 전역으로 중복될 수 없고, V2
투영은 V1 artifact와 실제 36건 corpus를 다시 검증한 뒤에만 582 → 613으로 계산한다.

`drafts/coverage-candidates.v3.json`은 V1·V2를 덮어쓰지 않는 세 번째 묶음이다.
V1·V2 artifact와 실제 source·split을 모두 다시 읽은 뒤 613 → 668을 재계산하며,
남은 예약 대안시간 관계 31개가 정확히 모두 사라지는지 검사한다. 31은 후보 수이고
부수적으로 관측되는 의무까지 포함한 실제 marginal gain은 55다. AI-origin policy V4는
이전 60개 원문에 새 31개를 누적한 총 91개 exact NFC 원문을 관리한다. Freeze Record
형식은 V4를 유지하며 이 단계의 공식 경계는 policy V4 descriptor를 요구했다.

`drafts/coverage-candidates.v4.json`은 앞선 세 묶음의 59개 후보를 모두 다시 투영한 뒤
남은 `current_field_option` 의무 34개를 겨냥하는 네 번째 묶음이다. 한 case가 서로
다른 필드의 현재 선택값을 함께 보일 수 있으므로 후보는 34개가 아니라 구조적 하한인
19개다. 누적 진단 투영은 668 → 713이며 부수적으로 관측되는 의무까지 포함한 실제
marginal gain은 45다. 실제 사람 작성 corpus는 계속 36건·349개 정적 관측으로
변하지 않는다. AI-origin policy V5는 이전 91개 원문에 이 19개를 누적한 총 110개
exact NFC 원문을 관리한다. Freeze Record 형식은 V4를 유지하고 현재 공식 경계만
policy V5 descriptor를 요구한다.

`drafts/coverage-candidates.v5.json`은 앞선 네 묶음의 78개 후보를 모두 다시 투영한 뒤
남은 `field_option` 의무 53개를 겨냥하는 다섯 번째 묶음이다. 한 case가 서로 다른
필드의 선택값을 함께 제공할 수 있지만 같은 필드에는 하나의 값만 줄 수 있으므로
시나리오별 하한을 합한 구조적 최소 후보 수는 27개다. 누적 진단 투영은 713 → 776이며
부수적으로 관측되는 의무까지 포함한 실제 marginal gain은 63이다. 실제 사람 작성
corpus는 계속 36건·349개 정적 관측으로 변하지 않는다. AI-origin policy V6는 이전
110개 원문에 새 27개를 누적한 총 137개 exact NFC 원문을 관리한다. Freeze Record
형식은 V4를 유지했으며, 이 단계의 공식 경계는 policy V6 descriptor를 요구했다.

`drafts/coverage-candidates.v6.json`은 앞선 다섯 묶음의 105개 후보를 모두 다시 투영한 뒤
남은 `change_field` 의무 38개를 겨냥하는 여섯 번째 묶음이다. 한 case가 하나의 변경
필드만 가질 수 있어 후보 38개가 구조적 하한이다. 모든 후보는 이전 값과 다른 새 값을
반환하는 실제 교체 사례이며, 누적 진단 투영은 776 → 900이다. 대응하는 행동-필드 있음,
기존 값 교체, 일부 상태-행동과 correction 태그까지 함께 관측되어 실제 marginal gain은
124다. 실제 사람 작성 corpus는 계속 36건·349개 정적 관측으로 변하지 않는다.
AI-origin policy V7은 이전 137개 원문에 새 38개를 누적한 총 175개 exact NFC 원문을
관리한다. Freeze Record 형식은 V4를 유지했으며, 이 단계의 공식 경계는 policy V7
descriptor를 요구했다.

`drafts/coverage-candidates.v7.json`은 앞선 여섯 묶음의 143개 후보를 모두 다시 투영한 뒤
남은 `action_field_present` 의무 28개를 겨냥하는 일곱 번째 묶음이다. 과제 후속 질문의
두 필드만 한 case로 묶고 나머지는 행동별 단일 필드 case로 구성해 구조적 하한 27개를
달성한다. 누적 진단 투영은 900 → 959이고, 상태-행동·기존 값 교체·난이도 태그를 포함한
실제 marginal gain은 59다. 생성 CLI는 새 경로만 허용하며 기존 파일이나 symlink를
덮어쓰지 않는다. 실제 사람 작성 corpus는 계속 36건·349개 정적 관측으로 변하지 않는다.
AI-origin policy V8은 이전 175개 원문에 새 27개를 누적한 총 202개 exact NFC 원문을
관리한다. Freeze Record 형식은 V4를 유지하고 현재 공식 경계만 policy V8 descriptor를
요구한다.
현재 16개 구조화 NLU 전체의 사람 작성 hard-negative와 첫 정상 정보 제공 사례를
development 초안으로 한 건씩 저장했고, 예약 4개에는 부족한 값을 다음 발화에서
채우는 후속 정보 제공 사례도 한 건씩 추가했다. hard-negative는 `greeting → unknown`,
예약 첫 정보 제공과 후속 정보 제공은 `continue_collecting`, 교수님 정보 제공은 각 업무별
`provide_*_info`, 배달·시청·고객센터 workflow 정보 제공은 `provide_details`이며 모두
`review_status: draft`다. 이 36건만으로는 공식 validation·test coverage나
adjudication을 충족하지 않는다. 실제 freeze record도 없으므로 데이터셋 동결을
완료한 것은 아니다.

```bash
# 편집기용 AI 초안 제안 schema와 16개 시작 제안을 재생성한다.
python -m scripts.compile_structured_nlu_corpus draft-schema \
  evals/structured_nlu/ai_draft_seed.schema.json
python -m scripts.compile_structured_nlu_corpus draft-seeds \
  evals/structured_nlu/drafts/ai-assisted-seeds.v1.json

# 커밋된 sidecar가 현재 16개 라이브 계약과 정확히 같은지 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-schema \
  evals/structured_nlu/ai_draft_seed.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-seeds \
  evals/structured_nlu/drafts/ai-assisted-seeds.v1.json

# 16개 제안을 사람이 다시 작성할 작업지 원본을 생성·검사한다.
python -m scripts.compile_structured_nlu_corpus draft-review-packet \
  evals/structured_nlu/drafts/human-review-packet.v1.md
python -m scripts.compile_structured_nlu_corpus check-draft-review-packet \
  evals/structured_nlu/drafts/human-review-packet.v1.md

# 서브 에이전트 후보·schema·사람 작성용 참고 작업지를 생성·검사한다.
python -m scripts.compile_structured_nlu_corpus draft-subagent-schema \
  evals/structured_nlu/ai_subagent_candidate.schema.json
python -m scripts.compile_structured_nlu_corpus draft-subagent-candidates \
  evals/structured_nlu/drafts/subagent-assisted-candidates.v1.json
python -m scripts.compile_structured_nlu_corpus draft-subagent-review-packet \
  evals/structured_nlu/drafts/subagent-human-review-packet.v1.md
python -m scripts.compile_structured_nlu_corpus check-draft-subagent-schema \
  evals/structured_nlu/ai_subagent_candidate.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-subagent-candidates \
  evals/structured_nlu/drafts/subagent-assisted-candidates.v1.json
python -m scripts.compile_structured_nlu_corpus check-draft-subagent-review-packet \
  evals/structured_nlu/drafts/subagent-human-review-packet.v1.md
python -m scripts.compile_structured_nlu_corpus ai-origin-policy \
  evals/structured_nlu/manifests/ai-origin-policy.v1.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy \
  evals/structured_nlu/manifests/ai-origin-policy.v1.json

# 미관측 필드 24개용 후보·schema·승인/수정/거부 작업지를 생성·검사한다.
python -m scripts.compile_structured_nlu_corpus draft-coverage-schema \
  evals/structured_nlu/ai_coverage_candidate.schema.json
python -m scripts.compile_structured_nlu_corpus draft-coverage-candidates \
  evals/structured_nlu/drafts/coverage-candidates.v1.json
python -m scripts.compile_structured_nlu_corpus draft-coverage-review-packet \
  evals/structured_nlu/drafts/coverage-review-packet.v1.md
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema \
  evals/structured_nlu/ai_coverage_candidate.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates \
  evals/structured_nlu/drafts/coverage-candidates.v1.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet \
  evals/structured_nlu/drafts/coverage-review-packet.v1.md
python -m scripts.compile_structured_nlu_corpus ai-origin-policy-v2 \
  evals/structured_nlu/manifests/ai-origin-policy.v2.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v2 \
  evals/structured_nlu/manifests/ai-origin-policy.v2.json

# V1 투영 후 남은 current_field_present 4개용 두 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v2 \
  evals/structured_nlu/ai_coverage_candidate_v2.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v2 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v2 \
  evals/structured_nlu/drafts/coverage-review-packet.v2.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v3 \
  evals/structured_nlu/manifests/ai-origin-policy.v3.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v3 \
  evals/structured_nlu/ai_origin_policy.schema.v3.json

# V1·V2 누적 뒤 남은 대안시간 관계 31개용 세 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v3 \
  evals/structured_nlu/ai_coverage_candidate_v3.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v3 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json \
  evals/structured_nlu/drafts/coverage-candidates.v3.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v3 \
  evals/structured_nlu/drafts/coverage-review-packet.v3.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v4 \
  evals/structured_nlu/manifests/ai-origin-policy.v4.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v4 \
  evals/structured_nlu/ai_origin_policy.schema.v4.json

# V1·V2·V3 누적 뒤 남은 현재 선택값 34개용 네 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v4 \
  evals/structured_nlu/ai_coverage_candidate_v4.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v4 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json \
  evals/structured_nlu/drafts/coverage-candidates.v3.json \
  evals/structured_nlu/drafts/coverage-candidates.v4.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v4 \
  evals/structured_nlu/drafts/coverage-review-packet.v4.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v5 \
  evals/structured_nlu/manifests/ai-origin-policy.v5.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v5 \
  evals/structured_nlu/ai_origin_policy.schema.v5.json

# V1~V4 누적 뒤 남은 출력 선택값 53개용 다섯 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v5 \
  evals/structured_nlu/ai_coverage_candidate_v5.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v5 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json \
  evals/structured_nlu/drafts/coverage-candidates.v3.json \
  evals/structured_nlu/drafts/coverage-candidates.v4.json \
  evals/structured_nlu/drafts/coverage-candidates.v5.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v5 \
  evals/structured_nlu/drafts/coverage-review-packet.v5.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v6 \
  evals/structured_nlu/manifests/ai-origin-policy.v6.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v6 \
  evals/structured_nlu/ai_origin_policy.schema.v6.json

# V1~V5 누적 뒤 남은 변경 대상 38개용 여섯 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v6 \
  evals/structured_nlu/ai_coverage_candidate_v6.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v6 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json \
  evals/structured_nlu/drafts/coverage-candidates.v3.json \
  evals/structured_nlu/drafts/coverage-candidates.v4.json \
  evals/structured_nlu/drafts/coverage-candidates.v5.json \
  evals/structured_nlu/drafts/coverage-candidates.v6.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v6 \
  evals/structured_nlu/drafts/coverage-review-packet.v6.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v7 \
  evals/structured_nlu/manifests/ai-origin-policy.v7.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v7 \
  evals/structured_nlu/ai_origin_policy.schema.v7.json

# V7 산출물 생성 명령은 존재하지 않는 새 경로만 받으며 overwrite를 거부한다.
python -m scripts.compile_structured_nlu_corpus draft-coverage-candidates-v7 \
  /tmp/coverage-candidates.v7.new.json
python -m scripts.compile_structured_nlu_corpus draft-coverage-schema-v7 \
  /tmp/ai-coverage-candidate-v7.new.schema.json
python -m scripts.compile_structured_nlu_corpus draft-coverage-review-packet-v7 \
  /tmp/coverage-review-packet.v7.new.md

# V1~V6 누적 뒤 남은 action-field-present 28개용 일곱 번째 후보 묶음을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-schema-v7 \
  evals/structured_nlu/ai_coverage_candidate_v7.schema.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-candidates-v7 \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v1.json \
  evals/structured_nlu/drafts/coverage-candidates.v2.json \
  evals/structured_nlu/drafts/coverage-candidates.v3.json \
  evals/structured_nlu/drafts/coverage-candidates.v4.json \
  evals/structured_nlu/drafts/coverage-candidates.v5.json \
  evals/structured_nlu/drafts/coverage-candidates.v6.json \
  evals/structured_nlu/drafts/coverage-candidates.v7.json
python -m scripts.compile_structured_nlu_corpus check-draft-coverage-review-packet-v7 \
  evals/structured_nlu/drafts/coverage-review-packet.v7.md
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-v8 \
  evals/structured_nlu/manifests/ai-origin-policy.v8.json
python -m scripts.compile_structured_nlu_corpus check-ai-origin-policy-schema-v8 \
  evals/structured_nlu/ai_origin_policy.schema.v8.json
```

실제 corpus는 하나의 거대한 JSON을 직접 편집하지 않는다. 같은 의미 원본에서
파생된 문장 묶음을 `AuthoringGroup` 파일 하나로 관리하고, 그룹이
`conversation_group_id`와 `scenario_key`를 한 번만 소유한다. split은 그룹 파일에
적지 않고 별도의 `split-assignments.v1.json` 원장만 소유한다. compiler는 원장에
없는 그룹과 실제 그룹이 없는 원장 항목을 모두 거부한다. 같은 원본의 일부 문장만
다른 split에 넣거나 그룹 파일에서 배정을 몰래 덮어쓰는 경로를 구조적으로 막기
위해서다.

compiler는 작성 파일을 `(scenario_key, conversation_group_id, case.id)` 순서로
정렬해 현재 `GoldDataset` V2 형식으로 만든다. 파일 탐색 순서나 운영체제가 달라도
같은 입력에서 같은 결과와 지문을 얻기 위한 규칙이다. 컴파일된 JSON은 모델
평가 입력용 산출물이며 작성 원본이 아니다. `authoring_group.schema.json`과
`split_assignment.schema.json`은 편집기가 필수 키·타입·허용값 오류를 작성 중에
알려 주는 파일이다. 두 파일 모두 수동으로 고치지 않고 코드 계약에서 생성한다.
편집기 Schema는 1차 형식 검사이고,
시나리오별 상태·행동·필드의 교차 관계는 compiler가 라이브 계약으로 최종 검사한다.

`authoring_schema_version: 2`는 split을 제거한 그룹 원본 형식이고,
`split_assignment_schema_version: 1`은 별도 split 원장 형식의 첫 버전이다.
`dataset_version: 2`와 공식 프로필 V3는 컴파일된 평가 corpus와 채점 계약의
버전이므로 서로 다른 대상을 관리한다. 이 숫자들은 같을 필요가 없다.

```bash
# 현재 라이브 계약에서 작성해야 할 항목을 다시 생성한다.
python -m scripts.compile_structured_nlu_corpus obligations \
  evals/structured_nlu/manifests/coverage-obligations.v3.json

# 커밋된 의무 목록이 현재 라이브 계약과 같은지 검사한다.
python -m scripts.compile_structured_nlu_corpus check-obligations \
  evals/structured_nlu/manifests/coverage-obligations.v3.json

python -m scripts.compile_structured_nlu_corpus coverage-progress \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/manifests/development-coverage-progress.v1.json
python -m scripts.compile_structured_nlu_corpus check-coverage-progress \
  evals/structured_nlu/data/source \
  evals/structured_nlu/data/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/manifests/development-coverage-progress.v1.json

# 편집기용 작성 원본 JSON Schema를 코드 계약에서 다시 생성한다.
python -m scripts.compile_structured_nlu_corpus schema \
  evals/structured_nlu/authoring_group.schema.json

# 커밋된 작성 원본 JSON Schema가 코드 계약과 같은지 검사한다.
python -m scripts.compile_structured_nlu_corpus check-schema \
  evals/structured_nlu/authoring_group.schema.json

# split 원장 JSON Schema를 생성하고 커밋된 파일과 대조한다.
python -m scripts.compile_structured_nlu_corpus split-schema \
  evals/structured_nlu/split_assignment.schema.json
python -m scripts.compile_structured_nlu_corpus check-split-schema \
  evals/structured_nlu/split_assignment.schema.json

# 검수 원장 JSON Schema를 생성하고 커밋된 파일과 대조한다.
python -m scripts.compile_structured_nlu_corpus review-schema \
  evals/structured_nlu/review_ledger.schema.json
python -m scripts.compile_structured_nlu_corpus check-review-schema \
  evals/structured_nlu/review_ledger.schema.json

# 대조군 manifest JSON Schema를 생성하고 커밋된 파일과 대조한다.
python -m scripts.compile_structured_nlu_corpus contrast-schema \
  evals/structured_nlu/contrast_groups.schema.json
python -m scripts.compile_structured_nlu_corpus check-contrast-schema \
  evals/structured_nlu/contrast_groups.schema.json

# freeze record JSON Schema를 생성하고 커밋된 파일과 대조한다.
python -m scripts.freeze_structured_nlu_benchmark schema \
  evals/structured_nlu/freeze_record.schema.json
python -m scripts.freeze_structured_nlu_benchmark check-schema \
  evals/structured_nlu/freeze_record.schema.json

# 그룹별 작성 원본을 단일 V2 corpus로 컴파일한다.
python -m scripts.compile_structured_nlu_corpus compile \
  evals/structured_nlu/data/source \
  evals/structured_nlu/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/compiled/gold-dataset.v2.json

# 커밋된 corpus가 작성 원본에서 다시 생성한 결과와 같은지 검사한다.
python -m scripts.compile_structured_nlu_corpus check \
  evals/structured_nlu/data/source \
  evals/structured_nlu/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/compiled/gold-dataset.v2.json

# 실제 corpus가 생긴 뒤 별도 명령으로 validation·test의 최종 검수 원장을 대조한다.
python -m scripts.compile_structured_nlu_corpus check-review \
  evals/structured_nlu/data/source \
  evals/structured_nlu/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/compiled/gold-dataset.v2.json \
  evals/structured_nlu/guidelines/annotation-guideline.v1.md \
  evals/structured_nlu/manifests/review-ledger.v1.json

# 실제 corpus가 생긴 뒤 validation·test의 대조 역할 exact-set을 검사한다.
python -m scripts.compile_structured_nlu_corpus check-contrast \
  evals/structured_nlu/data/source \
  evals/structured_nlu/manifests/split-assignments.v1.json \
  evals/structured_nlu/data/compiled/gold-dataset.v2.json \
  evals/structured_nlu/manifests/contrast-groups.v1.json

# 실제 artifact를 모두 커밋한 뒤 그 입력 커밋으로 첫 freeze record를 만든다.
# 모든 artifact 경로는 repo root 기준 상대경로이며 output은 기존 파일을 덮어쓰지 않는다.
python -m scripts.freeze_structured_nlu_benchmark create \
  --repo-root . \
  --freeze-id structured-nlu-corpus \
  --freeze-revision 1 \
  --input-git-revision <full-input-commit-sha> \
  --group-source-root evals/structured_nlu/data/source \
  --split-assignment-path evals/structured_nlu/manifests/split-assignments.v1.json \
  --compiled-corpus-path evals/structured_nlu/data/compiled/gold-dataset.v2.json \
  --annotation-guideline-path evals/structured_nlu/guidelines/annotation-guideline.v1.md \
  --review-ledger-path evals/structured_nlu/manifests/review-ledger.v1.json \
  --contrast-manifest-path evals/structured_nlu/manifests/contrast-groups.v1.json \
  --obligation-manifest-path evals/structured_nlu/manifests/coverage-obligations.v3.json \
  --ai-origin-policy-path evals/structured_nlu/manifests/ai-origin-policy.v1.json \
  --output evals/structured_nlu/freezes/structured-nlu-corpus.r1.json

# record 파일을 다음 커밋에 추가한 뒤, 명시한 record와 현재 Git blob을 다시 검증한다.
# revision 2 이상은 --previous-record를 반복해 revision 1부터의 모든 이전 파일을 순서대로 넘긴다.
python -m scripts.freeze_structured_nlu_benchmark verify \
  --repo-root . \
  --record evals/structured_nlu/freezes/structured-nlu-corpus.r1.json
```

역사 기준인 `coverage-obligations.v2.json`은 865개 의무와 상태-행동 352개를
그대로 보존한다. 현재 `coverage-obligations.v3.json`에는 의미상 불가능했던 업무
greeting→change 조합 9개를 제거한 상태-행동 343개와 시나리오별 태그, 이전 필드
문맥, 대안시간 관계, contrast 역할을 합쳐 총 1,562개의 계약 의무가 들어 있다.
이 파일은 실제 corpus가 의무를 얼마나 채웠는지
보여 주는 진척 보고서가 아니라, 무엇을 작성해야 하는지 나열한 inventory다.
전체 숫자만 남기지 않고 16개 차원별 개수와 16개 구조화 NLU 시나리오별 의무
개수도 같은 파일에 기록한다. 라이브 계약이 바뀌어 숫자가 달라지면
`check-obligations`와 회귀 테스트가 커밋된 목록의 불일치를 실패시킨다.
여러 차원을 한 케이스가 함께 충족할 수 있으므로 1,562개가 곧 필요한 문장 수라는
뜻은 아니다. validation과 test는 각각 343개 상태-행동 의무를 담아야 하므로
각 split에는 최소 343개 case가 필요하다. 이는 사용자 문장 문자열이 모두 서로 달라야 한다는
뜻이 아니라, 각 case가 하나의 시나리오·상태·행동 조합만 담당하기 때문에 생기는
구조적 하한이다.

V3 contrast는 이 구조화 NLU 평가기가 직접 예측하지 않는 시나리오 라우팅을
대신 평가한다고 주장하지 않는다. 동일 시나리오 안에서 비교할 역할과 공유해야 할
상태·현재 필드·서버 제시 후보를 정책으로 고정하고, manifest가 각 case 전체의
지문을 가리키도록 한다. 대조 묶음 전체도 별도 지문을 계산해 검수자 역할 ID·시각·
근거와 함께 승인 레코드에 묶는다. 케이스·역할·혼동 축을 바꾸면 기존 레코드를
재사용할 수 없다.
문장 의미가 실제 혼동 축에 맞는지는 이 사람 검수 기록으로 명시하며 임의의 문자열
유사도 임계값으로 판정하지 않는다. 역할 ID는 운영용 가명 형식만 검사하므로 실제
신원이나 다중 독립 검토, 실제 사람이 다시 읽고 승인했다는 사실을 암호학적으로
증명하지 않는다.

난이도 태그 중 수정·확인·취소·종료처럼 행동 계약으로 판정할 수 있는 항목은
행동 이름의 `change_`·`confirm_` 접두사로 추측하지 않는다. 현재 35개 라이브
행동마다 의미 태그를 정확히 한 번 선언하고, 데이터 태그 검사·V3 적용 범위·
action-field 의무가 같은 선언을 사용한다. 새 행동 선언이 빠지거나 삭제된 행동이
남으면 계약 초기화와 회귀 테스트가 실패한다.

V2 manifest는 정적 감사 이력으로 byte 지문을 고정해 보존한다. V2 실행 코드는
당시 Git 리비전이 재생 경계이며, 현재 V3 코드가 과거 V2 지문을 새 알고리즘으로
재계산한다고 주장하지 않는다.

`accepted_values`는 비선택형 문자열에서 모델 출력으로 허용할 정확한 정규화
결과를 기록한다. enum처럼 선택지가 정해진 필드는 케이스당 하나의 canonical
value만 허용한다. 한 문장에 서로 다른 선택지 여러 개를 넣어 여러 문제를 시험한
것처럼 coverage를 부풀릴 수 없게 하기 위해서다.

## 데이터 분할

- `development`: 프롬프트와 출력 계약을 개발할 때 사용한다.
- `validation`: 후보 설정과 재시도 정책을 선택할 때 사용한다.
- `test`: 최종 모델 선택에 한 번 사용한다. 결과를 확인한 뒤 프롬프트를 고치면
  새 데이터 버전으로 다시 분리한다.

같은 문장을 조금만 바꾼 사례나 동일한 대화 템플릿이 서로 다른 분할에 들어가면
모델이 사실상 본 문제를 다시 푸는 결과가 된다. 따라서 유사 문장과 같은 원본
대화에서 파생된 케이스는 `conversation_group_id`로 묶는다. 그룹의 split은 모델
결과를 보기 전에 별도 원장에 기록하고 Git 이력으로 고정한다. compiler는 그룹
파일이 split을 직접 소유하는 것을 거부하고, 원장과 실제 작성 그룹의 ID 집합이
정확히 같아야만 corpus를 만든다.

split 원장에는 내용에서 계산한 별도 SHA-256 식별값이 있다. 공식 test slice를
준비할 때 이 값을 기록하고 최종 채점 직전 다시 대조한다. 배정을 바꾸면 새 값과
새 corpus가 만들어지므로 이전 실행과 같은 조건으로 기록할 수 없다. 다만 이 값은
전자서명이 아니므로, 실제 후보 실행 전에는 원장을 먼저 커밋하고 이후 변경은
데이터 버전 변경과 PR 검토를 통해 관리한다.

그룹 ID는 사람이 지정하므로 비슷한 문장끼리 같은 그룹에 배정하는 검수는 여전히
필요하다. 이와 별개로 compiler는 시나리오, 상태, 현재 필드, 서버 제시 후보,
사용자 발화가 유니코드 NFC 정규화 뒤 완전히 같은 모델 입력이면 split이나 그룹
ID가 달라도 corpus 전체에서 결정론적으로 거부한다. 동일 입력의 반복 안정성은
case 복제가 아니라 후속 runner의 반복 실행 축으로 측정한다. 유사도 임계값으로
문장을 임의 판정하지는 않는다.

공식 결과 후보 관문은 test만 떼어 낸 파일을 받지 않는다. 세 분할을 모두 담은
하나의 corpus와 그 전체 지문을 요구하고, 채점 직전에 corpus에서 test slice를
다시 추출한다. 따라서 공식 입력을 test-only 파일로 축소해 누수 검사를 빈 비교로
만드는 우회를 차단한다.

`single_field`, `multi_field`, `correction`, `confirmation`, `cancellation`,
`closing`, `safety`처럼 정답 계약에서 계산할 수 있는 태그는 조건과 태그를
양방향으로 검사한다. 예를 들어 정답 필드가 하나라면 반드시 `single_field`가
있어야 한다. `ambiguous`, `colloquial`, `hard_negative`처럼 문맥 판단이 필요한
태그는 사람이 검수한다.

모든 문장은 실제 사용자 기록을 복사하지 않고 프로젝트 요구사항에 맞춰 직접
작성한다. 개인정보, 실제 주문번호, 실제 학생·고객 이름은 넣지 않는다.

## 수치 지표

### 계약 안정성

- **첫 시도 계약 성공률**: 재시도 없이 JSON 파싱과 도메인 검증을 통과한 비율
- **최종 계약 성공률**: 최대 2회 시도 안에 계약을 통과한 비율
- **재시도율**: 첫 출력 실패로 두 번째 호출이 필요했던 비율
- **완전 실패율**: 두 번 모두 실패해 서비스 오류가 되는 비율

### 의미 정확도

- **사례 전체 정확 일치율**: 출력 계약을 통과하고 intent·user_action·change_field·
  모든 업무 필드가 검수된 정답과 동시에 일치한 사례의 비율. 계약 실패는 오답으로
  센다. 이 지표는 16개 상세 그래프의 구조화 추출에만 적용한다.
- **intent 정확도**: 정답 업무 코드와 정확히 일치한 비율
- **user_action 정확도와 macro F1**: 행동 종류별 성능을 동일 비중으로 계산
- **change_field 정확도**: 수정 발화에서 바꿀 필드를 정확히 찾은 비율
- **필드 존재 slot-micro precision·recall·F1**: 모든 필드 판정을 합쳐 값이 있는
  필드와 null 필드를 구분하는 성능
- **필드 값 정확 일치율**: 값이 있어야 하는 필드가 허용 정답 중 하나와 일치한 비율
- **사실 생성률**: 정답은 null인데 모델이 값을 만들어낸 필드의 비율
- **필드 누락률**: 정답에는 값이 있는데 모델이 null을 반환한 필드의 비율

필드 존재와 값 관련 지표는 최종 출력이 실제 시나리오 계약을 통과한 케이스만
계산한다. JSON 파싱 실패나 허용되지 않은 필드·선택값처럼 구조화 출력 자체가
유효하지 않은 케이스는 계약 성공률과 완전 실패율에 반영한다. 계약 실패를 모든
필드가 null인 정상 출력으로 간주하면 누락률과 사실 생성률의 의미가 왜곡되기
때문이다.

`score_prediction_slices`는 전체 집계와 같은 계약 검사로 시나리오별·난이도
태그별 점수를 계산한다. `compare_test_predictions_by_slice`는 동일한 test 사례에서
두 예측을 짝지어 각 묶음의 전체 정확 일치율과 차이를 계산한다. 각 결과의
`counts.cases` 또는 `cases`가 분모다. 한 사례에 태그가 여러 개 붙을 수 있으므로
태그별 사례 수를 합산하지 않는다. 특정 묶음에 사례가 1건뿐이면 그 비율을
일반화된 성능으로 해석하지 않는다. 두 함수는 저수준 집계기이며, 공식 결과를
발행할 때 필요한 동결 레코드와 검수 관문을 대신하지 않는다.

### 후속 실행기에서 측정할 성능

- 모델 최초 로드 시간
- 워밍업 이후 요청 지연시간 p50과 p95
- 초당 생성 토큰 수
- 입력·출력 토큰 수
- 측정 가능한 장치의 최대 메모리 사용량

`p50`은 요청 절반이 그 시간 안에 끝났다는 뜻이고, `p95`는 100번 중 느린 쪽
5번을 제외한 대부분의 요청이 그 시간 안에 끝났다는 뜻이다. 단 한 번의 빠른
결과 대신 실제 사용자가 겪을 수 있는 느린 구간까지 확인하기 위해 둘 다 기록한다.

## 비교 조건

실제 정확도 비교 실행기를 구현할 때 다음 조건을 모든 모델에 동일하게 적용한다.

- Python, PyTorch, Transformers 버전 고정
- 동일한 장치와 dtype 사용
- 각 모델의 공식 chat template 사용
- `do_sample=False`로 확률 표본 추출 비활성화
- 동일한 최대 출력 토큰과 재시도 횟수 사용
- 모델명뿐 아니라 Hugging Face 커밋 SHA 고정
- 동일한 데이터 버전과 동일한 케이스 순서 사용
- 양자화 모델과 원본 정밀도 모델을 한 표에서 직접 순위 비교하지 않음

후속 실행기는 Git 커밋, 데이터 버전, 모델 리비전, 프롬프트 버전, 라이브러리
버전, 장치 정보와 실행 시각을 manifest에 함께 저장해야 한다.

## 마음콜 프로젝트 내부 공식 결과 조건

다음 조건을 모두 만족한 `test` 실행만 마음콜 프로젝트 내부 공식 벤치마크
결과라고 부른다.

1. validation과 test가 각각 고정 V3 프로필의 상태-행동·행동-필드·현재 문맥·
   예약 대안시간 관계·시나리오별 난이도 태그 coverage와 contrast 역할 검사를 통과한다.
2. `test` 분할만 사용하고 모든 케이스가 `adjudicated` 상태이다.
3. 세 분할을 모두 담은 단일 corpus와 대화 그룹 배정, corpus 지문을 보존한다.
4. 데이터 버전, 모델 리비전, 프롬프트 버전, 런타임(실행 환경)과 Git 리비전을
   고정한다.
5. 실행 manifest(실행 조건 기록 파일)와 원시 예측 결과를 보존한다.

`coverage`는 점수가 높다는 뜻이 아니다. 시험에 포함해야 할 범위가 빠지지
않았는지 보는 검사다. 현재 V3 프로필은 각 coverage 요소가 최소 한 번 등장하는
범주형 완전성만 강제한다. 케이스 개수가 통계적으로 충분하다는 뜻은 아니며,
실제 파일럿 결과의 실패 분포를 근거로 다음 프로필에서 표본 수를 확장한다.

## 비교 후보

첫 내부 공식 비교는 다음 역할을 가진 후보군을 검토 대상으로 시작한다. 실제
실행 전 각 모델의 리비전, 라이선스, 로딩 방식과 현재 서버 호환성을 확인해
manifest에 고정한다. 이 관문을 통과하기 전에는 실행 승인된 후보 또는 비교
완료로 간주하지 않는다.

| 후보 | 비교 역할 |
|---|---|
| `kakaocorp/kanana-1.5-2.1b-instruct-2505` | 현재 서비스 기준선 |
| `kakaocorp/kanana-2-1.3b-instruct` | 더 작은 최신 Kanana 후보 |
| `kakaocorp/kanana-2-3b-instruct` | 최신 Kanana 품질 후보 |
| `LGAI-EXAONE/EXAONE-4.0-1.2B` | 기존 속도 기준선 |
| `naver-hyperclovax/HyperCLOVAX-SEED-Text-Instruct-1.5B` | 한국어 특화 비교군 |

Kanana 2 1.3B의 공식 모델 카드는 저장소의 사용자 정의 모델 코드를 불러오는
`trust_remote_code`가 필요하다고 명시한다. 현재 서버는 원격 코드를 실행하지
않는 표준 `Transformers` 로딩 경계를 사용하므로, 별도의 보안 검토와 격리된
호환성 검증 없이는 이 후보를 실행 대상에 넣지 않는다. Kanana 2 1.3B와 3B는
Kanana Open License이고 기존 Kanana 1.5와 라이선스가 다르므로 후보별 사용 조건도
각각 검토한다.

## 선택 규칙

서로 다른 지표를 임의의 가중치로 더해 하나의 종합 점수를 만들지 않는다. 높은
속도가 사실 생성이나 상태 오판을 가리는 일을 막기 위해 다음 순서로 판단한다.

1. JSON과 도메인 계약을 안정적으로 통과하는가
2. `user_action`과 필드 존재 여부를 정확히 판단하는가
3. 필드 값을 정확히 추출하고 사실을 만들지 않는가
4. 16개 시나리오와 어려운 태그에서 성능 편차가 작은가
5. 앞 조건을 충족한 후보 중 지연시간과 메모리가 운영 범위에 맞는가

새 모델이 현재 Kanana보다 일부 지표만 높고 안전 관련 실패가 늘어나면 교체하지
않는다. 모델 교체는 전체 평균이 아니라 실패 사례와 서비스 영향까지 검토한 뒤
결정한다.
