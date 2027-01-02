# 음성 합성 API와 모델 수명

## 텍스트 응답과 합성의 분리

대화 응답과 음성 합성을 분리해 각각의 실행과 실패를 처리한다. `/tts/scenario/synthesize`는 인증된 요청의 시나리오와 배역 버전을 승인된 배역표와 대조한다.

```mermaid
%%{init: {"theme": "neutral", "themeVariables": {"fontSize": "13px"}, "flowchart": {"nodeSpacing": 18, "rankSpacing": 24, "padding": 9, "useMaxWidth": true}}}%%
flowchart TB
    Cast["인증과 배역 확인"] --> Active{"같은 공급자?"}
    Active -->|"예"| Use["활성 모델 재사용"]
    Active -->|"아니요"| Load["기존 모델 해제 후 로드"]
    Use --> Audio["합성과 WAV 검사"]
    Load --> Audio

```

## 공급자 통합

[TTSProvider](../../services/tts/provider.py)는 로딩과 합성을 공통 인터페이스로 표현한다. [배역표](../../services/tts/casting.py)가 32개 시나리오의 공급자와 음색을 결정한다. Qwen3-TTS는 고정 음색, Bark는 회사 상사 역할, Voice Clone은 승인 자산을 사용한 엄마 역할을 담당한다. 선택 근거는 [청취와 라이선스 검토](../architecture/tts_provider_boundary.md)에 정리했다.

가족 역할의 Voice Clone은 승인 manifest와 safetensors 자산을 실행 환경에 별도로 제공한다.

## 모델 재사용과 전환

[런타임](../../services/tts/service.py)은 같은 공급자의 연속 요청에서 활성 인스턴스를 재사용한다. 공급자가 바뀌면 이전 모델을 해제한다. 한 프로세스에서 합성 잠금을 얻지 못한 요청에는 `429 TTS_BUSY`를 반환한다.

지연은 전환, 합성, 전체 요청으로 나눠 계측하며 라벨에는 원문이나 사용자 식별값을 넣지 않는다.

## API와 실행

- `GET /tts/voices`는 지원 음색을 조회한다.
- `POST /tts/synthesize`는 개발·청취용 직접 합성 경로다.
- `POST /tts/scenario/synthesize`는 시나리오 배역을 사용한다.
- [API 명세](../api-contract.md)에서 인증, 요청 필드, WAV와 오류를 확인한다.
- [설치 안내](../setup/README.md)에서 SoX, 패키지, 장치와 고정 모델 리비전을 설정한다.

## 검증과 근거

[런타임 테스트](../../tests/test_tts_runtime.py)는 재사용, 공급자 전환 전 해제, busy와 오류 후 잠금 해제를 검증한다. [배역 테스트](../../tests/test_tts_scenario_cast.py)와 [API 테스트](../../tests/test_tts_contract.py)는 매핑과 WAV 계약을 확인한다.

[음성 비교 실험](../../experiments/tts_model_eval/README.md) · [참조 음성 선별 기준](../architecture/tts_voice_reference_data.md)

[문서 안내](../README.md) · [대표 README](../../README.md)
