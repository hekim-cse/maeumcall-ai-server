# 부정 단서 Oracle 분류 단독 진단

2026-12-13 (KST) | 동일 Kanana Q5 | 운영 미적용

#189 계층 방식의 정답 C 선택 1/20, 후속 종류/관계 비교 공통 좌표 없음 및 NG14 실제 관찰 상태 오제거를 확인했다. 선행 구간 선택을 제거해야 모델의 의미 판별 한계를 직접 비교할 수 있다. `nlu_safety_negation_scope_oracle_review.md` 사용자 채택 OH23 음성(원문·이전 E8/C16 후보 일치, 기존 양성 C 20개와 좌표 겹침 없음; 22개 기존 유효 모델 정확 좌표 선택 전례), 기존 NG 양성 20개와 검수 사건 핵심 E 유지. 22사건/18발화/9대조쌍, 43 고정 후보 인스턴스. 역사 4좌표는 참조 E/C 라벨 미검수로 제외. 서로 다른 사건의 동일 단서 좌표는 의도적 수식 대조이며 독립 표본이 아니다.

- 원문, 대상 사건 anchor, 검수된 E, 양성/음성 섞인 고정 C 좌표 전체를 각 arm에 제공. Kind/relation/presence, review ID와 선정 이유, 이전 모델 출력은 제공하지 않는다. 동일 opaque O-ID 및 후보 순서: source-only 해시 순위(고정 seed, item/문장/시작/끝 좌표), 입력 순위 어디에도 라벨을 넣지 않는다. 네 arm 모두 전부 같은 후보를 평가하고 이전 예측에 의해 건너뛰지 않는다.
- Presence: `cue/not_cue`. Kind: 기존 네 종류 + `not_cue`. Relation: 기존 세 관계 + `not_cue`. Joint: 존재+종류+관계 동시 분류; `not_cue`면 kind/relation null, `cue`면 모두 유효 enum이어야 함. 같은 후보의 exact ID set required. 빈 값·중복·누락·추가·불일치·알 수 없는 enum 거부. 독립 세 head의 strict 연결은 존재가 cue이며 종류/관계 유효하면 긍정 triple, 존재 및 두 head가 모두 not_cue일 때만 음성 triple; 다른 조합은 불일치 오류로 채점 실패(자동 수정 없음). 다른 사건 단서를 not_cue로 바꾸지 않는다.
- 22×4=88 calls, item index 순환 arm 순서. 사전 고정 fixture와 review/source/기존 결과·실행/요청 해시, 동일 고정 모델/이미지·요청 정책, 로컬 v3 fixed evidence session 사용. strict warmup, 실제 preflight 및 요청 전후와 최종 runtime 검증, 재시도 없음, 동일 원시 바이트 재생. 불완전/미검증 결과를 점수화하지 않는다. 실제 실행은 한 컨테이너, 단일 호출(두 head 병렬 수행 실측 아님).
- 지표: 43개 존재/음성 오승인 P/R/F1, 각 head의 20개 양성 종류/관계 정확(존재 예측 무관) + 23개 음성, joint와 independent 합성의 strict triple 및 exact typed relation P/R/F1, 모든 후보 및 대조쌍 정답, 보류/오류·불일치 별도. 다른 사건 6개 오연결(모두 negation), 음성 전용 사건 NG06/10/12/14 및 NG14 지정 좌표별 오승인; 클래스 지지수(negation14/hypothetical3/uncertainty2/resolved1, applies14/other6/unresolved0), 지지수 0 분류율 미정의. 각 head HTTP 및 item별 independent 실제 HTTP 논리 합과 joint 비교, 단독 호출 합은 서비스 E2E가 아님.

Oracle은 검수된 사건 및 고정 혼합 후보 좌표를 의도적으로 제공하는 기노출 개발 진단이다. 후보 생성/선택 및 전체 서비스 안전 흐름·정확도·위험 누락률을 평가하지 않는다. 이전 #189 선택 의존 결과와 직접적인 정확도 개선율 계산은 하지 않는다. 새로운 음성 채택 외 학습·봉인 test 사용 없음; 모델/운영 서비스 수정 없음. 다음 후보 선택 또는 전용 학습 여부를 판단하기 위한 증거만 확보한다.
