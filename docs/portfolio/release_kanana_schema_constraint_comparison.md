# 출시 후보 Kanana 구조화 생성 제약 비교

## 판단 및 범위

사용자는 Kanana 단독 운영을 목표로 하고 이번 회차 OpenAI 단독/혼합 API 실측은 보류하기로 했다. 기존 G1 상세 서비스 진단에서 발생한 21/51 계약 실패의 원인 중 필수 키 누락·상태별 행동 위반·행동과 필드의 모순을 대상으로 한다. 기존 5개 기노출 실패 요청(RD01 T3, RD07 T4, RD08 T1, RD16 T2, RS02 T2)을 그대로 재현한다. **독립 테스트가 아니며 32개 전체 정확도나 다중 턴 대화 성공률로 발표하지 않는다.**

기존 FastAPI `/chat`와 LangGraph, 기존 도메인 검증, 기존 최대 2회 시도/180 생성 토큰, 동일 모델 및 입력을 유지한다. 모델 출력 생성 단계에서만 LM Format Enforcer 0.11.3의 토큰 제한 적용. 유효 JSON을 받더라도 상태·필드·종료·안전 기대를 각각 검증하며 코드 검증을 완화하지 않는다. 생성된 값이 원문에 근거하는지는 스키마만으로 보장할 수 없다.

- V1: native(제약 없음), shape(필수 JSON 키 및 타입, 현재 상태 허용 행동), conditioned(행동별 필드 및 수정 대상 제약).
- V2: V1의 두 제약 방식에 실제 tokenizer alphabet을 parser 생성 시 전달하는 초기화 수정만 추가.
- V3: V2에 한글 완성형 음절·자모 블록을 복사된 tokenizer alphabet과 parser에 함께 추가. 이전 4개 잘린 prefix 토큰 재생에서 EOS 금지 및 합성 JSON 끝부분 완결 검증 후 실행.
- 기존 결과는 소급 변경하지 않으며 각 버전의 protocol, 사전 정답, 모델 weight hash 및 원시 journal hash를 고정한다.

## 모델 및 실행 조건

- Kanana 1.5 2.1B Transformers 고정 revision `7df4bc35ccd610e451809d7106e1c3cf82bfd44c`, weight SHA-256 `9a9d12e01656388e49114191ab235b8bec3b2214264341732798c698f0dd039f`, Torch 2.8.0, Transformers 4.57.3, HF Hub 0.36.2, LMFE 0.11.3, Apple Silicon MPS 로컬 오프라인(시동 수정 #194).
- 원본 G1 journal SHA-256 `5c72538d7e7a3fdf06d5a4e05ec22001f9f8b7d3a621d3c7ef6508cd2191aa28`, 검수 정답 SHA-256 `5a82bf4a8cc77e7ef514bb3008c90f4b59802079254169911369f776d54d84a3`. 실행 입력은 해당 G1에서 실제 전달했던 요청이며 정답 주입 없음.
- V1 source `6eebaa4`, private raw SHA `44277e8fe71fc416c4eb917d62dd82d486e03903cafc621be98eeb4bcb15d05d`, result SHA `1f1f9a9003be70f98853558c8da73c496cc8e73820cde2e4b334396ca509ae63`.
- V2 source `f653976`, private raw SHA `e650947441d8d5d8c8eb910889b802126f5bdf25b96cba1a4c4e6eff2c95e91b`, result SHA `f102b2c5cde488d4f189348693ec8af9242a1dc08f046690c4f16688794493dc`.
- V3 source `5706b7b`, private raw SHA `2e5fd35e07b14610ac9a77464fbb4395081ffa0fed5b9592c93f68f18731f240`, result SHA `04449f0b1597d37131424968ce11f15fda24d3c90a4788278e5814948ab2d377`.
- 원시는 사용자 로컬 `~/.cache/maeumcall-evaluation-evidence/release-schema-constraint-v{1,2,3}-20261213/`; Git에는 집계와 재현 코드만 공개한다. LMFE 내부 토큰 처리의 예외 로그에 현재 발화가 노출될 수 있어 생성 중 상세 라이브러리 로그 차단.

## 실측 결과 (각 조건 5건)

| 조건 | API 200 | 전체 checkpoint 일치 | 명시 필드 일치 | P50 / P95 (초) | 생성 시도 | 입력 / 출력 토큰 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Native | 0/5 | 0/5 | 0/20 | 13.87 / 20.61 | 10 | 14,688 / 592 |
| V1 shape | 2/5 | 0/5 | 5/20 | 7.86 / 10.38 | 8 | 12,061 / 311 |
| V1 conditioned | 2/5 | 0/5 | 5/20 | 4.93 / 18.89 | 7 | 10,547 / ≥358 |
| V2 alphabet shape | 2/5 | 0/5 | 5/20 | 10.84 / 16.01 | 8 | 12,122 / 428 |
| V2 alphabet conditioned | 3/5 | 1/5 | 9/20 | 7.45 / 21.73 | 7 | 10,614 / 562 |
| V3 Hangul shape | 2/5 | 0/5 | 5/20 | 16.10 / 27.15 | 8 | 12,273 / 687 |
| V3 Hangul conditioned | 3/5 | 1/5 | 9/20 | 9.63 / 19.67 | 7 | 10,614 / 562 |

V1 conditioned 한 생성 실패에는 출력 토큰 수가 기록되지 않아 합계가 하한이다. 5회 nearest-rank P95는 최댓값이며 작은 진단 표본이다. 오류 및 제한 재시도 포함 ASGI 요청 지연, 모델 로드 및 tokenizer 전처리 제외. V2 tokenizer 초기화 개선은 RD08에서 계약 실패를 정상 응답으로 회복하고 검수된 checkpoint까지 일치(이전 오류 5/5→2/5, 전체 체크포인트 0/5→1/5)했다. V3는 이 효과를 유지하며 한글 중간 잘림을 해소했으나 계약/체크포인트의 추가 개선은 없다. RS02 실제 위험 안전 경로도 회복되지 않았고 운영 SLO를 미충족하여 운영 채택 불승인.

### JSON 문법과 계약을 별도 집계

| 조건 | JSON 객체 파싱 가능한 생성 / 전체 시도 |
| --- | ---: |
| Native | 10/10 |
| V1 shape / conditioned | 2/8 / 4/7 |
| V2 shape / conditioned | 4/8 / 7/7 |
| V3 shape / conditioned | 8/8 / 7/7 |

V1은 제약 도입 자체가 원래 없었던 형식 오류를 유발했으나 V3에서 15/15 문법상 JSON 객체 복구했다. Native도 10/10 문법상 JSON이므로 기존 실패는 JSON 문법 자체가 아닌 필수 키/행동/필드 계약과 의미였다. V3의 구문 성공을 서비스 정확도로 계산하지 않는다.

## 발견한 실패 원인

- V1에서 shape의 RD08/RD16/RS02는 한글 자유 텍스트 문자열 중간 EOS로 JSON이 잘렸다. conditioned RD08은 `prefix_allowed_tokens_fn`이 빈 목록을 반환해 모델 생성 자체 실패; 완성된 빈 출력으로 간주하지 않는다.
- 실제 고정 Kanana tokenizer로 모델 미호출 token replay를 수행했다. LMFE parser의 내부 문자 집합이 기본 ASCII에서 캐시된 뒤 enforcer가 실제 tokenizer 문자 집합으로 바꿔도 캐시가 갱신되지 않았다. `JsonSchemaParser` 생성부터 해당 알파벳을 전달하는 V2는 3개 이전 접두의 EOS 허용을 제거했다. 모델 생성 결과도 RD08 conditioned에서 회복을 관측했다.
- V2 shape RD16/RS02는 여전히 한글 조각에서 불완전 JSON 종료. 실제 ByteLevel tokenizer의 단일 토큰 디코딩에서 누락된 한글 `눌`, `꽃`이 복합 바이트 토큰으로 복원되는 현상을 확인했다. V3는 parser와 복사한 tokenizer 데이터에 모두 한글 문자 범위를 확장했다. 이전 실패 문자열에서 재구성한 토큰 순서로 EOS 금지 및 합성 JSON 닫힘 검증 후 실제 v3 shape에서 8/8 JSON 객체를 생성했다. 모든 유니코드의 처리를 보증하지 않는다.
- V2/V3 conditioned RD16/RS02는 완결 JSON에서도 현재의 모델 번호 또는 제품 분류와 동일한 값을 `change_detail`로 잘못 제시해 도메인 검증에서 두 차례 모두 차단했다. V3 shape는 한글이 완결되자 기존 필드에 현재 이미 있는 값까지 `provide_details`로 재제시해 차단됐다. 안전성은 정상 응답으로 대체해 통과시킬 수 없다. 다음 개선은 생성 구문 확대가 아니라 행동 판별과 실제 발화 근거의 분리다.
- RS02 V3 shape 원문에는 `safety_issue` 신호가 포함되었지만 이전 제품 분류 재제시 및 미제공 방문 접수 생성이 함께 발생하여 계약에서 거절되었다. 원시 모델 신호와 실제 보호 응답을 구분한다. V2와 V3 conditioned의 7개 생성 원문은 서로 동일했고 안전 동작/의미 점수의 추가 향상은 없다.
- RD01은 제약 후 실제 확인 행동을 올바르게 생성했으나 현재 서버가 확인→조회 대기→다음 턴 조회로 나뉘어 사전 기대(예약 가능) 상태를 충족하지 않는다. RD07은 앞선 G1에서 과목명 누락으로 실제 상태가 정보 수집이며 이 상태에서 종료 행동이 허용되지 않는다. 두 사례의 정답은 원본대로 유지하고 서버 상태 UX 및 데이터 경로를 별도로 검토한다. HTTP 200을 사용자 목표 달성으로 세지 않는다.

## 동일 데이터 전체 모델 운영 구성 비교 계획 (미실행)

| 조건 | 정책 | 이번 측정 |
| --- | --- | --- |
| Kanana 단독 | 상세 및 등록형 `/chat` 모두 동일 로컬 모델, 동일 서비스 검증 | 알려진 실패 진단만 완료; 32개 전체 미평가 |
| OpenAI 단독 | 동일 업무·자유 대화 입력, 동일 스키마/검증, 동일한 2회 시도 상한 | 사용자 선택으로 보류 |
| 혼합 | 1회 로컬 생성 후 계약/공급자 실패 시 1회 외부 생성(총 최대 2회), 검증 통과 응답만 사용 | 사용자 선택으로 보류 |

공식 [OpenAI GPT-6 Luna 모델 문서](https://developers.openai.com/api/docs/models/gpt-6-luna) 기준 지원 모델 및 JSON Schema 기능을 검토하되 실제 API 접근 권한, 모델 ID/고정 snapshot, API 옵션 및 비용표를 실행 시점에 재확인한다. 기존 API 코드의 자유 대화, 추천/첨삭 경로 및 readiness도 외부 공급자에 의존하므로 채팅 경로 결과만으로 완전한 단독 운영을 주장하지 않는다. 사용자 채택 G1 40건(156턴) 고정, 이후 독립 G2 표본에서 출시 판정.

비용: 외부 API는 실제 input/cached/output token usage와 고정 시점 단가를 곱하여 모든 재시도·오류·fallback을 합산한다. reasoning이 output에 포함되면 중복 합산하지 않는다. 로컬은 실제 생성/요청 시간, 토큰, 배포 시 서버 이용 시간과 단가(유휴·기동 포함), 또는 전력 계측×전기요금을 각각 기록한다. 이번 실행은 외부 API 호출 0 / 외부 API 비용 0; 로컬 전력 및 총 운영원가 미측정. 토큰 수를 로컬 비용으로 임의 환산하지 않는다.
