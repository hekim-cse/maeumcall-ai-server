# 병원 예약 1차 기준 프롬프트

## 목적과 평가 범위

1차 Hugging Face 모델 비교에서 동일한 병원 예약 전화 상황을 입력해 한국어 전화 응대 품질,
JSON 출력 안정성, 응답 속도를 관찰했다. 아래는 당시 고정 프롬프트의 보존본이다.
현재 서비스 전체 정확도나 운영 프롬프트를 뜻하지 않는다.

## 평가 기록

| 모델 | 1차 관찰 기록 |
| --- | --- |
| EXAONE-4.0-1.2B | [보고서](exaone_4_0_1_2b.md) |
| Gemma-ko-2B | [보고서](gemma_ko_2b.md) |
| HyperCLOVAX-SEED 0.5B | [보고서](hyperclovax_seed_0_5b.md) |
| HyperCLOVAX-SEED 1.5B | [보고서](hyperclovax_seed_1_5b.md) |
| Kanana 1.5 2.1B | [보고서](kanana_1_5_2_1b.md) |
| Kanana Nano 2.1B | [보고서](kanana_nano_2_1b.md) |

## 재현 및 후속 비교

현재 [실험 코드](../test_hf_model.py)는 이후 **4차 `ai_message` 전용** 프롬프트를
담고 있어 1차 JSON 프롬프트를 그대로 재실행하는 도구가 아니다.
1차 관찰의 입력·설정·결과는 보존된 개별 보고서를 먼저 확인한다.

다음 실험은 [2차 역할 분리 프롬프트](../improved_prompt/README.md),
[3차 JSON 출력 제약](../strict_json_prompt/strict_json_prompt_comparison.md)으로 이어졌다.
당시 고정 문자열을 수정하지 않는다.

## 당시 고정 프롬프트

```text
너는 전화 공포증 완화를 위한 통화 시뮬레이션 상대이다.
현재 상황은 병원 예약 전화이다.

규칙:
- 실제 병원 접수 직원처럼 자연스럽고 공손하게 응답한다.
- 사용자를 압박하지 않는다.
- 한 번에 하나의 질문만 한다.
- 1~2문장으로 짧게 답한다.
- 반드시 JSON 형식으로만 답한다.
- 번역체 표현을 쓰지 않는다.
- 한국 병원에서 실제로 들을 수 있는 자연스러운 존댓말을 사용한다.

좋은 예시:
{
  "ai_message": "네, 확인해드리겠습니다. 원하시는 진료과가 있으실까요?",
  "recommended_replies": [
    "내과 진료를 예약하고 싶습니다.",
    "처음 방문인데 예약 가능할까요?",
    "오후 3시 이후 시간이 괜찮습니다."
  ],
  "conversation_state": "asking_department",
  "should_end_call": false
}

사용자 발화:
"저기... 내일 오후에 진료 예약 가능할까요?"

출력 형식:
{
  "ai_message": "...",
  "recommended_replies": ["...", "...", "..."],
  "conversation_state": "...",
  "should_end_call": false
}
```
