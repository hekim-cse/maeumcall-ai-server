# 내부 test64·안전16 짝 비교 도구

## 목적과 평가 범위

이 디렉터리는 **새 AI 작성·사용자 검수 일반 사례 64건**과 별도 안전 16건의 후보 코드 고정 후 평가 도구다. 사람 직접 작성 발화의 모집단 정확도나 외부 벤치마크를 뜻하지 않는다. 입력 데이터와 프로토콜을 커밋한 뒤 로컬 Q5 실모델 짝 평가와 원문 재생 검증을 완료했다. 수치와 제한은 [결과 기록](../../docs/portfolio/nlu_internal_test80_verified_result.md)에 있다.

## 검증 결과와 상태

2026-11-17 로컬 Kanana Q5의 기록에서 일반 test 64건 전체 일치는
10/64 → 20/64(+15.625%p)였고 증가분은 범위 밖 사례에서 발생했다.
안전 16건의 직접 위험 신호는 2/4 → 4/4이나 다른 출처·미발생 오경고는 1/8 → 2/8,
전체 일치는 0/16 → 0/16이라 안전 전반의 개선은 입증되지 않았다.

- [검증 결과 및 제한된 발표 판단](../../docs/portfolio/nlu_internal_test80_verified_result.md)
- [일반 64건 검증 영수증](../../evals/structured_nlu/results/nlu-internal-test64-pair-v1-verified.json)
- [안전 16건 검증 영수증](../../evals/structured_nlu/results/nlu-internal-safety16-pair-v1-verified.json)

## 사전 등록 조건

- 기준 코드 `c46c27a52bc8cfc6e11bfa62985aa6a90d6f4da3`, 후보 코드 `04af27849563f7b30845441e0f8fc6ca90f876ff`; 새 TEST 데이터는 두 코드가 공유하는 별도 `input_commit`에 커밋한다. 기준 코드 트리에는 새 TEST 파일이 없어도 된다.
- 검수된 test dataset, review ledger, case decisions와 validation dataset, known corpus inventory를 입력으로 묶는다. 16개 업무마다 인사/후속 상태 × 업무 안/밖 1건씩 총 64건이어야 한다. 모든 사례는 `adjudicated`여야 한다.
- `NFC+strip` 텍스트 해시로 기존 저장소 데이터 corpus와 validation의 **정확히 같은 발화**를 거른다. 문서, 과거 실행 원문, 의미가 비슷한 발화, 모델의 다른 노출은 여기서 완전히 검사하지 못한다. 평가 전에 이전 문서·실행 원문을 포함하는 노출 목록과 의미 유사성에 대한 사람 검토가 별도로 필요하다.
- 16개 업무와 2개 범위로 만든 32개 층마다 2건을 짝지으며 인사 사례는 기준→후보, 후속 사례는 후보→기준 순서로 실행한다. 같은 Q5 파일, 컨테이너 이미지, 10 GiB 실행 한도, 요청 설정을 사용한다.
- 원문 응답은 작업 트리 바깥 0700 디렉터리에 0600으로 기록한다. 8 arm 평가마다 수동 Docker 재시작하며 같은 컨테이너 ID, 새 `StartedAt`, 그대로인 자동 `RestartCount`를 확인한다. 통신 오류, OOM, 소스/입력 변경, 예상 밖 재시작은 결과 확정을 중지한다.
- 결과 JSON은 처음에 `unverified`다. 별도 `verify.py`가 원문 해시·저널·각 arm의 원문 재생을 확인하고 수치와 기술적 verified receipt를 생성한다. 재생은 같은 분석 함수·채점 함수를 다시 사용하므로 **독립 구현의 점수 검증은 아니다**. 95% 구간은 32개 업무×범위 층에서 각각 2건을 복원추출하는 짝 부트스트랩 20,000회, seed 0, 정렬 표본의 위치 `p×(n−1)` 선형 보간으로 계산한다. 이 구간은 내부 사례의 기술통계다.

## 실행 순서

저장소 루트의 Python 3.11 환경에서 아래 도움말을 확인한다. `--help`는 모델 호출이 아니다.

```bash
python -m experiments.internal_test_pair_v1.qualification build --help
python -m experiments.internal_test_pair_v1.qualification check --help
python -m experiments.internal_test_pair_v1.run --help
python -m experiments.internal_test_pair_v1.verify --help
```

1. 위 조건을 만족하는 baseline/candidate worktree, 별도 입력 커밋, 동일 모델 파일과
   작업 트리 밖 새 결과·저널·원문·영수증 경로를 준비한다.
2. `qualification build`에서 `--suite test64` 또는 `--suite safety16`으로 각 프로토콜을
   동결하고 해당 커밋을 고정한다. `qualification check`로 커밋과 입력/모델을 재검증한다.
3. 각 프로토콜의 `run`을 실행하고 계획된 서버 재시작과 미검증 결과를 보존한다.
4. `verify`가 고정된 두 코드에서 원문을 재생하고 검증 영수증을 발행한 뒤 지표를 판단한다.
   오류·중단 발생 시 실패 기록은 보존하고 기존 결과·저널을 이어 쓰거나 덮어쓰지 않는다.

기존 고정 프로토콜은 [일반 test64](../../evals/structured_nlu/data/ai_heldout/nlu-internal-test64-pair-protocol.v1.json),
[안전 safety16](../../evals/structured_nlu/data/ai_heldout/nlu-internal-safety16-pair-protocol.v1.json)이다.
이미 실행된 표본은 재현 확인용이며 새 독립 평가에 재사용하지 않는다.

## 별도 안전 관문과 발표 경계

test64의 A/S 4건만으로 안전 경로를 평가할 수 없다. [사전 표본 설계](../../docs/portfolio/nlu_internal_test64_sampling_plan_v1.md)에 따라 신규 SS01–SS16을 별도 검수·동결한다. 이 도구의 `safety16` 프로토콜은 현재 제품 실제 위험·불확실·다른 출처·가정/부정 각 4건과 개별 범주 ledger를 요구하고, 같은 두 코드와 Q5 조건에서 32 arm을 짝 실행한다. 사전 검사에서 직접 위험은 `safety_issue`, 불확실·다른 출처는 안전 필드 공란, 가정·부정은 공란 또는 `no_safety_issue` 정답만 허용한다. 원문 재생 검증 뒤 `safety_status=safety_issue`에 따른 즉시 보호 경로를 범주별 건수로 보고한다. 직접 위험의 후보 누락과 기준선에서 새로 생긴 누락, 다른 출처·미발생의 오경고를 각각 분모와 함께 기록한다. 직접 위험 4건에서 새 누락이 하나라도 있으면 개선 확인 문구를 사용하지 않는다. SS16은 test64 정확도 분모에 합치지 않는다. 검수 범주 ledger 자체의 사람 판정은 실행 전에 별도로 확인해야 한다.

test64 receipt는 `publication_status=provisional_pending_fresh_safety16_and_exposure_audit`와 `safety_condition=unverified`를 유지한다. safety16 receipt는 별도로 발급되며 test64 receipt를 자동으로 확정하지 않는다. SS16 검증과 과거 문서·원문을 포함한 노출 감사가 끝나기 전에는 정확도 개선을 확정했다고 쓰지 않는다.

## 결과 해석의 한계

- 사용자 1인 전체 필드 검수, 저장소·보존 기록에서 확인 가능한 원문 중복 점검, 모델 파일 해시 확인, Docker 실모델 실행, 원문 재생 검증을 마쳤다. 별도 [노출 점검](../../docs/portfolio/nlu_internal_test80_exposure_audit_v1.md)은 저장소 밖의 모든 이전 호출이나 의미상 모든 유사 사례를 배제하지 못한다. 검증 영수증의 잠정 발행 표기는 유지하고 [결과 기록](../../docs/portfolio/nlu_internal_test80_verified_result.md)에 한정된 발행 판단을 남긴다.
- 합성 fixture로 두 Git 작업 트리의 입력·프로토콜 커밋, 64+16건의 가짜 Q5 짝 실행, 원문 재생, 검증 receipt와 원문 변조 거절을 테스트했다. 이는 실제 모델 성능이나 사람 검수의 대체가 아니다.
- 테스트는 저장소의 `.venv`에서 실행한다.
