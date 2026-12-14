# Hugging Face 2차 프롬프트 평가

## 목적과 평가 범위

[1차 기준 프롬프트](../baseline_prompt/README.md)에서 상위 후보로 남은 모델을
역할 분리 프롬프트로 다시 평가한 과거 실험이다. 병원 직원의 응답과 사용자가 따라 말할
추천 답변의 역할을 구분하고 출력 계약을 확인했다. 현재 운영 정확도나 모델의 절대 성능
순위를 뜻하지 않는다.

## 2차 평가 대상

1. EXAONE-4.0-1.2B
2. Kanana 1.5 2.1B Instruct
3. HyperCLOVA X SEED 1.5B
4. Gemma-ko-2B

## 확인 항목

- `recommended_replies`가 사용자/환자 입장으로 생성되는지
- JSON 하나만 출력되는지
- assistant 블록이나 프롬프트 반복 출력이 사라지는지
- `ai_message`가 예약 가능 여부를 임의로 확정하지 않는지
- 응답 시간이 1차 대비 유지되는지

## 결과 및 재현 경계

당시 Apple M4 Pro, Transformers, `max_new_tokens=120`, `do_sample=False`,
`repetition_penalty=1.1`에서 비교한 모델별 관찰, 입력 프롬프트 및 출력은
[2차 비교 기록](improved_prompt_comparison.md)에 보존한다.
현재 [실험 코드](../test_hf_model.py)는 4차 `ai_message` 전용 실험이므로
2차 JSON 프롬프트를 재현하는 실행기로 취급하지 않는다.

후속 [3차 JSON 출력 제약 비교](../strict_json_prompt/strict_json_prompt_comparison.md)는
별도의 조건이므로 결과를 합산하지 않는다.
