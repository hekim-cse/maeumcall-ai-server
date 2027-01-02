# 마음콜 기술 문서

## 통화를 실행하려면

1. [설치와 설정](setup/README.md)에서 PostgreSQL과 사용할 모델을 준비한다.
2. [API 사용](api/README.md)에서 병원 예약을 두 턴 진행한다. 요청 필드와 오류 코드는 [API 계약](api-contract.md)에서 찾을 수 있다.
3. [음성 합성](tts/README.md)에서 시나리오별 배역과 합성 요청을 확인한다.

## 대화가 예상과 다르게 진행되면

- [시스템 설계](architecture/README.md) — 시나리오 선택, 조회 시점과 이전 결과 무효화
- [언어 모델](llm/README.md) — 모델 출력 검사, 재시도와 필드 갱신
- [문제 해결](troubleshooting/README.md) — 오류 증상별 원인과 회귀 사례
- [평가와 재현](evaluation/README.md) — 자동 통과 기준, 실행 환경과 실측 결과

[코드 학습 안내](learning-guide.md) · [시나리오별 구현](../services/flow/README.md) · [실험 이력](portfolio/evaluation_history.md) · [변경 이력](../CHANGELOG.md) · [프로젝트 소개](../README.md)
