# 평가 결과와 재현

## 전체 대화 평가

AI가 작성하고 사용자가 검수한 [일반 대화 32개와 안전 대화 8개](../../evals/release_dialogue/fresh_gn.v1.json)를 개발 회귀에 사용했다. 로컬 Kanana 1.5 2.1B Instruct 2505를 Apple MPS FP16에서 실행했다. 등록형도 평가 중에는 같은 모델로 대체했다. 명시적인 제어 발화와 안전 보호는 서버가 직접 처리할 수 있다.

일반 대화는 144턴, 안전 대화는 16턴을 계획했다. 지정 필드, 상태와 종료 조건을 모두 만족하면 해당 턴이 통과한다. 실패로 남은 턴을 실행하지 못해도 계획 분모에서 빼지 않는다. 502 비율과 지연은 실제 시도한 요청을 기준으로 계산한다.

### 어떤 변경이 효과가 있었나

1. [출력 계약 복구](../portfolio/release_gn_contract.md)로 502가 15/95에서 9/121로 줄었지만 모든 턴을 통과한 대화는 3/32에 머물렀다. 이후 오류 응답뿐 아니라 정상 응답에서 처음 틀린 값도 조사했다.
2. [원문 근거 검사](../portfolio/release_gn_source.md)를 적용한 상세 업무 16개 첫 턴에서 지정 필드 일치는 51/76에서 68/76, 상태 일치는 13/16에서 16/16으로 늘었다. 비워야 할 값을 채운 경우는 11개에서 0개로 줄었다. 시각 표기 동치 처리도 포함한다. [PR #242](https://github.com/hekim-cse/maeumcall-ai-server/pull/242)
3. [예약 조회와 재배달 후속 처리](../portfolio/release_gn_lookup.md)를 개선하자 상세 업무 대화가 1/16에서 6/16으로 늘었다. 등록형은 3/16으로 같았다. 양쪽에서 HTTP 200인 상세 71턴 중 통과는 19건에서 28건으로 늘었고 새로 200을 받은 12턴도 모두 통과했다. [PR #243](https://github.com/hekim-cse/maeumcall-ai-server/pull/243)
4. [행동별 필드 검증과 후속 정보 수집](../portfolio/release_gn_action_scope.md)을 적용한 뒤 상세 업무는 10/16, 등록형은 3/16이었다. 일반 144턴을 모두 실행했고 이 중 99턴이 자동 검사를 통과했다.

마지막 비교에서 일반 요청의 P50/P95는 5.209/12.512초에서 4.395/12.434초로 변했다. 앞선 상태와 실제 시도한 턴 구성이 달라 지연 개선을 단정하기 어렵다. 별도 안전 대화는 양쪽 모두 8/8이었다. 직접 보호 4건, 관측한 오경고 0/3, 출처 불확실 1건이다.

반복 사용한 대화에서 자동 검사를 통과해도 호칭 중복과 마무리 반복은 남을 수 있다. 새로운 대화에서 응답 의미까지 확인하기 전에는 서비스 전체 정확도로 해석할 수 없다.

### 검증 방식의 차이

- **실모델 추론** — [6a18224](https://github.com/hekim-cse/maeumcall-ai-server/commit/6a18224)와 이전 [dd7ae72](https://github.com/hekim-cse/maeumcall-ai-server/commit/dd7ae72)에서 전체 대화를 새로 실행했다.
- **저장 응답 재생** — PR #243 리뷰 수정 후 상세 86턴과 안전 16턴에 기존 출력을 주입했다. 102턴 모두 HTTP 상태와 본문이 일치했다. 새 추론과 지연 측정은 하지 않았다.
- **고정 출력 테스트** — [예약 테스트](../../tests/test_reservation_explicit_confirmation.py)는 모델 호출을 차단하거나 출력을 고정해 다른 시각을 잘못 수락하지 않는지 확인한다.

### 보류한 방식

[예약 근거 선택 실험](../portfolio/release_reservation_candidate_evidence_result.md)에서는 16개 발화의 고정 후보 24개에 대해 같은 Kanana가 필드 역할과 확정 표현의 근거를 각각 고르게 했다. 승인해야 하는 후보의 정답은 7/8에서 8/8로 늘었지만, 거절하거나 보류해야 하는 후보의 오승인도 14/16에서 16/16으로 늘었다. 이 방식은 운영에 적용하지 않았다.

## CI 확인 기록

[PR #243의 최종 코드](https://github.com/hekim-cse/maeumcall-ai-server/commit/d298c14)에서 [오프라인 테스트와 Ruff](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53329517929), [컨테이너](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53329517966), [PostgreSQL](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53329517903)가 통과했다.

[오프라인 검사](../../.github/workflows/test-fast.yml) · [DB 통합](../../.github/workflows/test-postgres.yml) · [컨테이너 검사](../../.github/workflows/test-container.yml) · [문서 변경 분류](../../scripts/ci_selective.py)

## 테스트와 원장 검산

```sh
python -m pytest tests -m 'not integration' -q
python -m ruff check .
python -m ruff format --check .
```

PostgreSQL과 모델 통합 검증은 [설치와 테스트](../setup/README.md)를 따른다. 비공개 원장이 있으면 재생·검산하고, 없으면 공개 데이터와 프로토콜로 새 실측을 생성한다.

[모델 환경](../portfolio/release_gn_contract.md#재현-절차)을 준비하고 `OUT`에 아직 없는 저장소 밖 디렉터리를 지정한다.

```sh
umask 077
OUT="$(mktemp -d)/gn"
python -m scripts.run_release_dialogue --mode both \
  --registered-provider kanana --registered-decoding native \
  --dataset evals/release_dialogue/fresh_gn.v1.json \
  --dataset-sha256 75b3a5bd9d184381b91c2fe826066b440349c5f2b6f8831259420c529148b848 \
  --private-output "$OUT" --run-timeout-seconds 3600
```

`run_manifest.json`의 코드·자료·모델 식별자와 설정, `result.json`의 분자·분모, 원시 응답과 생성 횟수를 함께 대조한다. 일부 대화가 중단되면 미실행을 별도 집계하고 고정 계획 분모에서도 보고한다. P50·P95는 실제 시도한 요청의 최근접 순위이며 기동, 네트워크와 음성 입출력까지 포함한 사용자 체감 지연으로 확대하지 않는다.

## 이력과 개별 평가

- [개발 평가 이력](../portfolio/evaluation_history.md) · [예약 실험별 결과](../portfolio/evaluation_history.md#출시-및-예약-개발-평가-기록) · [출시 기준](../portfolio/release_dialogue_evaluation_plan.md) · [이슈 #193](https://github.com/hekim-cse/maeumcall-ai-server/issues/193)
- [구조화 NLU](../../evals/structured_nlu/README.md) — 자료 출처와 라벨 검수, 결과 경계.
- [공개 결과 안내](../../evals/structured_nlu/results/README.md) — 결과 파일의 사용 조건.
- [TTS 비교](../../experiments/tts_model_eval/README.md) — 음성 모델 실행과 청취 자료.
- [출시용 새 대화](../portfolio/release_fresh_gn.md) — 정상 흐름과 예외 상황의 구성.

<details>
<summary>세부 회귀 기록</summary>

- 이전 CI 실행 [PR #204](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/49369518498), [오프라인 검사](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53189111613), [컨테이너](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53189111745), [PostgreSQL](https://github.com/hekim-cse/maeumcall-ai-server/actions/runs/53189111616)


- [A/S 첫 턴 필드 근거 검증](../portfolio/release_as_first_turn_evidence_result.md)
- [A/S 첫 턴 계약 복구](../portfolio/release_as_first_turn_contract_result.md)
- [상담원 검토 문의와 요청 구분](../portfolio/release_as_agent_result.md)
- [A/S 첫 턴 정보 누락 원인 분리](../portfolio/release_as_field_loss_result.md)
- [A/S 오경고와 접수 방식 복구](../portfolio/release_as_recovery_result.md)
- [운영 경로 통합과 32개 시나리오 재평가](../portfolio/release_as_intake_integration.md)
- [공통 출력 복구와 안전 경로 재평가](../portfolio/release_shared_recovery.md)
- [병합 후 32개 시나리오 회귀](../portfolio/release_hq.md#병합-후-32개-시나리오-회귀)
- [A/S 가정형 문의와 위험 구분](../portfolio/release_hq.md)
- [A/S 위험 진술 선행 보호](../portfolio/release_p0_safety.md)
- [신규 대화 40개 비교](../portfolio/release_fresh_gn.md)
- [등록형 JSON 출력과 통화 종료](../portfolio/release_registered_dialogue.md)
- [상세 업무 후속 턴과 안전 부정 검증](../portfolio/release_followup_contracts.md)

</details>

[문서 안내](../README.md) · [대표 README](../../README.md)
