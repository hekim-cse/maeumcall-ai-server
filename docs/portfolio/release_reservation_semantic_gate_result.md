# 예약 행동·필드 의미 관문 2×2 개발 비교 (2026-12-14)

## 문제와 판단

[원문 후보 ID 진단](release_reservation_candidate_id_result.md) V2의 기노출 RG16에서 정답 후보 19/19가 생성됐지만 실제 선택은 14/19였다. 유지 오갱신 5건은 범위 밖 발화 RG04·12·16에서 발생했다. 정상 RG06·07의 행동 오판과 RG15의 신규 선택 누락도 확인했다. 후보 수를 더 늘리기보다 현재 업무 진행 여부와 개별 원문 의미를 분리했다.

- A: 기존 V2 후보 ID 및 native validator. B: 행동 관문만 추가하여 `continue_collecting` 또는 `unknown`의 실제 native schema branch를 제한한다. C: 필드별 선택 가능 후보만 `A`(반영)/`R`(거절)/`H`(보류)로 묶어 판별하고 반영 ID만 최종 선택 후보로 남긴다. D: 두 관문 결합. 관문은 원문·실제 업무/상태/이전값 및 원래 생성 후보만 보며 사용자 검수 정답은 채점에만 사용한다.
- 두 관문은 서로 독립적으로 실행한다. D에서 행동이 unknown이어도 필드 관문을 동일하게 실행하며, 최종 native 추출과 validator를 생략하거나 synthetic success를 만들지 않는다. 후보 위치/표시 순서·필드 귀속을 유지하고 K/U 유지, 기존 자유 텍스트 및 meta 계약은 그대로 둔다. gate 오류는 기존 HTTP 오류로 전파한다. 관문별 raw는 최종 extraction attempt와 분리한다.
- [사용자 검토표](reservation_semantic_gate_review.md)의 SG01–20 전건을 실모델 평가 전에 채택했다. 검토표는 당시 미채택 표의 원문 바이트 보존이며 채택 상태 및 정답·근거는 [정답 JSON](../../evals/release_dialogue/reservation_semantic_gate_reviewed.v1.json)의 승인 metadata로 고정했다. 4개 업무 각 5건, 업무 진행 12·범위 밖/미확정 8, typed N10·C6·K39. 전체 원문 후보 41개(A16·R19·H6), 실제 선택 가능 39개(A16·R17·H6), 기존값 반복 2개는 비선택. 16개 갱신 중 10개는 실제 선택 가능한 경쟁 후보가 같은 필드에 함께 존재한다. 기존 발화 정확 문자열 중복 없음은 정적 검사로 확인했으나 의미적 독립 또는 실사용자 분포로 일반화하지 않는다.
- 실제 `/chat`을 prior-only mock completion으로 호출해 [초기 상태 fixture](../../evals/release_dialogue/reservation_semantic_gate_seed.v1.json)를 생성: 20/20 HTTP200, 각 mock 1회, 조회0, seed 재생성 SHA 동일. 기정답 delta를 실제 native validator/graph에 전달한 별도 모의 도달 가능성 검사에서 20/20 일치(실모델 점수 아님). 대상 요청의 정답 상태를 model 입력에 넣지 않는다. RG 이전 실측 결과와 seed bytes 불변.
- 동일 로컬 Kanana 고정 가중치, warmup MPS FP16, native 생성 최대 2회/회당 180토큰, 관문 각 1회. A/B/C/D 각 20회, 동일 방문 순서의 4조건 순환 Latin square로 각 조건의 1~4번째 위치가 각각 5건. 전체 ASGI 지연은 warmup 이후 요청 지연, 병렬 부하·전체 통화·외부 네트워크 비용 측정 아님.

## 실모델 결과

| 지표 | A 기존 V2 | B 행동만 | C 필드만 | D 둘 다 |
| --- | ---: | ---: | ---: | ---: |
| HTTP 200 / 20 | 20 | 20 | 20 | 20 |
| 502 / 20 | 0 | 0 | 0 | 0 |
| 전체 체크포인트 / 20 | 8 | 12 | 7 | 12 |
| 상태명 일치 / 20 | 18 | 18 | 17 | 18 |
| native 행동 일치 / 20 | 13 | 16 | 12 | 16 |
| 진행 정답 12건 중 진행 | 12 | 12 | 11 | 12 |
| unknown 정답 8건 중 unknown | 1 | 4 | 1 | 4 |
| 진행 정밀도 | 63.16% | 75.00% | 61.11% | 75.00% |
| 진행 재현율 | 100% | 100% | 91.67% | 100% |
| 전체 검사 필드 일치 / 290 | 262 | 271 | 260 | 273 |
| 신규 N / 10 | 9 | 9 | 9 | 10 |
| 정정 C / 6 | 6 | 6 | 5 | 6 |
| 유지 K / 39 | 31 | 35 | 32 | 36 |
| 유지 오갱신 / 39 | 8 | 4 | 7 | 3 |
| 유지 공란 오입력 / 39 | 3 | 2 | 3 | 2 |
| 유지 기존값 오덮어쓰기 / 39 | 5 | 2 | 4 | 1 |
| 자유 텍스트 최종 상태 / 35 | 23 | 25 | 22 | 25 |
| 자유 텍스트 native delta / 35 | 18 | 21 | 17 | 21 |
| 정답 후보 최초 포함 / 16 | 16 | 16 | 16 | 16 |
| 관문 후 정답 후보 유지 / 16 | 16 | 16 | 16 | 16 |
| 첫/승인/전달 원문 정확 선택 / 16 | 15/15/15 | 15/15/15 | 14/14/14 | 16/16/16 |
| 정답 갱신의 다른 원문 / 잘못된 ID / 미갱신 | 1/0/0 | 1/0/0 | 0/0/2 | 0/0/0 |
| scope / field / 최종 생성 횟수 | 0/0/20 | 20/0/20 | 0/20/20 | 20/20/20 |
| 전체 입력/출력 토큰 | 33644/1258 | 48064/1443 | 51158/1721 | 65580/1915 |
| 요청 P50(중앙값) / P95(nearest rank), 초 | 6.62/7.39 | 7.65/9.04 | 9.04/10.57 | 9.84/11.61 |

80/80 요청 HTTP200, 모든 최종 생성 1회/승인(재시도0), 관문 오류 0. 실제 목표 요청 80건·총 생성160회(워밍업/seed 별도), 외부 API0. 전체 체크포인트는 기대 상태, 행동, typed 값·free text·selected_time·availability 및 미종료 동시 일치이며 290 필드 분모에는 변경되지 않는 metadata도 포함한다. A→D 전체 체크포인트 40→60%(+20%p), 신규/정정 일치 15/16→16/16, 유지 오갱신 8→3(-62.5% 상대 감소), 그러나 지연 증가. 이 수치는 고정된 개발 데이터 결과이지 서비스 전체 개선율이 아니다.

## 관문별 오류 및 기여도

- B와 D의 scope gate는 각각 20/20 관측, 원시 결과 20/20 동일, 진행12/12·unknown4/8. false proceed 4, false unknown0. 최종 정확 행동 16/20. A 기준 7개의 unknown 오판 중 3개 회복. SG04·14·19의 날짜·시간 등 범위 밖 갱신 차단, SG08 이름 회복. SG05·10·15·20은 아직 잘못 진행한다.
- C와 D field gate는 각각 20/20 요청, 원시 결과 20/20 동일. 전체 A/R/H 정확24/39. 실제 정답 후보 A16/16 승인, 비대상 23건 중 오승인13/23(거절 정답 R 9/17, 보류 정답 H 4/6). 나머지 10개 거절, H 선택0. 승인 정밀도 16/29=55.17%, 재현율16/16. **후보 회수율이 좋더라도 의미 gate 자체의 부정·미확정 판별은 불충분하다.**

| 정답 \ 선택 | A | R | H |
| --- | ---: | ---: | ---: |
| A (16) | 16 | 0 | 0 |
| R (17) | 9 | 8 | 0 |
| H (6) | 4 | 2 | 0 |

- B→D 전체 체크포인트 12/20 동일. SG16의 잘못된 인원 선택 회복(원문 경쟁 후보), SG10 인원 오갱신 방지. 그러나 SG16은 별도 활동의 이용 시간으로 오갱신하고 SG10은 행동·이름 오류가 남아 완전 일치로 바뀌지는 않았다. D가 추가 20회 추론하여 typed 원문 15→16 및 유지 오갱신 4→3 달성했으나 전체 체크포인트 이득 없음. C만 적용 시 RG가 아닌 이번 SG06에서 행동 과잉 보류와 정정/시간 누락을 일으켜 7/20으로 감소.
- 유지 오갱신의 R/H별 집계는 A 6/2, B 1/3, C 6/1, D 1/2건이다. D의 남은 유지 오갱신은 SG03 미확정 시각, SG16 타인 팀 이용 시간, SG20 가정 인원이다. SG12·13은 미용실 기존 자유 텍스트 필드(서비스·디자이너) 오갱신이 남고 정상 이름 누락·환각/unknown 오판도 존재한다. 이번 typed gate는 자유 텍스트 보호 장치가 아니다.
- A→D 정확 선택 정밀도 15/(15+1+8)=62.50%→16/(16+3)=84.21%, 재현율 15/16→16/16. H를 선택하지 못하는 field stage와 scope의 unknown 오판은 병목이다. 후보 포함·관문 보존·최종 정확 선택과 실제 서비스 상태를 분리한다.
- **출시/운영 미승인.** scope-only는 D와 전체 성능이 같고 지연·비용이 더 낮으므로 다음 개발의 우선 비교군으로 남긴다. 반면 D의 typed 보존 장점은 참고한다. 다음은 범위 안에서도 확정 신규/정정 또는 오직 유지·문의인지 분리하는 행동 의미 관문과 자유 텍스트 근거 검증이다. 같은 코호트의 프롬프트 튜닝 반복으로 독립 성능을 주장하지 않고 신규 검수 데이터 및 서비스 전체 다중 턴 비교를 별도 수행한다.

## 검증 근거

- 실행 전 고정 `ae29b49f7d69810c3fbad359ebb2b50b1a660241`, [프로토콜](../../experiments/release_schema_constraint/protocol_reservation_semantic_gates_v1.json) SHA `f6f6258cd0dde80b78ab05a90599c08283ca73e098c6de659b7623a52f0af9b7`, 검수 데이터 SHA `25f5e1fc79e07447e59863909690285d38a00a9474f842245151b710d63182aa`, seed SHA `d6264eb67a12333e6a3805818a2103f37032eb85dbfd0992a352fe395c6d524a`. 모델 revision `7df4bc35ccd610e451809d7106e1c3cf82bfd44c`, weight SHA `9a9d12e01656388e49114191ab235b8bec3b2214264341732798c698f0dd039f`. 원시/manifest/runtime/result SHA는 아래. MPS:0 FP16 CPU 스레드10, chat template SHA 및 warmup 설정 기록.
- V1 고정 직전 `ae29b49`와 같은 변경 파일 집합에서 로컬 집중/회귀 pytest 168개 통과 및 전체 Ruff 검사·포맷 통과를 확인했다(전체 CI 결과와 구분하며 별도 영구 로그는 V2부터 보존). 별도 서브 에이전트가 원시 80행을 자체 정규화·구간 채점으로 독립 재집계하여 주요 수치/실행 순서/해시 일치 확인. 독립 코드 검수 및 seed 재생성, 후보 근거 41/41 일치, 선택 가능 39개 모두 검수 label 대응. 실패 stage malformed/중복키 502, provider unavailable 503 및 native 상태 미반환을 실제 mock `/chat`에서 확인. 운영 코드/모델 변경 없음. AWS·KT Cloud·Docker 미사용, 로컬 전력/비용 미측정.
- 원본 `~/.cache/maeumcall-evaluation-evidence/release-reservation-semantic-gates-v1-20261214/`에만 보관. 이전 RG V2 원시·결과 SHA 불변.

| SHA-256 | 값 |
| --- | --- |
| manifest | `9ff193d3943908c9d619e9b64186c7a74440d8853c54a6c48839ce5d4f790a77` |
| raw | `8661db0a76fc2417f8f7c3cf0f0f80da195593a8462a8e192748b455ef97b631` |
| result | `4f927606339490dec4e85f595dde931f28ddc17a6f2dd61595395dc8520eda33` |
| runtime | `861a8a837c3c114dc69b9166385e3a61a1ddcaa99eaa0f9fd857db7f1c537808` |

## V2 리뷰 수정 및 동일 대조군 재검증

CodeRabbit 리뷰가 지적한 V1의 가능 시간 문의와 실제 신규 갱신의 지시 충돌, 별개 활동이 함께 있는 정상 정정의 지시 충돌을 확인했다. scope와 field 프롬프트가 확정된 이번 예약 신규·정정 값을 우선하도록 수정하고, 미확정/문의만 있는 경우는 `unknown`, 해당 후보는 H로 구분했다. 긍정 후보가 섞인 문장은 다른 활동이 언급되어도 독립적으로 판단한다. 같은 검수 라벨 및 후보 생성·native validator·4조건 순환 순서는 유지한다. V1의 원시 결과·프로토콜·커밋을 보존하며 V1 역사 재현은 `ae29b49` 실행기를 사용한다. [V2 프로토콜](../../experiments/release_schema_constraint/protocol_reservation_semantic_gates_v2.json), 사전 고정 커밋 `adc1a55cd5b3236234a8ba9d94ff7217fb80e4e5`, 프로토콜 SHA `5e9dc6c9b4fc5a2dcf913bd4af278ca5691f1b38c1b15ad89fb741068e6d1ed9`.

| 지표 | V2 A 기존 | V2 B 행동 | V2 C 필드 | V2 D 결합 |
| --- | ---: | ---: | ---: | ---: |
| HTTP 200 / 20 | 20 | 20 | 20 | 20 |
| 전체 체크포인트 / 20 | 8 | 13 | 7 | 13 |
| 상태명 일치 / 20 | 18 | 18 | 18 | 18 |
| 행동 일치 / 20 | 13 | 17 | 12 | 17 |
| 진행 정밀도 / 재현율 | 63.16%/100% | 80.00%/100% | 61.11%/91.67% | 80.00%/100% |
| 전체 검사 필드 / 290 | 262 | 274 | 263 | 275 |
| 신규 N / 10 | 9 | 9 | 8 | 9 |
| 정정 C / 6 | 6 | 6 | 5 | 6 |
| 유지 K / 39 | 31 | 36 | 36 | 37 |
| 유지 오갱신 / 39 | 8 | 3 | 3 | 2 |
| 유지 공란 오입력 / 39 | 3 | 2 | 1 | 1 |
| 유지 기존값 오덮어쓰기 / 39 | 5 | 1 | 2 | 1 |
| 자유 텍스트 상태 / 35 | 23 | 26 | 22 | 26 |
| 자유 텍스트 델타 / 35 | 18 | 22 | 17 | 22 |
| 최초 정답 후보 포함 / 16 | 16 | 16 | 16 | 16 |
| 관문 후 정답 후보 유지 / 16 | 16 | 16 | 15 | 15 |
| 첫/승인/전달 정확 선택 / 16 | 15/15/15 | 15/15/15 | 13/13/13 | 15/15/15 |
| 다른 원문 / 잘못된 ID / 미갱신 | 1/0/0 | 1/0/0 | 0/0/3 | 0/0/1 |
| scope / field / 최종 생성 횟수 | 0/0/20 | 20/0/20 | 0/20/20 | 20/20/20 |
| 전체 입력 / 출력 토큰 | 33644/1258 | 48045/1443 | 51207/1704 | 65618/1902 |
| 요청 P50(중앙값) / P95(nearest rank), 초 | 6.17/7.99 | 7.33/9.60 | 8.51/10.54 | 9.33/12.33 |

V2에서 baseline A의 원시 생성과 실제 API 응답은 V1과 각각 20/20 완전 동일했다. V1→V2 B/D 전체 일치 12→13/20, 행동 16→17/20(SG10 회복); B/D scope gate는 각 20/20 관측, 진행 12/12, unknown 5/8, false proceed SG05·15·20. C/D field gate는 각 20/20 관측, A/R/H 정확 24→28/39 및 비대상 오승인13→6/23. 그러나 실제 정답 SG13 시각도 R로 거절해 정답 후보 보존 16→15/16, D 실제 원문 선택 16→15/16으로 하락했다. C의 SG06 행동 과잉 보류도 지속됐다.

| V2 정답 \ 선택 (C/D 동일) | A | R | H |
| --- | ---: | ---: | ---: |
| A (16) | 15 | 1 | 0 |
| R (17) | 5 | 12 | 0 |
| H (6) | 1 | 4 | 1 |

V2 A→D 전체 체크포인트 40→65%(+25%p), typed 46/55→52/55, 유지 오갱신 8→2(-75% 상대). 신규·정정 정확 선택 15/16 유지; 다른 원문 선택 1→0, 새 누락 0→1. D 정확 선택 정밀도 15/(15+2)=88.24%, 재현율 15/16=93.75%. 남은 오갱신 SG03 미확정 시간·SG16 타인 팀 이용 시간, 자유 텍스트 상태 오류9/35. B와 D 전체 exact 동일하고 D P95 12.33초 vs B 9.60초, 입력토큰 65618 vs 48045, 60 vs 40회 생성이다. 따라서 **현재는 행동 단독이 더 효율적인 개발 기준군이며, 어느 버전도 운영 승격하지 않는다.** 사용자 발화의 확정 여부와 자유 텍스트를 포함한 개별 필드 의미 근거 개선이 필요하다. V1/V2 총 160개 목표 요청 모두 HTTP200, 생성 320회(모의 seed 및 warmup 제외), gate/최종 오류 또는 재시도 0.

### 리뷰 대응과 검증 로그

- 사례별 4조건 연속 회전 블록의 정확 순서 검사, R/H로 제거된 후보의 최종 추출 두 번 실패(HTTP502, 상태 미반환과 prior 보존) 및 A 승인 성공 테스트를 보강했다. 로컬 `adc1a55cd5b3236234a8ba9d94ff7217fb80e4e5`의 깨끗한 코드 작업 트리에서 집중·회귀 pytest 172개(경고 1건), 전체 `python -m ruff check .` 및 `python -m ruff format --check .` 통과. 전체 GitHub CI와 별도다. 실제 검증 로그는 `~/.cache/maeumcall-evaluation-evidence/release-reservation-semantic-gates-validation-20261214/v2-validation.log` SHA `f128a552b01f0889f581208bbc83c4b4938dc5644e56641f052fab36442052f1`.
- 실행 명령(로컬 `.venv/bin/python`): `-m pytest tests/test_reservation_semantic_gates.py tests/test_reservation_semantic_gate_runner.py tests/test_reservation_semantic_gate_fixture.py tests/test_candidate_ids.py tests/test_candidate_metrics.py tests/test_candidate_id_fixture.py tests/test_seed_reservation_rg.py tests/test_release_reservation_candidate_retry.py tests/test_release_reservation_grounding_retry.py tests/test_reservation_candidate_schema.py tests/test_reservation_grounding.py tests/test_reservation_state_metrics.py -q`. Ruff 명령은 위 두 검사를 동일 checkout에 실행.
- 독립 서브 에이전트가 V2 원시 80행을 별도 정규화·후보 구간·채점 코드로 재계산해 결과/실행 순서/해시 일치 및 V1 A와 V2 A의 raw, native delta, HTTP response, schema, score 완전 동일을 확인했다. V2 원시 `~/.cache/maeumcall-evaluation-evidence/release-reservation-semantic-gates-v2-20261214/`, model/seed/review/runtime SHA 동일, V1 원시·결과 SHA 불변. 외부 API/클라우드/Docker 미사용.

| V2 SHA-256 | 값 |
| --- | --- |
| manifest | `2ca9b5a95ed5dd3114601d996583ff80dbb5858cbcece34aa24545e271d5ba15` |
| raw | `cb939982b699e06e0a77922761a2d222d1f74561253b881ee7d8f55ddc6d8a01` |
| result | `8523328e765d9e47d2c0b1a1273efeae20e25518502ba355bca8fc28a77c29d2` |
| runtime | `861a8a837c3c114dc69b9166385e3a61a1ddcaa99eaa0f9fd857db7f1c537808` |
