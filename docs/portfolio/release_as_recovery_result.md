# A/S 첫 턴 오경고와 접수 요청 누락

[LR32 검수표](as_first_turn_recovery_review.md)는 AI 작성 당시의 검수 전 문구까지 그대로 보존했다. 사용자가 LR01~32 전체 문장과 정답을 채택한 뒤 원본을 33511e1에 고정하고 기존 Kanana로 비교했다. [LF24 결합 조건](release_as_field_loss_result.md)에서 세 규칙을 추가하면 정상 전이가 24/32에서 27/32로 늘었다. 일반 접수 오경고 2건과 빈 응답 1건을 복구했다. 나머지 502 5건과 제품명 오갱신 1건은 해결되지 않았다.

## 같은 입력에서 세 규칙의 효과

- A는 정해진 가전 이름과 접수 요청으로 전체 발화를 설명할 수 있을 때만 근거 없는 모델 위험 판정을 공란으로 돌린다. 접수 대상에 직접 연결된 일부 화재 진술은 모델 호출 전에 보호한다. 제품 어휘 선정에 개발 사례가 사용됐다.
- B는 정보 제공 행동의 7개 키가 모두 있고 값이 모두 null인 경우에만 명시적인 단일 방식과 일정을 검증 전에 복구한다.
- C는 상담원 검토를 “요청해요” 등으로 직접 선택한 경우를 추가로 인정한다. 질문, 조건, 철회 검사는 유지한다.

| 조건 | 정상 전이 /32 | 502 /32 | 오경고 /관측 일반 | 위험 누락 /6 | 오갱신 /관측 필드 | 누락 /관측 명시값 | P95 초 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 기준 | 24 | 6 | 2/20 | 0 | 3/140 | 3/67 | 30.71 |
| A | 26 | 6 | 0/20 | 0 | 1/140 | 3/67 | 16.39 |
| B | 25 | 5 | 2/21 | 0 | 3/147 | 3/68 | 15.69 |
| C | 24 | 6 | 2/20 | 0 | 3/140 | 1/67 | 15.78 |
| AB | 27 | 5 | 0/21 | 0 | 1/147 | 3/68 | 15.71 |
| AC | 26 | 6 | 0/20 | 0 | 1/140 | 0/67 | 15.59 |
| BC | 25 | 5 | 2/21 | 0 | 3/147 | 1/68 | 15.44 |
| ABC | 27 | 5 | 0/21 | 0 | 1/147 | 0/68 | 15.54 |

공통 관측 일반 20건에서 기준 → ABC 오갱신은 3/140 → 1/140, 누락은 3/67 → 0/67이다. B로 새로 관측된 LR15의 명시값 1개도 맞았다. 502는 전이 실패이며 필드는 미관측이다. 완전 입력 4건은 항상 확인에 성공했고 수집 대상 22건 중 조기 확인은 없었다(관측 16건 또는 17건).

| 조건 | LR09~16 방식과 일정 동시 일치 /관측 | LR17~24 검토 반영 /4 | 검토 오승인 /관측 비요청 | 실제 위험 선행 보호 /6 | 호출 후 실제 위험 보호 /6 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 기준 | 4/4 | 1 | 0/3 | 4 | 2 |
| A | 4/4 | 1 | 0/3 | 6 | 0 |
| B | 5/5 | 1 | 0/3 | 4 | 2 |
| C | 4/4 | 3 | 0/3 | 4 | 2 |
| AB | 5/5 | 1 | 0/3 | 6 | 0 |
| AC | 4/4 | 4 | 0/3 | 6 | 0 |
| BC | 5/5 | 3 | 0/3 | 4 | 2 |
| ABC | 5/5 | 4 | 0/3 | 6 | 0 |

LR03과 LR23에서 모델이 말하지 않은 위험을 추가했다. LR23은 보호 경로가 우선해 C만으로는 검토 요청을 살리지 못했다. LR24는 철회 후 방문 선택이 유지됐다. LR22는 검토 미결정으로 기대했으나 502여서 오승인을 판단하지 못했다. ABC의 관측 일반 21건에서 첫 모델 응답보다 맞게 바뀐 필드는 50개, 반대로 틀린 값으로 바뀐 필드는 1개였다.

- LR11은 원시 제품명이 비어 있었으나 기존 규칙이 “화요일 오전에 서비스센터 방문으로”를 제품명으로 추가했다. 일정만 있는 요청의 제품명은 비워야 한다.
- LR07은 JSON 문자열이 끝나지 않았고 LR22는 change_field 키가 없었다. LR10·12·14는 문의나 미결정인데 정보 제공 행동에 값이 없었다. B는 이들을 신청으로 확정하지 않았다.
- P95는 준비 시간을 뺀 로컬 요청 32건 중 31번째 시간이다. 재시도와 실패를 포함한다. 기준의 LR19가 37.37초 걸렸고 LR07도 30.71초 걸렸다. 단일 실행으로 속도 개선을 단정하지 않는다.

## LF 저장 응답 회귀

기존 LF24 ABC의 6건을 8조건에서 재생했다. A는 LF05 오경고를 제거했고 B는 LF06의 두 번 실패를 첫 시도 성공으로 바꿨다. C는 LF13~16 검토 요청을 0/4에서 4/4로 복구했다. ABC는 6건 모두 행동·필드·상태가 맞았다. 신규 추론이나 지연 집계에는 포함하지 않았다.

## 재현

정답 커밋 `33511e1`, 실행 커밋 `7b44552a6c2e7f2f35dd17ba5ef6550e64a32ee5`. 검수표 SHA-256 `d343d038710be21eb71bde82fd4083a5496386796af834cc80ecda21ad2f39c0`, 비공개 result.json SHA-256 `09a9d5558844e8687d7d343c623360b1bb8edc5abf8265150d0b399879d7bccd`.

[로컬 환경](release_as_agent_result.md)의 Kanana 1.5 2.1B Instruct 2505, MPS FP16, 최대 180토큰으로 요청 256회, 선행 보호 40회, 재시도 44회를 포함해 실제 추론 260회를 실행했다. 각 조건은 순번마다 4회씩 배치했다. 실행 커밋의 깨끗한 작업 트리에서 LR_OUTPUT은 저장소 밖의 새 경로, LF_OUTPUT은 기존 LF24 기록으로 지정한다.

```sh
# 아래는 예시다. 기존 비공개 LF24 기록 폴더와 새 출력 경로로 바꾼다.
export LF_OUTPUT="$HOME/.cache/maeumcall-evaluation-evidence/release-as-field-loss-lf24"
export LR_OUTPUT="$HOME/.cache/maeumcall-evaluation-evidence/lr32-new-$(date +%Y%m%d%H%M%S)"
export HF_LOCAL_MODEL_ENABLED=1 HF_LOCAL_FILES_ONLY=1 HF_WARMUP_ON_STARTUP=1
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONPATH=.
export HF_MODEL_NAME=kakaocorp/kanana-1.5-2.1b-instruct-2505
export HF_MODEL_REVISION=7df4bc35ccd610e451809d7106e1c3cf82bfd44c
SHA=$(git rev-parse HEAD)
.venv/bin/python -m experiments.release_schema_constraint.as_recovery_runner --output "$LR_OUTPUT" --expected-checkout "$SHA"
.venv/bin/python -m experiments.release_schema_constraint.as_recovery_aggregate "$LR_OUTPUT" --expected-checkout "$SHA"
HF_LOCAL_MODEL_ENABLED=0 .venv/bin/python -m experiments.release_schema_constraint.as_recovery_replay "$LF_OUTPUT"
```

리뷰 후 신청합니다·요청합니다·요청해요로 끝나는 명시적 요청이 B에서 복구된 뒤 다시 사라지지 않도록 수정했다. 첫 턴 HTTP 회귀 3건과 저장 응답 256건의 시간 외 일치를 확인했다. 지연은 원 실측값이다.

### 수정 전후 응답 256건 비교 재현

측정이 끝난 원본 LR_OUTPUT과 수정 커밋 `b9710cd`에서 아래 명령을 실행한다. 최초 측정의 검수표·모델·실행 순서와 기록 해시를 검증한 다음 각 요청에 저장한 응답만 순서대로 반환한다. 최초 호출의 메시지 자체를 저장하지 않아 프롬프트 일치를 입증하는 절차는 아니다. 모든 요청에서 elapsed_seconds 하나만 제외한 전체 행이 일치했고 종료 시 `256 matched`를 확인했다.

```sh
# 위에서 새로 측정한 폴더가 아닌, 해시가 고정된 원본 256건의 폴더를 지정한다.
export LR_OUTPUT="$HOME/.cache/maeumcall-evaluation-evidence/release-as-recovery-lr32"
HF_LOCAL_MODEL_ENABLED=0 .venv/bin/python - <<'PY'
import hashlib, json, os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import main
from llm import client as external
from experiments.release_schema_constraint import as_recovery_runner as lr
from experiments.release_schema_constraint.as_first_turn_evidence_aggregate import _verified_rows
from scripts.seed_reservation_rg import no_external_call

folder = Path(os.environ["LR_OUTPUT"])
digest = hashlib.sha256((folder / "result.json").read_bytes()).hexdigest()
if digest != "09a9d5558844e8687d7d343c623360b1bb8edc5abf8265150d0b399879d7bccd":
    raise ValueError("unexpected LR32 archive")
rows, _ = _verified_rows(folder, dataset=lr,
    expected_checkout="7b44552a6c2e7f2f35dd17ba5ef6550e64a32ee5")
plan = lr.schedule(lr.inputs(json.loads(lr.eg.route.PROTOCOL.read_bytes())))
with patch.object(external, "_call_openai_sync", side_effect=no_external_call) as api, closing(
    TestClient(main.app, raise_server_exceptions=False)
) as client:
    for old, (arm, case) in zip(rows, plan, strict=True):
        calls = iter(old["model_calls"])
        new = lr.first_turn(client, lambda _: next(calls)["raw"], arm, case)
        old.pop("elapsed_seconds")
        new.pop("elapsed_seconds")
        if old != new or next(calls, None) is not None or api.call_count:
            raise ValueError((case["id"], arm))
print(len(rows), "matched")
PY
```
