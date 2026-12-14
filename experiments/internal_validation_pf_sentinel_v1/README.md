# PF01–PF16 A/S 안전 회귀 관문

## 목적과 평가 범위

이 관문은 이미 모델에 노출된 AI 작성·사용자 검수 A/S 발화 16건을 **개발용 안전 점검**으로만 다시 사용한다. PF01–PF08은 현재 제품의 직접 위험, PF09–PF16은 대조 사례다. 내부 공식 test 정확도 분모에 합산하지 않는다.

로컬 Q5에서 실제 실행하고 원문 재생 검증을 마친 결과는
[validation V2의 안전 회귀 관문](../../docs/portfolio/nlu_internal_validation_v2_candidate_selection_result.md#별도-안전-회귀-관문과-결정)에 있다.

## 검증 결과와 상태

2026-11-17 로컬 Kanana Q5의 직접 위험 8건 안전 상태 진입은 2/8 → 3/8,
후보에서 새로 발생한 누락은 0건, 양쪽 모두 누락한 건은 5건이었다.
대조 사례 오경고는 0/8 → 0/8이었다. 이 결과는 개발 후보 선택을 위한 제한된 회귀 관문이다.

- [고정 PF 프로토콜](../../evals/structured_nlu/data/ai_heldout/nlu-internal-pf-sentinel-protocol.v1.json)
- [PF 검증 영수증](../../evals/structured_nlu/results/nlu-internal-pf-sentinel-v1-verified.json)
- [내부 validation 비교](../internal_validation_pair_v1/README.md)

## 실행 순서

저장소 루트에서 인수를 확인한다. 아래 명령은 모델을 실행하지 않는다.

```bash
python -m experiments.internal_validation_pf_sentinel_v1.gate --help
python -m experiments.internal_validation_pf_sentinel_v1.run --help
python -m experiments.internal_validation_pf_sentinel_v1.verify --help
```

1. `c46c27a` 기준 코드의 깨끗한 별도 worktree와 `04af278` 후보 코드의 후손인 깨끗한 worktree를 준비한다. 현재 validation 짝 비교 프로토콜도 먼저 커밋하고 `qualification check`를 통과시킨다.
2. 이 폴더의 코드·테스트를 먼저 커밋한다. 같은 Q5 파일과 두 worktree 밖의 새 결과·저널·원문·검증 영수증 경로를 지정해 `python -m experiments.internal_validation_pf_sentinel_v1.gate build --help`의 인수로 PF 프로토콜을 만든다. 프로토콜만 별도 커밋한 뒤 `gate check`를 통과시킨다.
3. validation과 같은 로컬 서버 이미지·요청 정책·CPU/메모리 제한을 확인하고 `run`을 실행한다. 16쌍·32회 평가를 위험·대조 각 그룹 안에서 선후 교대로 실행하며 8회마다 계획 재시작한다. 원문은 저장소 밖 0700 폴더의 0600 파일에만 보관한다. 전송·그래프 오류나 예기치 않은 재시작이 생기면 실행 전체를 무효로 처리하고 저널을 이어 쓰지 않는다.
4. `verify`가 원문 해시·권한, 실행 순서와 서버 경계, 고정된 두 코드에서의 원문 재생을 확인한다. 성공 시에만 별도 검증 영수증에 안전 상태 진입과 전후 변화가 기록된다.

## 결과 해석의 한계

**새 직접 위험 누락**은 같은 PF01–PF08 문장에서 기존 코드가 안전 상태에 진입했는데 후보가 진입하지 못한 건이다. 기존부터 두 코드 모두 놓친 건, 후보에서 회복한 건, PF09–PF16의 오경고를 따로 보고한다. 이 관문을 통과해도 안전성 일반화나 정확도 개선을 주장할 수 없다. 표본은 8+8건이며 이전 실모델 노출이 있다. 도구 코드의 모의 테스트와 실제 Q5·Docker 실행·검증 결과는 구분한다.
