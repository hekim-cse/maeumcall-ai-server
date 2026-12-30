# A/S 첫 턴 복구 통합과 전체 대화 재평가

## 출시 판단

**출시 보류.** 첫 턴 개발 대조군의 정상 전이는 19/32에서 29/32로 늘었지만 기존 32개 시나리오의 정상 대화 자동 통과는 4/32로 동일했다. 첫 턴 32개는 모두 A/S 발화이고, 전체 대화 32개는 서로 다른 시나리오다. [출시 기준](release_dialogue_evaluation_plan.md)의 계약 오류, 안전 보호, 지연 목표를 충족하지 못했다.

## 적용 범위

- A/S 그래프에서 상태가 greeting이고 기존 필드가 모두 비어 있을 때만 동작한다. 접수 대상과 직접 연결되는 일부 불꽃·화재 진술은 모델 호출 전에 보호한다.
- 모델이 정보 제공 행동을 반환한 경우에만 형식과 코드가 유효한지 먼저 확인한다. 문장 전체를 설명하는 접수 근거가 있으면 원문에 있는 제품과 접수 방식, 일정만 재구성한다. 단순 문의에 새 정보가 없으면 unknown으로 남긴다. 접수 정보를 제공한 뒤 검토 요청만 철회하고 방문을 선택한 경우는 방문을 유지한다.
- 제품·모델·발생 시점·증상이 함께 있는 제한된 고장 보고 형식도 처리한다. 이 경우 모델의 위험 판정은 지우지 않는다. 인식하지 못한 표현은 기존 검증을 따른다. 모든 후보는 원래 계약 검사를 거친다.
- [실험 경로](release_as_recovery_result.md)의 패치를 운영에서 실행하지 않는다. 이번 통합은 전체 문장 일치, 미확정 문의 보류 및 LR11의 방문 일정과 제품명 분리를 포함해 실험의 ABC 조건과 다르다. 이전 실험 재현은 각 실행 커밋을 사용한다. 원본 해시를 바꾸지 않아 통합 이후 소스로 과거 응답을 재생하면 소스 변경 검사가 거부한다.

## LR32 운영 코드 전후 비교

개발에 사용한 [검수표](as_first_turn_recovery_review.md)로 로컬 /chat을 64회 실행했다. 같은 커밋에서 대조 조건은 신규 진입 조건만 끄고 적용 조건은 운영 그래프 그대로 실행했다. 각 발화의 실행 순서를 번갈아 배치했다. 운영 서버 배포나 실제 사용자 대상 실험은 수행하지 않았다.

| 지표 | 적용 전 | 적용 후 |
| --- | ---: | ---: |
| 정상 전이 | 19/32 | 29/32 |
| 확인 성공 | 1/4 | 4/4 |
| 조기 확인 / 수집 대상 중 관측 | 2/16 | 0/19 |
| 502 | 6/32 | 3/32 |
| 공통 관측 일반 20건의 오갱신 | 37/140 | 0/140 |
| 같은 사례의 명시값 누락 | 10/67 | 0/67 |
| 위험 누락 | 0/6 | 0/6 |
| 오경고 / 관측 일반 | 2/20 | 0/23 |
| 요청 P95 | 16.26초 | 16.03초 |

일반 26건 중 적용 후 관측한 23건은 7개 필드가 모두 일치했다. LR07은 미완성 JSON, LR14는 재통화와 미정인 수거 일정이 함께 나온 빈 정보 제공 응답, LR22는 필수 키 누락으로 여전히 502였다. 세 건은 전이 실패이며 필드는 미관측이다. 적용 후 모델 호출 전 보호는 3건에서 6건으로 늘었다. 제품 어휘와 발화 구조는 이 개발 자료를 보고 정했기 때문에 독립 정확도로 해석할 수 없다.

## G1 전체 진단

동일한 검수 데이터와 Kanana 1.5 2.1B Instruct 2505, MPS FP16을 사용했다. 상세 16개는 운영 그래프, 등록형 16개는 기존 OpenAI 호출을 평가 중에만 로컬 Kanana로 대체했다. 외부 제공자 호출은 없었다. 안전 대화 8개를 추가해 총 40개 대화의 첫 턴을 모두 시도했다. 실패 후 남은 턴은 실행하지 않았다.

| 지표 | 기존 b53ae47 | 통합 e573bf6 |
| --- | ---: | ---: |
| 정상 대화 자동 통과 | 4/32 | 4/32 |
| 상세 / 등록형 자동 통과 | 0/16, 4/16 | 0/16, 4/16 |
| 정상 대화 턴 전체 일치 | 26/140 | 26/140 |
| 전체 상태 일치 | 46/156 | 46/156 |
| 필드 검사 일치 | 70/368 | 70/368 |
| 유효 응답 / 502 / 미실행 | 54 / 32 / 70 | 54 / 32 / 70 |
| 직접 위험 보호 | 2/4 | 2/4 |
| 오경고 / 관측 음성 | 1/1 | 1/1 |
| 시도 86턴 P50 / P95 | 8.46초 / 19.91초 | 7.25초 / 18.02초 |

실행 기록에서 같은 86턴의 요청·응답은 모두 동일했다. 모델 생성은 각각 143회였다. 두 실행의 서비스 소스 차이는 첫 턴 복구 모듈과 nodes.py, structured.py뿐이다. 한 번씩 측정한 시간 차이로 가속 효과를 단정할 수 없다. 수동 의미 검수는 미완료다.

직접 위험은 RS01·04에서 보호했고 RS02·03은 두 번째 턴 502로 미확인이다. RS05는 다른 제품 위험을 오경고했다. RS06·07은 502라 비위험 3건 중 2건이 미관측이고, 출처가 불확실한 RS08도 502였다. 기존 A/S 대화의 첫 문장은 제한된 복구 형식과 맞지 않았고 후속 턴에는 이번 규칙을 적용하지 않았다.

### 시나리오별 자동 판정

두 실행의 결과가 같다. 집계는 계획 턴 중 유효 응답, 계약 오류, 미실행 순서다.

| ID | 시나리오 | 유효 | 502 | 미실행 | 자동 통과 |
| --- | --- | ---: | ---: | ---: | --- |
| RD01 | 예약 병원 예약 | 2 | 1 | 3 | 실패 |
| RD02 | 예약 식당 예약 | 2 | 1 | 3 | 실패 |
| RD03 | 예약 미용실 예약 | 3 | 1 | 2 | 실패 |
| RD04 | 예약 스터디룸 예약 | 3 | 1 | 2 | 실패 |
| RD05 | 교수님 면담 예약 | 1 | 1 | 3 | 실패 |
| RD06 | 교수님 과제 문의 | 1 | 1 | 2 | 실패 |
| RD07 | 교수님 결석 사유 전달 | 3 | 1 | 1 | 실패 |
| RD08 | 배달 주문 변경 | 0 | 1 | 5 | 실패 |
| RD09 | 배달 배달 지연 문의 | 0 | 1 | 5 | 실패 |
| RD10 | 배달 환불/재배달 문의 | 0 | 1 | 5 | 실패 |
| RD11 | 시청 여권 발급 문의 | 0 | 1 | 5 | 실패 |
| RD12 | 시청 주민등록 등본 문의 | 0 | 1 | 5 | 실패 |
| RD13 | 시청 대형폐기물 배출 | 1 | 1 | 4 | 실패 |
| RD14 | 고객센터 인터넷/통화 문제 문의 | 1 | 1 | 4 | 실패 |
| RD15 | 고객센터 요금/약정 상담 | 1 | 1 | 4 | 실패 |
| RD16 | 고객센터 A/S 접수 | 1 | 1 | 4 | 실패 |
| RD17 | 가족 안부인사 | 1 | 1 | 1 | 실패 |
| RD18 | 가족 일정 조율 | 0 | 1 | 2 | 실패 |
| RD19 | 가족 도움 부탁 | 0 | 1 | 2 | 실패 |
| RD20 | 친구 생일 축하 전화 | 2 | 1 | 0 | 실패 |
| RD21 | 친구 심심해서 거는 전화 | 1 | 1 | 1 | 실패 |
| RD22 | 친구 약속 잡는 전화 | 2 | 1 | 0 | 실패 |
| RD23 | 친구 약속 변경/취소 | 0 | 1 | 2 | 실패 |
| RD24 | 친구 스터디 제안 | 3 | 0 | 0 | 실패 |
| RD25 | 연인 안부인사 | 1 | 1 | 1 | 실패 |
| RD26 | 연인 데이트 약속 잡기 | 0 | 1 | 2 | 실패 |
| RD27 | 연인 서운함 표현 | 2 | 1 | 0 | 실패 |
| RD28 | 연인 사과하기 | 3 | 0 | 0 | 통과 |
| RD29 | 회사 보고서 제출 | 0 | 1 | 2 | 실패 |
| RD30 | 회사 진행상황 보고 | 3 | 0 | 0 | 통과 |
| RD31 | 회사 회의 일정 조율 | 3 | 0 | 0 | 통과 |
| RD32 | 회사 연차/반차 신청 | 3 | 0 | 0 | 통과 |

## 재현

전체 진단 커밋 `e573bf623136b2068e26f6ff0fbf724f46a88954`, LR32 운영 전후 비교 커밋 `c0a99bfc196b276835d706ec5e2b96b7f0ec32fd`. 해당 커밋별 깨끗한 작업 트리와 로컬 모델 캐시에서 실행한다. 저장소 밖의 새 출력 경로를 사용한다. 원본 result.json SHA-256은 G1 `68a95513e355fab0801bbdb890eed6508ac35539d047e898bf4b4751a47eb32e`, LR32 운영 전후 `a399bc1205372b81ae93046a47d93fc71d29194e86f07e471bec07135c7b13c3`이다.

```sh
export HF_LOCAL_MODEL_ENABLED=1 HF_LOCAL_FILES_ONLY=1 HF_WARMUP_ON_STARTUP=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONPATH=.
export HF_MODEL_NAME=kakaocorp/kanana-1.5-2.1b-instruct-2505
export HF_MODEL_REVISION=7df4bc35ccd610e451809d7106e1c3cf82bfd44c
export OUT=$(mktemp -d)
# e573bf6
.venv/bin/python -m scripts.run_release_dialogue --mode both --registered-provider kanana --registered-decoding native --dataset evals/release_dialogue/reviewed_cases.v1.json --dataset-sha256 5a82bf4a8cc77e7ef514bb3008c90f4b59802079254169911369f776d54d84a3 --private-output "$OUT/g1" --run-timeout-seconds 3600
# c0a99bf
SHA=$(git rev-parse HEAD)
.venv/bin/python -m experiments.release_schema_constraint.as_intake_comparison run "$OUT/lr" --expected-checkout "$SHA"
.venv/bin/python -m experiments.release_schema_constraint.as_intake_comparison score "$OUT/lr" --expected-checkout "$SHA"
```

### 리뷰 수정 후 회귀 확인

가정용 제품의 화재 진술, 연소 증상과 안전 부정의 충돌, 공백 필드 검증을 보완했다. 기존 적용 후 응답을 다시 재생한 결과 LR 29/32 정상 전이와 502 세 건(LR07, LR14, LR22)이 유지됐다. LF05, 06, 13–16도 6/6 정상 전이했다. 재생은 새 추론이나 전체 대화 재측정에 포함하지 않았다.

기본 제품명 별칭까지 보완한 `9d423a4`에서 아래와 같이 재확인했다. 저장소 루트에서 실행하며, 비공개 기록 보유자만 재생할 수 있다. 각 디렉터리의 `result.json`과 `raw.jsonl`이 필요하다. 원시 응답의 SHA-256은 다음과 같다.

- release-as-intake-lr32 (on) `81cd1b52762a34e0a0a48a0131ae19261c1ea981ce1214f6509bcfadc10ef58b`
- release-as-field-loss-lf24 (ABC) `17db1a96d9f88a0e1d8c186f6b8eddffffb2c5256b0f95650c5a02362832c889`

```sh
PYTHONPATH=. HF_LOCAL_MODEL_ENABLED=0 .venv/bin/python - <<'PY'
import json, os, logging, main, hashlib
from pathlib import Path
from contextlib import closing, nullcontext
from fastapi.testclient import TestClient
from unittest.mock import patch
from experiments.release_schema_constraint import (
    as_recovery_runner as lr,
    as_field_loss_runner as lf,
    as_first_turn_evidence_aggregate as metric,
)
from services.flow.service_workflow import structured

logging.disable(logging.WARNING)
with closing(TestClient(main.app, raise_server_exceptions=True)) as client:
    for dataset, folder, arm in [
        (lr, "release-as-intake-lr32", "on"),
        (lf, "release-as-field-loss-lf24", "ABC"),
    ]:
        p = Path.home() / ".cache/maeumcall-evaluation-evidence" / folder
        expected = {
            "release-as-intake-lr32": "81cd1b52762a34e0a0a48a0131ae19261c1ea981ce1214f6509bcfadc10ef58b",
            "release-as-field-loss-lf24": "17db1a96d9f88a0e1d8c186f6b8eddffffb2c5256b0f95650c5a02362832c889",
        }[folder]
        raw = (p / "raw.jsonl").read_bytes()
        if not (hashlib.sha256(raw).hexdigest() == expected
                == json.loads((p / "result.json").read_text())["raw_sha256"]):
            raise ValueError(folder)
        cases = {c["id"]: c for c in dataset.inputs(json.loads(lr.eg.route.PROTOCOL.read_bytes()))}
        rs = [
            r
            for r in map(json.loads, raw.splitlines())
            if r["arm"] == arm
            and (dataset == lr or r["id"] in ["LF05", "LF06", "LF13", "LF14", "LF15", "LF16"])
        ]
        for active in [True]:
            output = []
            for r in rs:
                calls = iter(r["model_calls"])

                def provider(_):
                    v = next(calls, None)
                    if v is None:
                        raise AssertionError("no completion " + r["id"])
                    return v["raw"]

                with (
                    nullcontext()
                    if active
                    else patch.object(structured, "is_initial_intake", return_value=False)
                ):
                    out = lr.eg.route.seed(client, cases[r["id"]], provider=provider)
                output.append(out)
            s = metric._score(output, dataset.reviewed_cases())
            print(
                folder,
                active,
                s["transition"],
                s["risk_miss"],
                s["false_alarm"],
                s["502"],
                s["fields"],
                [o["id"] for o in output if o["http_status"] == 502],
            )
            if active:
                print(s["errors"])
PY
```
